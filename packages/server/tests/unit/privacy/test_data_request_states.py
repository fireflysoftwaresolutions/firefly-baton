"""The data request state machine, the one-time reference and the processing information, without a database."""

import datetime as dt
import re
import uuid
from pathlib import Path

import pytest

from baton_server.coordination.application.jobs import ENDED_CLAIMS_KEPT
from baton_server.identity.application.identity_links import LINK_LIFETIME
from baton_server.identity.domain.joining import email_key
from baton_server.privacy.adapters.persistence.sources import email_key as export_email_key
from baton_server.privacy.domain.processing import CATEGORIES, ProcessingFacts, processing_section, retention_words
from baton_server.privacy.domain.references import DownloadReference, digest_of
from baton_server.privacy.domain.requests import DOWNLOAD_WINDOW, DataRequest, RequestKind, RequestState
from baton_server.shared.kernel.errors import NotFound, TransitionNotAllowed
from baton_server.shared.kernel.events import TextField
from baton_server.shared.persistence.maintenance import CLEANUPS

NOW = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)
ANA = uuid.UUID("0193e2a4-0000-7000-8000-00000000000a")
ADA = uuid.UUID("0193e2a4-0000-7000-8000-00000000000d")
NOTICE_DOCUMENT = Path(__file__).resolve().parents[5] / "docs" / "compliance" / "processing-notice.md"


def asked(kind: RequestKind) -> DataRequest:
    request, _ = DataRequest.ask(
        id=uuid.uuid4(), org_id=uuid.uuid4(), kind=kind, member_id=ANA, requested_by_member_id=ANA, now=NOW
    )
    return request


def completed_export() -> DataRequest:
    request = asked(RequestKind.EXPORT)
    request.start()
    request.complete(NOW)
    return request


def reason(text: str = "I left the company") -> TextField:
    return TextField("reason", text, ADA, text_id=uuid.uuid4(), commitment=b"\x00" * 32)


def test_an_export_is_due_in_an_hour_and_an_erasure_in_thirty_days() -> None:
    export, entry = DataRequest.ask(
        id=uuid.uuid4(),
        org_id=uuid.uuid4(),
        kind=RequestKind.EXPORT,
        member_id=ANA,
        requested_by_member_id=ADA,
        now=NOW,
    )
    assert export.due_at == dt.datetime(2026, 12, 22, 10, 0, tzinfo=dt.UTC)
    assert (entry.type, dict(entry.payload), entry.texts) == (
        "data_request.created",
        {"kind": "export", "member": ANA},
        (),
    )
    assert asked(RequestKind.ERASURE).due_at == dt.datetime(2027, 1, 21, 9, 0, tzinfo=dt.UTC)


def test_the_reason_of_a_request_travels_with_its_entry_as_a_text_only() -> None:
    given = reason("please erase me")
    _, entry = DataRequest.ask(
        id=uuid.uuid4(), org_id=uuid.uuid4(), kind=RequestKind.ERASURE, member_id=ANA, requested_by_member_id=ANA,
        now=NOW, reason=given,
    )  # fmt: skip
    assert entry.texts == (given,)
    assert "please erase me" not in repr(entry.payload)


def test_an_admin_approves_a_requested_erasure_once() -> None:
    request = asked(RequestKind.ERASURE)
    entry = request.answer(approve=True, by_member_id=ADA)
    assert (request.state, request.approved_by_member_id, entry.type) == (
        RequestState.APPROVED,
        ADA,
        "data_request.approved",
    )
    with pytest.raises(TransitionNotAllowed) as again:
        request.answer(approve=False, by_member_id=ADA, reason=reason())
    assert again.value.allowed == ("start",)


def test_a_refusal_keeps_its_reason_and_ends_the_request() -> None:
    request = asked(RequestKind.ERASURE)
    given = reason()
    entry = request.answer(approve=False, by_member_id=ADA, reason=given)
    assert (request.state, request.refusal_text_id, entry.type, entry.texts) == (
        RequestState.REFUSED,
        given.text_id,
        "data_request.refused",
        (given,),
    )
    assert not request.state.open
    with pytest.raises(TransitionNotAllowed):
        request.start()


def test_an_export_is_never_approved_or_refused() -> None:
    export = asked(RequestKind.EXPORT)
    with pytest.raises(TransitionNotAllowed) as refused:
        export.require_answerable(approve=True)
    assert refused.value.allowed == ("start",)


