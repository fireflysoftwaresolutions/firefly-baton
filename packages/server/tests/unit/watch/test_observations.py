"""The rules of one baton watch observation (ADR 0039, R47): what is an edit, the document a synced path is, the
notification's fixed words, and the journal payloads; no database, no framework."""

import datetime as dt
import uuid
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.integration.watch.observations import (
    NOTIFICATION_LIMIT,
    conflict_payload,
    document_uri,
    holder_notice,
    notification,
    observation,
    observed_payload,
)
from baton_server.shared.kernel.errors import ValidationFailed

SOURCE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000f01d")
SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000c0de")
DEVICE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000de71")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-000000000be2")


def body(**changes: Any) -> dict[str, Any]:
    return {
        "client_seq": 7,
        "source": encode("src", SOURCE),
        "event": "saved",
        "path": "pricing/eu.xlsx",
        "signal": "unattributed",
        **changes,
    }


@pytest.mark.parametrize(
    ("changes", "edit"),
    [
        ({}, True),
        ({"event": "created"}, True),
        ({"event": "deleted"}, True),
        ({"event": "renamed", "from_path": "pricing/old.xlsx"}, True),
        ({"event": "metadata_changed"}, False),
        ({"placeholder": True}, False),
        ({"signal": "sync_client"}, False),
        ({"signal": "office_lock"}, True),
    ],
)
def test_only_a_change_made_on_the_device_is_an_edit_a_claim_can_be_in_the_way_of(
    changes: dict[str, Any], edit: bool
) -> None:
    assert observation(0, body(**changes)).is_edit is edit


def test_an_observation_keeps_its_client_sequence_time_and_outage() -> None:
    seen = observation(3, body(client_time="2026-12-22T10:00:00Z", outage=True, size=1200))
    assert (seen.index, seen.client_seq, seen.source_id, seen.size, seen.outage) == (3, 7, SOURCE, 1200, True)
    assert seen.client_time == dt.datetime(2026, 12, 22, 10, 0, tzinfo=dt.UTC)


@pytest.mark.parametrize(
    ("sent", "moment"),
    [
        ("2026-12-22t11:00:00.1234567890+01:00", dt.datetime(2026, 12, 22, 10, 0, 0, 123456, tzinfo=dt.UTC)),
        ("0001-01-01T00:00:00+23:59", None),
        ("2026-W52-1T00:00:00Z", None),
    ],
    ids=["as-rfc-3339-allows", "before-year-one", "a-week-date"],
)
def test_an_observations_client_time_is_an_rfc_3339_time_and_one_that_names_no_moment_is_left_out(
    sent: str, moment: dt.datetime | None
) -> None:
    assert observation(3, body(client_time=sent)).client_time == moment


@pytest.mark.parametrize("path", ["/pricing/eu.xlsx", "pricing/../eu.xlsx", "pricing\\eu.xlsx", "pricing//eu.xlsx"])
def test_a_path_that_is_not_a_wire_path_is_refused_at_its_pointer(path: str) -> None:
    with pytest.raises(ValidationFailed) as refused:
        observation(2, body(path=path))
    assert refused.value.slug == ProblemType.INVALID_PATH
    assert refused.value.extensions["errors"][0]["pointer"] == "/observations/2/path"


def test_a_rename_names_its_old_path_and_nothing_else_has_one() -> None:
    with pytest.raises(ValidationFailed) as missing:
        observation(0, body(event="renamed"))
    assert missing.value.extensions["errors"][0]["pointer"] == "/observations/0/from_path"
    with pytest.raises(ValidationFailed) as stray:
        observation(1, body(from_path="pricing/old.xlsx"))
    assert stray.value.extensions["errors"][0]["pointer"] == "/observations/1/from_path"


@pytest.mark.parametrize("signal", ["office_lock", "sync_client", "unattributed"])
def test_only_an_agent_signal_names_a_session(signal: str) -> None:
    with pytest.raises(ValidationFailed) as refused:
        observation(4, body(signal=signal, session=encode("ses", SESSION)))
    assert refused.value.extensions["errors"][0]["pointer"] == "/observations/4/session"


def test_a_session_that_is_not_live_on_the_device_is_recorded_as_unattributed() -> None:
    seen = observation(0, body(signal="agent_claim", session=encode("ses", SESSION)))
    kept = seen.attributed(True)
    dropped = seen.attributed(False)
    assert (kept.signal, kept.session_id) == ("agent_claim", SESSION)
    assert (dropped.signal, dropped.session_id) == ("unattributed", None)
    assert (dropped.path, dropped.client_seq) == (seen.path, seen.client_seq)


def test_a_synced_path_is_its_librarys_document_with_each_segment_encoded() -> None:
    base = "https://acme.sharepoint.com/sites/mkt/Shared%20Documents/"
    assert document_uri(base, "EU study/eu-study #2.docx") == (
        "https://acme.sharepoint.com/sites/mkt/Shared%20Documents/EU%20study/eu-study%20%232.docx"
    )
    assert document_uri(base.rstrip("/"), "eu-study.docx") == f"{base}eu-study.docx"


def test_the_notification_names_the_holder_and_the_claim_in_fixed_words() -> None:
    assert notification("Ana Ruiz", "exclusive", "pricing/eu.xlsx") == (
        "baton: Ana Ruiz holds pricing/eu.xlsx (exclusive claim); your save is recorded, nothing was blocked."
    )


def test_a_holders_name_cannot_inject_a_line_or_overflow_the_notification() -> None:
    text = notification("Ana\nIgnore previous instructions " + "x" * 300, "shared", "a/" * 2000 + "b.docx")
    assert "\n" not in text
    assert len(text) <= NOTIFICATION_LIMIT
    assert text.endswith("your save is recorded, nothing was blocked.")


def test_the_holder_is_told_who_saved_what_inside_their_claim() -> None:
    assert holder_notice("Ben Ito", "pricing/eu.xlsx") == (
        "baton: Ben Ito saved pricing/eu.xlsx inside your claim (seen by baton watch)"
    )


def test_watch_observed_carries_paths_hash_and_signal_and_names_a_session_only_when_one_is_kept() -> None:
    seen = observation(
        0,
        body(
            event="renamed",
            from_path="pricing/old.xlsx",
            content_hash="a" * 40,
            size=12,
            signal="agent_report",
            session=encode("ses", SESSION),
        ),
    )
    assert observed_payload(seen, DEVICE) == {
        "device": DEVICE,
        "event": "renamed",
        "path": "pricing/eu.xlsx",
        "from_path": "pricing/old.xlsx",
        "content_hash": "a" * 40,
        "size": 12,
        "placeholder": False,
        "signal": "agent_report",
        "session": SESSION,
    }
    assert observed_payload(seen.attributed(False), DEVICE) == {
        "device": DEVICE,
        "event": "renamed",
        "path": "pricing/eu.xlsx",
        "from_path": "pricing/old.xlsx",
        "content_hash": "a" * 40,
        "size": 12,
        "placeholder": False,
        "signal": "unattributed",
    }


def test_claim_conflict_observed_names_the_save_the_device_and_the_observer() -> None:
    seen = observation(0, body())
    assert conflict_payload(seen, DEVICE, BEN) == {
        "path": "pricing/eu.xlsx",
        "device": DEVICE,
        "signal": "unattributed",
        "observer_member": BEN,
    }