def test_a_requested_erasure_does_not_start_before_its_approval() -> None:
    erasure = asked(RequestKind.ERASURE)
    assert not erasure.due_for_work
    with pytest.raises(TransitionNotAllowed):
        erasure.start()
    erasure.answer(approve=True, by_member_id=ADA)
    assert erasure.due_for_work


def test_a_completed_export_opens_a_24_hour_window_an_erasure_none() -> None:
    export = completed_export()
    assert (export.state, export.completed_at, export.download_until) == (
        RequestState.COMPLETED,
        NOW,
        dt.datetime(2026, 12, 23, 9, 0, tzinfo=dt.UTC),
    )
    erasure = asked(RequestKind.ERASURE)
    erasure.answer(approve=True, by_member_id=ADA)
    erasure.start()
    entry = erasure.complete(NOW)
    assert (erasure.download_until, entry.type, dict(entry.payload)) == (
        None,
        "data_request.completed",
        {"kind": "erasure", "member": ANA},
    )


def test_the_download_works_once_with_the_latest_reference_only() -> None:
    export = completed_export()
    first, second = DownloadReference.issue(), DownloadReference.issue()
    export.issue_link(first.digest, NOW)
    export.issue_link(second.digest, NOW)
    with pytest.raises(NotFound):
        export.download(first.digest, NOW)
    entry = export.download(second.digest, NOW + dt.timedelta(hours=1))
    assert (entry.type, dict(entry.payload)) == ("data_request.downloaded", {"member": ANA})
    assert (export.artifact_ref_hash, export.download_until, export.downloaded_at) == (
        None,
        None,
        NOW + dt.timedelta(hours=1),
    )
    with pytest.raises(NotFound):
        export.download(second.digest, NOW + dt.timedelta(hours=1))
    with pytest.raises(NotFound):
        export.issue_link(DownloadReference.issue().digest, NOW + dt.timedelta(hours=1))


def test_no_link_before_completion_and_none_for_an_erasure() -> None:
    with pytest.raises(NotFound):
        asked(RequestKind.EXPORT).issue_link(DownloadReference.issue().digest, NOW)
    with pytest.raises(NotFound):
        asked(RequestKind.ERASURE).issue_link(DownloadReference.issue().digest, NOW)


def test_the_window_ends_exactly_24_hours_after_completion() -> None:
    export = completed_export()
    reference = DownloadReference.issue()
    export.issue_link(reference.digest, NOW)
    end = NOW + dt.timedelta(hours=24)
    with pytest.raises(NotFound):
        export.download(reference.digest, end)
    assert export.downloadable(end - dt.timedelta(microseconds=1))


def test_an_ended_window_expires_once_and_a_downloaded_export_never() -> None:
    export = completed_export()
    export.issue_link(DownloadReference.issue().digest, NOW)
    assert export.expire(NOW + dt.timedelta(hours=23)) is None
    entry = export.expire(NOW + dt.timedelta(hours=24))
    assert entry is not None
    assert entry.type == "data_request.expired"
    assert (export.artifact_ref_hash, export.download_until) == (None, None)
    assert export.expire(NOW + dt.timedelta(hours=25)) is None
    downloaded = completed_export()
    reference = DownloadReference.issue()
    downloaded.issue_link(reference.digest, NOW)
    downloaded.download(reference.digest, NOW)
    assert downloaded.expire(NOW + dt.timedelta(days=2)) is None


def test_retention_takes_finished_requests_only() -> None:
    later = NOW + dt.timedelta(days=1)
    assert completed_export().finished_before(later)
    assert not completed_export().finished_before(NOW)
    refused = asked(RequestKind.ERASURE)
    refused.answer(approve=False, by_member_id=ADA, reason=reason())
    assert refused.finished_before(later)
    assert not asked(RequestKind.ERASURE).finished_before(later)


def failed_tries(export: DataRequest, tries: int) -> list[object]:
    """``tries`` passes of the job whose read fails: each takes the export (counting the try), then fails it."""
    outcomes: list[object] = []
    for _ in range(tries):
        export.take_export(NOW)
        outcomes.append(export.fail_try())
    return outcomes


def test_an_export_ends_failed_at_its_fifth_failed_try_and_is_no_longer_open() -> None:
    export = asked(RequestKind.EXPORT)
    assert failed_tries(export, 4) == [None] * 4
    assert (export.state, export.attempts, export.state.open, export.lease_end) == (
        RequestState.REQUESTED,
        4,
        True,
        None,
    )
    export.take_export(NOW)
    failed = export.fail_try()
    assert failed is not None
    assert (failed.type, failed.payload) == ("data_request.failed", {"kind": "export", "member": ANA})
    assert (export.state, export.attempts, export.state.open, export.due_for_work, export.lease_end) == (
        RequestState.FAILED,
        5,
        False,
        False,
        None,
    )
    with pytest.raises(TransitionNotAllowed):
        export.fail_try()
    with pytest.raises(TransitionNotAllowed):
        asked(RequestKind.ERASURE).fail_try()


def test_a_take_counts_the_try_and_holds_the_export_past_the_snapshots_limit() -> None:
    export = asked(RequestKind.EXPORT)

    assert export.take_export(NOW) == NOW + dt.timedelta(minutes=11)

    assert (export.attempts, export.lease_end) == (1, NOW + dt.timedelta(minutes=11))
    assert (export.held(NOW + dt.timedelta(minutes=10)), export.awaits_work(NOW + dt.timedelta(minutes=10))) == (
        True,
        False,
    )
    with pytest.raises(TransitionNotAllowed):
        export.take_export(NOW + dt.timedelta(minutes=10))
    with pytest.raises(TransitionNotAllowed):
        asked(RequestKind.ERASURE).take_export(NOW)


def test_a_take_after_a_replica_died_during_its_read_counts_the_next_try() -> None:
    export = asked(RequestKind.EXPORT)
    export.take_export(NOW)
    ended = NOW + dt.timedelta(minutes=11)

    assert export.awaits_work(ended)
    assert export.take_export(ended) == ended + dt.timedelta(minutes=11)
    assert export.attempts == 2


def test_a_take_that_finds_five_counted_tries_ends_the_export_failed() -> None:
    export = asked(RequestKind.EXPORT)
    for minutes in range(0, 55, 11):
        assert isinstance(export.take_export(NOW + dt.timedelta(minutes=minutes)), dt.datetime)
    assert (export.state, export.attempts) == (RequestState.REQUESTED, 5)

    failed = export.take_export(NOW + dt.timedelta(minutes=55))

    assert not isinstance(failed, dt.datetime)
    assert (failed.type, failed.payload) == ("data_request.failed", {"kind": "export", "member": ANA})
    assert (export.state, export.attempts, export.lease_end) == (RequestState.FAILED, 5, None)


def test_the_completion_clears_the_lease() -> None:
    export = asked(RequestKind.EXPORT)
    export.take_export(NOW)
    export.start()
    export.complete(NOW + dt.timedelta(minutes=2))
    assert export.lease_end is None


def test_a_failed_export_is_kept_as_long_as_a_refused_request() -> None:
    export = asked(RequestKind.EXPORT)
    failed_tries(export, 5)
    assert export.finished_before(NOW + dt.timedelta(days=1))
    assert not export.finished_before(NOW)


def test_a_reference_is_43_characters_and_only_its_digest_matches() -> None:
    reference = DownloadReference.issue()
    assert len(reference.text) == 43
    assert digest_of(reference.text) == reference.digest
    assert reference.digest != reference.text.encode()
    assert digest_of(DownloadReference.issue().text) != reference.digest


@pytest.mark.parametrize(
    "presented",
    [None, "", "a" * 42, "a" * 44, "a" * 42 + "!", "A" * 42 + "B"],
    ids=["none", "empty", "short", "long", "symbol", "non-canonical"],
)
def test_anything_but_a_reference_has_no_digest(presented: str | None) -> None:
    assert digest_of(presented) is None


@pytest.mark.parametrize(("months", "words"), [(1, "1 month"), (13, "13 months"), (12, "1 year"), (120, "10 years")])
def test_the_retention_is_stated_in_months_or_whole_years(months: int, words: str) -> None:
    assert retention_words(months) == words


def test_the_processing_section_states_the_notice_in_force_and_the_vendors_used() -> None:
    notice = {
        "controller": "Acme",
        "contact": "privacy@acme.test",
        "notice_url": "https://acme.test/p",
        "notice_version": "3",
    }
    section = processing_section(ProcessingFacts(notice, 24, frozenset({"codex", "direct"})))
    assert section["notice"] == notice
    vendors = [row["recipient"] for row in section["recipients"] if "agents" not in row["recipient"]]
    assert "OpenAI (ChatGPT, Codex)" in vendors
    assert not any(name.startswith("Anthropic") for name in vendors)
    assert next(row["data"] for row in section["recipients"] if row["recipient"].startswith("OpenAI")).endswith("codex")


def plain(cell: str) -> str:
    """A cell of the processing notice as the served text says it: a link and a code span read as their words, and
    the "Legal review: …" sentences, notes for the publishing organization, are left out."""
    words = re.sub(r"`([^`]*)`", r"\1", re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", cell)).strip()
    sentences = re.split(r"(?<=\.)\s+", words)
    kept = [sentence for sentence in sentences if not sentence.startswith("Legal review:")]
    text = " ".join(kept)
    return text.removesuffix(".") if len(kept) < len(sentences) else text


def notice_table(heading: str) -> list[list[str]]:
    """The rows of the processing notice's table under ``heading``, each cell as plain text."""
    lines = NOTICE_DOCUMENT.read_text(encoding="utf-8").splitlines()
    start = lines.index(heading) + 1
    end = next(index for index in range(start, len(lines)) if lines[index].startswith("## "))
    table = [line for line in lines[start:end] if line.startswith("|")][2:]  # past the header and its rule
    return [[plain(cell) for cell in line.strip().strip("|").split("|")] for line in table]


def who_receives_it() -> list[dict[str, str]]:
    """The rows of the processing notice's "Who receives it" table as plain text."""
    return [
        {"recipient": recipient, "data": data, "why": why}
        for recipient, data, why in notice_table("## Who receives it")
    ]


def test_the_served_purposes_are_the_documents_purposes_and_bases_in_its_words_and_order() -> None:
    rows = [(purpose, basis) for purpose, _, basis in notice_table("## Why baton records it, and the legal basis")]
    assert len(rows) == 8
    served = processing_section(ProcessingFacts(None, 24, frozenset()))["purposes"]
    assert [(row["purpose"], row["legal_basis"]) for row in served] == rows


def test_the_served_categories_are_the_documents_categories_in_its_words_and_order() -> None:
    """The categories of the copy's data first, in its order, then those baton records that the copy cannot hold
    (D688), each with the document's name (D689) and source."""
    rows = [(name, source) for name, _, source in notice_table("## What baton records")]
    assert len(rows) == 17
    served = processing_section(ProcessingFacts(None, 24, frozenset()))["categories"]
    assert [(row.get("name"), row["source"]) for row in served] == rows
    data_keys = [row["category"] for row in served][: len(CATEGORIES)]
    assert data_keys == list(CATEGORIES)
    assert [row["category"] for row in served] == [
        "identity",
        "devices",
        "device_requests",
        "person_confirmations",
        "agents",
        "tokens",
        "sessions",
        "coordination",
        "accounting",
        "texts",
        "inbox",
        "imported",
        "sign_in_records",
        "data_requests",
        "named_in_work",
        "technical_logs",
        "on_your_device",
    ]


AS_A_MEMBER = "While you are a member; after you leave, until erasure replaces them with a pseudonym"


def test_each_category_states_how_long_baton_keeps_it_with_the_journal_period_in_force() -> None:
    section = processing_section(ProcessingFacts(None, 24, frozenset()))
    assert {row["category"]: row["retention"] for row in section["categories"]} == {
        "identity": AS_A_MEMBER,
        "devices": AS_A_MEMBER,
        "device_requests": "1 day after the request expires",
        "person_confirmations": "1 day after the confirmation expires (it expires 5 minutes after it was asked), "
        "with its summary; the journal's record that it was asked, approved, declined or used follows the journal "
        "(2 years)",
        "agents": AS_A_MEMBER,
        "tokens": "Tokens: while you are a member; after you leave, until erasure replaces them with a pseudonym. "
        "Console sessions: 30 days after they expire",
        "sessions": "2 years; a legal hold stops removal",
        "coordination": "Journal entries: 2 years; a legal hold stops removal. Ended claims: 30 days (their history "
        "stays in the journal)",
        "accounting": "2 years; a legal hold stops removal",
        "texts": "As long as the record it belongs to; deleted on erasure (its hash stays)",
        "inbox": "2 years, counted from when the item was created, open or done; a legal hold stops removal. A notice "
        "that still waits for someone (lessons to confirm, a placeholder to merge) stays until it closes",
        "imported": "2 years, counted from the import date; a legal hold stops removal",
        "sign_in_records": "Login attempts: 10 minutes. Links that move your sign-in: usable for 7 days, then kept as "
        "the journal (2 years); a legal hold stops removal. Provider tests: 24 hours. Refused and break-glass "
        "sign-ins: as the journal (2 years)",
        "data_requests": "Finished requests: 2 years, counted from when they ended (a refused or failed one from when "
        "it was asked for); a legal hold stops removal. Your copy: until you download it, at most 24 hours after it "
        "is ready",
        "named_in_work": "As long as the record that names you",
        "technical_logs": "Reverse proxy access logs with IP addresses: 14 days. Service logs and traces (member ids "
        "only): as the organization's published notice says",
        "on_your_device": "Installation id and tokens: until you log out. Session cache: until a day after each "
        "session ends. Outage buffer: 7 days, 10,000 events or 20 MB, whichever comes first",
    }


def test_each_period_the_export_states_is_the_one_after_which_the_server_removes_those_records() -> None:
    """A period the served words name is the period of the sweep or the rule that ends those records; ``None`` is
    the organization's journal retention."""
    swept = {cleanup.table: cleanup.keep for cleanup in CLEANUPS}
    section = processing_section(ProcessingFacts(None, 24, frozenset()))
    retention = {row["category"]: row["retention"] for row in section["categories"]}
    stated = [
        ("device_requests", "1 day after the request expires", swept["device_authorizations"], dt.timedelta(1)),
        ("person_confirmations", "1 day after the confirmation", swept["person_confirmations"], dt.timedelta(1)),
        ("tokens", "Console sessions: 30 days after they", swept["console_sessions"], dt.timedelta(30)),
        ("sign_in_records", "Login attempts: 10 minutes", swept["console_login_attempts"], dt.timedelta(0, 600)),
        ("sign_in_records", "usable for 7 days", LINK_LIFETIME, dt.timedelta(7)),
        ("sign_in_records", "Provider tests: 24 hours", swept["identity_provider_tests"], dt.timedelta(1)),
        ("coordination", "Ended claims: 30 days", ENDED_CLAIMS_KEPT, dt.timedelta(30)),
        ("data_requests", "at most 24 hours after it is ready", DOWNLOAD_WINDOW, dt.timedelta(hours=24)),
        ("accounting", "2 years;", swept["active_intervals"], None),
        ("inbox", "2 years, counted from when the item was created", swept["inbox_items"], None),
    ]
    for category, words, period_in_code, period in stated:
        assert words in retention[category], category
        assert period_in_code == period, words


def test_the_served_notice_names_every_recipient_of_the_documents_table_in_its_words_and_order() -> None:
    """Every row of the processing notice's "Who receives it" table, word for word, the whom-to-ask text's recipient
    included (D521)."""
    rows = who_receives_it()
    assert len(rows) == 9
    assert processing_section(ProcessingFacts(None, 24, frozenset()))["recipients"] == rows


def test_the_vendors_a_members_surfaces_reached_follow_the_row_of_her_own_agents() -> None:
    rows = [row["recipient"] for row in who_receives_it()]
    own = rows.index("Your own AI agents and their vendors") + 1
    section = processing_section(ProcessingFacts(None, 24, frozenset({"codex", "claude-code"})))
    assert [row["recipient"] for row in section["recipients"]] == [
        *rows[:own],
        "Anthropic (Claude)",
        "OpenAI (ChatGPT, Codex)",
        *rows[own:],
    ]


def test_without_a_published_notice_the_section_says_so() -> None:
    assert processing_section(ProcessingFacts(None, 13, frozenset()))["notice"] is None


@pytest.mark.parametrize(
    "email",
    [
        "ana@field.test",
        "  Ana@FIELD.test ",
        "STRASSE@field.test",
        "stra\u00dfe@field.test",
        "e\u0301va@field.test",
        "",
        "  ",
    ],
)
def test_the_export_finds_her_invitations_by_the_email_key_joining_compares(email: str) -> None:
    """The export decides which invitations are hers with the key joining compares emails in (trimmed, NFC,
    case-folded), which the identity context keeps and this context may not import."""
    assert export_email_key(email) == email_key(email)
