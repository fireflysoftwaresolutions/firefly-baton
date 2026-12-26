"""Applying again, after a restore, the revocations the restore lost: the list ``deploy/postgres/revocations.sql``
writes, and what ``baton-server revocations reapply`` prints and answers. What each line does to the restored database
is tested on PostgreSQL 17 (``tests/integration/test_revocations_reapply_after_restore.py``)."""

import argparse
import contextlib
import datetime as dt
import io
import json
import uuid
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import pytest
import structlog

from baton_protocol.ids import encode
from baton_server.identity.adapters import revocations_command
from baton_server.identity.application.revocation_reapply import (
    EverythingRevoked,
    ListedRevocation,
    RevocationKind,
    RevocationListError,
    RevocationReapplication,
    RevocationReport,
    Revoked,
    RevokedLine,
    parse_revocations,
)
from baton_server.identity.domain.teams import TeamRole
from baton_server.identity.domain.tokens import RevocationReason
from baton_server.shared.kernel.principal import OrgRole, ProjectRole

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
OTHER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-000000000001")
ANA, BEN, CAT = (uuid.uuid5(uuid.NAMESPACE_URL, f"member:{name}") for name in ("ana", "ben", "cat"))
TOKEN, DEVICE, DELEGATION = (uuid.uuid5(uuid.NAMESPACE_URL, f"id:{name}") for name in ("token", "device", "dlg"))
PROVIDER, LINK, DOMAIN, ACCOUNT = (
    uuid.uuid5(uuid.NAMESPACE_URL, f"id:{name}") for name in ("idp", "lnk", "dom", "sva")
)
PROJECT, TEAM = (uuid.uuid5(uuid.NAMESPACE_URL, f"id:{name}") for name in ("prj", "team"))
T = "2026-12-22T09:00:00.000000Z"
RECORDED = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)


def entry(kind: str, org: uuid.UUID, subject: uuid.UUID, seq: int, **fields: Any) -> str:
    return json.dumps({"kind": kind, "org": str(org), "id": str(subject), "seq": seq, "recorded_at": T, **fields})


def watermark(org: uuid.UUID, member: uuid.UUID, client: str) -> str:
    return json.dumps({"kind": "watermark", "org": str(org), "member": str(member), "client": client, "not_before": T})


def test_each_kind_of_line_is_read_in_each_organizations_journal_order_with_the_watermarks_last() -> None:
    lines = [
        entry("role", ORG, BEN, 9, org_role="member"),
        watermark(ORG, ANA, "dyn-claude-1"),
        entry("token", ORG, TOKEN, 3, reason="compromised"),
        entry("device", ORG, DEVICE, 4, lost=True),
        "",
        entry("delegation", OTHER, DELEGATION, 5),
        entry("member", ORG, BEN, 6, successor=str(ANA)),
        entry("member", ORG, CAT, 7, successor=None),
    ]

    listed = parse_revocations([*lines, lines[2]])

    assert OTHER < ORG
    assert [(item.org_id, item.kind, item.seq) for item in listed] == [
        (OTHER, RevocationKind.DELEGATION, 5),
        (ORG, RevocationKind.TOKEN, 3),
        (ORG, RevocationKind.DEVICE, 4),
        (ORG, RevocationKind.MEMBER, 6),
        (ORG, RevocationKind.MEMBER, 7),
        (ORG, RevocationKind.ROLE, 9),
        (ORG, RevocationKind.WATERMARK, None),
    ]
    by_seq = {item.seq: item for item in listed}
    assert (by_seq[3].subject_id, by_seq[3].reason, by_seq[3].at) == (TOKEN, RevocationReason.COMPROMISED, RECORDED)
    assert by_seq[4].lost is True
    assert (by_seq[6].successor_id, by_seq[7].successor_id) == (ANA, None)
    assert by_seq[9].org_role is OrgRole.MEMBER
    assert (by_seq[None].subject_id, by_seq[None].client_id, by_seq[None].at) == (ANA, "dyn-claude-1", RECORDED)


def test_the_sign_in_service_account_and_legal_hold_lines_are_read_with_what_each_needs() -> None:
    lines = [
        entry("legal_hold", ORG, ORG, 2, legal_hold=True),
        entry("provider", ORG, PROVIDER, 3, removed=False),
        entry("identity_link", ORG, LINK, 4),
        entry("domain", ORG, DOMAIN, 5),
        entry("service_account", ORG, ACCOUNT, 6),
        entry("provider", OTHER, PROVIDER, 7, removed=True),
        entry("legal_hold", OTHER, OTHER, 8, legal_hold=False),
    ]

    listed = parse_revocations(lines)

    assert [(item.org_id, item.kind, item.subject_id) for item in listed] == [
        (OTHER, RevocationKind.PROVIDER, PROVIDER),
        (OTHER, RevocationKind.LEGAL_HOLD, OTHER),
        (ORG, RevocationKind.LEGAL_HOLD, ORG),
        (ORG, RevocationKind.PROVIDER, PROVIDER),
        (ORG, RevocationKind.IDENTITY_LINK, LINK),
        (ORG, RevocationKind.DOMAIN, DOMAIN),
        (ORG, RevocationKind.SERVICE_ACCOUNT, ACCOUNT),
    ]
    assert [(item.removed, item.legal_hold) for item in listed] == [
        (True, None),
        (False, False),
        (False, True),
        (False, None),
        (False, None),
        (False, None),
        (False, None),
    ]


@pytest.mark.parametrize(
    "bad",
    [
        entry("provider", ORG, PROVIDER, 3),
        entry("provider", ORG, PROVIDER, 3, removed="yes"),
        entry("legal_hold", ORG, ORG, 2),
        entry("legal_hold", ORG, ORG, 2, legal_hold=1),
        entry("legal_hold", ORG, OTHER, 2, legal_hold=True),
    ],
    ids=["no-removed", "removed-text", "no-hold", "hold-number", "hold-of-another-organization"],
)
def test_a_provider_or_legal_hold_line_without_what_it_needs_is_refused(bad: str) -> None:
    with pytest.raises(RevocationListError, match=r"^line 1 "):
        parse_revocations([bad])


@pytest.mark.parametrize(
    "bad",
    [
        "not json",
        "[1, 2]",
        entry("session", ORG, TOKEN, 3),
        entry("token", ORG, TOKEN, 3),
        entry("token", ORG, TOKEN, 3, reason="forgotten"),
        entry("token", ORG, TOKEN, 0, reason="admin"),
        entry("device", ORG, DEVICE, 4, lost="yes"),
        entry("member", ORG, BEN, 6, successor="Ana"),
        entry("role", ORG, BEN, 9, org_role="owner"),
        json.dumps({"kind": "delegation", "org": str(ORG), "id": str(DELEGATION), "seq": 5, "recorded_at": T[:-1]}),
        watermark(ORG, ANA, ""),
    ],
)
def test_a_line_that_is_not_a_revocation_is_refused_by_its_number(bad: str) -> None:
    with pytest.raises(RevocationListError, match=r"^line 2 "):
        parse_revocations([entry("token", ORG, TOKEN, 3, reason="admin"), bad])


EMAIL = "ana.garcia@example.com"


@pytest.mark.parametrize(
    ("bad", "field"),
    [
        (entry(EMAIL, ORG, TOKEN, 3), "kind"),
        (entry("token", ORG, TOKEN, 3, reason=EMAIL), "reason"),
        (entry("grant", ORG, PROJECT, 3, member=str(BEN), project_role=EMAIL, receiver=None), "project_role"),
        (json.dumps({"kind": "delegation", "org": str(ORG), "id": str(DELEGATION), "seq": 5, "recorded_at": EMAIL}),
         "recorded_at"),
        (entry("legal_hold", ORG, OTHER, 2, legal_hold=True), "id"),
    ],
    ids=["kind", "reason", "project-role", "recorded-at", "hold-of-another-organization"],
)  # fmt: skip
def test_a_refused_line_names_its_field_and_never_quotes_its_value(bad: str, field: str) -> None:
    with pytest.raises(RevocationListError) as refused:
        parse_revocations([entry("token", ORG, TOKEN, 3, reason="admin"), bad])

    assert str(refused.value) == f"line 2 is not a revocation ({field})"
    assert "@" not in str(refused.value)


def listed(kind: RevocationKind, subject: uuid.UUID, seq: int | None, **fields: Any) -> ListedRevocation:
    return ListedRevocation(kind, ORG, subject, seq, RECORDED, **fields)


class CannedReapplication:
    def __init__(self, outcomes: Sequence[Revoked] = (), sessions: int = 0) -> None:
        self.outcomes = outcomes
        self.sessions = sessions
        self.given: list[ListedRevocation] | None = None
        self.everything = False

    async def reapply(self, revocations: Sequence[ListedRevocation]) -> RevocationReport:
        self.given = list(revocations)
        return RevocationReport(
            [RevokedLine(item, outcome) for item, outcome in zip(revocations, self.outcomes, strict=True)],
            self.sessions,
        )

    async def revoke_everything(self) -> EverythingRevoked:
        self.everything = True
        return EverythingRevoked(organizations=2, tokens=12, clients=3, console_sessions=self.sessions)


def run(
    arguments: argparse.Namespace, reapplication: CannedReapplication, stdin: str = ""
) -> tuple[int, list[str], str]:
    class Beans:
        def get_bean(self, bean_type: type[Any]) -> Any:
            assert bean_type is RevocationReapplication
            return reapplication

    @contextlib.asynccontextmanager
    async def start() -> AsyncIterator[Beans]:
        yield Beans()

    out, err = io.StringIO(), io.StringIO()
    code = revocations_command.command(arguments, start=start, out=out, err=err, stdin=io.StringIO(stdin))
    return code, out.getvalue().splitlines(), err.getvalue()


def from_file(tmp_path: Path, lines: list[str]) -> argparse.Namespace:
    listing = tmp_path / "revocations.jsonl"
    listing.write_text("".join(f"{item}\n" for item in lines), encoding="utf-8")
    return argparse.Namespace(file=str(listing), all_tokens=False)


def test_the_command_prints_each_line_by_its_ids_then_the_console_sessions_and_exits_0(tmp_path: Path) -> None:
    lines = [entry("token", ORG, TOKEN, 3, reason="compromised"), watermark(ORG, ANA, "dyn-claude-1")]
    reapplication = CannedReapplication([Revoked.REVOKED, Revoked.ALREADY], sessions=4)

    code, out, err = run(from_file(tmp_path, lines), reapplication)

    assert (code, err) == (0, "")
    assert [item.kind for item in reapplication.given or []] == [RevocationKind.TOKEN, RevocationKind.WATERMARK]
    organization = encode("org", ORG)
    assert out == [
        f"revoked again: token {encode('tok', TOKEN)} of organization {organization} "
        "(journal entry 3, recorded 2026-12-22T09:00:00.000000Z)",
        f'already revoked: watermark of connector client "dyn-claude-1" of member {encode("mbr", ANA)} '
        f"of organization {organization} (not before 2026-12-22T09:00:00.000000Z)",
        "2 revocations: 1 revoked again, 1 already revoked; 4 console sessions ended",
    ]


@pytest.mark.parametrize(
    ("kind", "subject", "noun"),
    [
        (RevocationKind.DEVICE, DEVICE, f"device {encode('dev', DEVICE)} of organization"),
        (RevocationKind.DELEGATION, DELEGATION, f"delegation {encode('dlg', DELEGATION)} of organization"),
        (RevocationKind.ROLE, BEN, f"role of member {encode('mbr', BEN)} of organization"),
        (RevocationKind.PROVIDER, PROVIDER, f"sign-in provider {encode('idp', PROVIDER)} of organization"),
        (RevocationKind.IDENTITY_LINK, LINK, f"identity link {encode('lnk', LINK)} of organization"),
        (RevocationKind.DOMAIN, DOMAIN, f"domain {encode('dom', DOMAIN)} of organization"),
        (RevocationKind.SERVICE_ACCOUNT, ACCOUNT, f"service account {encode('sva', ACCOUNT)} of organization"),
        (RevocationKind.LEGAL_HOLD, ORG, "legal hold of organization"),
    ],
)
def test_each_line_names_what_it_revoked(kind: RevocationKind, subject: uuid.UUID, noun: str) -> None:
    fields = {"lost": False, "org_role": "member", "removed": False, "legal_hold": True}
    code, out, _ = run(
        argparse.Namespace(file="-", all_tokens=False),
        CannedReapplication([Revoked.ABSENT]),
        stdin=f"{entry(kind.value, ORG, subject, 5, **fields)}\n",
    )

    assert code == 0
    assert out[0].startswith(f"absent: {noun} {encode('org', ORG)} (journal entry 5")


def test_a_provider_the_organization_still_requires_stays_on_and_the_command_says_to_tell_its_admins() -> None:
    code, out, _ = run(
        argparse.Namespace(file="-", all_tokens=False),
        CannedReapplication([Revoked.REQUIRED]),
        stdin=f"{entry('provider', ORG, PROVIDER, 5, removed=False)}\n",
    )

    assert code == 0
    assert out[0].startswith(f"still required: sign-in provider {encode('idp', PROVIDER)} ")
    assert out[0].endswith(
        "; the organization requires it in the restored database, so it stays on: every admin was told to check "
        "the sign-in settings; tell the organization before writes open"
    )


def test_the_command_says_the_admins_were_told_of_a_member_with_no_successor(tmp_path: Path) -> None:
    code, out, _ = run(
        from_file(tmp_path, [entry("member", ORG, BEN, 6, successor=None)]), CannedReapplication([Revoked.NO_SUCCESSOR])
    )

    assert code == 0
    assert out[0].startswith(f"revoked again with no successor: member {encode('mbr', BEN)} ")
    assert out[0].endswith("; every admin was told to hand their open work to another member")
    assert out[1] == "1 revocation: 1 revoked again with no successor; 0 console sessions ended"


@pytest.mark.parametrize(
    ("outcome", "advice"),
    [
        (Revoked.LAST_ADMIN, f"baton-server admins add {encode('org', ORG)} <member> --ticket <ticket>"),
        (Revoked.FAILED, "the server's log says why"),
    ],
)
def test_the_command_exits_1_and_says_what_to_do_for_a_line_still_waiting(
    tmp_path: Path, outcome: Revoked, advice: str
) -> None:
    lines = [entry("token", ORG, TOKEN, 3, reason="admin"), entry("member", ORG, BEN, 6, successor=None)]

    code, out, _ = run(from_file(tmp_path, lines), CannedReapplication([Revoked.ABSENT, outcome]))

    assert code == 1
    assert out[1].startswith(f"{outcome.value}: member {encode('mbr', BEN)}")
    assert advice in out[1]
    assert out[1].endswith("run this command again" if outcome is Revoked.LAST_ADMIN else "once it is fixed")
    assert (f"(organization {ORG} in psql)" in out[1]) is (outcome is Revoked.LAST_ADMIN)


def test_all_tokens_revokes_everything_without_a_list_and_exits_0() -> None:
    reapplication = CannedReapplication(sessions=5)

    code, out, err = run(argparse.Namespace(file=None, all_tokens=True), reapplication)

    assert (code, err, reapplication.everything, reapplication.given) == (0, "", True, None)
    assert out == [
        "every token revoked: 12 tokens and the watermarks of 3 connector clients in 2 organizations; "
        "5 console sessions ended"
    ]


@pytest.mark.parametrize(("file", "all_tokens"), [(None, False), ("revocations.jsonl", True)], ids=["none", "both"])
def test_the_command_takes_a_list_or_all_tokens_and_starts_nothing_otherwise(
    file: str | None, all_tokens: bool
) -> None:
    reapplication = CannedReapplication()

    code, out, err = run(argparse.Namespace(file=file, all_tokens=all_tokens), reapplication)

    assert (code, out, reapplication.given, reapplication.everything) == (2, [], None, False)
    assert "a list of revocations or --all-tokens" in err


def test_the_command_refuses_a_list_it_cannot_read_and_starts_nothing(tmp_path: Path) -> None:
    reapplication = CannedReapplication()

    code, out, err = run(from_file(tmp_path, [entry("token", ORG, TOKEN, 3, reason="admin"), "{"]), reapplication)

    assert (code, out, reapplication.given) == (2, [], None)
    assert "line 2 is not a revocation" in err


class UniqueViolationError(Exception):
    """A database refusal, as asyncpg raises one: its SQLSTATE, and a message that quotes the row's values."""

    sqlstate = "23505"


async def test_a_failed_line_is_logged_by_its_error_class_and_sqlstate_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """A message or a traceback can quote column values, an email among them: the log keeps the class and the state."""
    reapplication = object.__new__(RevocationReapplication)

    async def refuse(_: ListedRevocation) -> Revoked:
        raise UniqueViolationError("Key (email)=(ana@example.com) already exists.")

    async def no_organizations() -> list[uuid.UUID]:
        return []

    monkeypatch.setattr(reapplication, "_one", refuse)
    monkeypatch.setattr(reapplication, "_organization_ids", no_organizations)

    with structlog.testing.capture_logs() as logs:
        report = await reapplication.reapply([listed(RevocationKind.MEMBER, BEN, 6)])

    assert [line.outcome for line in report.lines] == [Revoked.FAILED]
    assert logs == [
        {
            "event": "revocation re-application failed",
            "log_level": "error",
            "kind": "member",
            "org_id": str(ORG),
            "subject_id": str(BEN),
            "error": "UniqueViolationError",
            "sqlstate": "23505",
        }
    ]


@pytest.mark.parametrize(("hold", "told"), [(False, True), (True, False)])
def test_a_legal_hold_released_again_says_every_admin_was_told(hold: bool, told: bool) -> None:
    code, out, _ = run(
        argparse.Namespace(file="-", all_tokens=False),
        CannedReapplication([Revoked.APPLIED]),
        stdin=f"{entry('legal_hold', ORG, ORG, 5, legal_hold=hold)}\n",
    )

    assert code == 0
    assert out[0].startswith(f"applied again: legal hold of organization {encode('org', ORG)} (journal entry 5")
    assert (
        out[0].endswith("; released: every admin was told, since the erasures applied next can remove members it kept")
        is told
    )


def test_the_grant_and_team_lines_are_read_with_the_member_the_role_left_and_who_took_the_work() -> None:
    listed = parse_revocations(
        [
            entry("team", ORG, TEAM, 4, member=str(BEN), team_role=None, receiver=str(ANA)),
            entry("grant", ORG, PROJECT, 3, member=str(CAT), project_role="viewer", receiver=None),
            entry("team", ORG, TEAM, 5, member=str(CAT), team_role="member", receiver=None),
            entry("grant", ORG, PROJECT, 2, member=str(BEN), project_role=None, receiver=str(ANA)),
        ]
    )

    assert [(item.kind, item.subject_id, item.member_id, item.receiver_id) for item in listed] == [
        (RevocationKind.GRANT, PROJECT, BEN, ANA),
        (RevocationKind.GRANT, PROJECT, CAT, None),
        (RevocationKind.TEAM, TEAM, BEN, ANA),
        (RevocationKind.TEAM, TEAM, CAT, None),
    ]
    assert [(item.project_role, item.team_role) for item in listed] == [
        (None, None),
        (ProjectRole.VIEWER, None),
        (None, None),
        (None, TeamRole.MEMBER),
    ]


@pytest.mark.parametrize(
    "bad",
    [
        entry("grant", ORG, PROJECT, 3, project_role=None, receiver=None),
        entry("grant", ORG, PROJECT, 3, member="Ben", project_role=None, receiver=None),
        entry("grant", ORG, PROJECT, 3, member=str(BEN), receiver=None),
        entry("grant", ORG, PROJECT, 3, member=str(BEN), project_role="owner", receiver=None),
        entry("grant", ORG, PROJECT, 3, member=str(BEN), project_role=None),
        entry("grant", ORG, PROJECT, 3, member=str(BEN), project_role=None, receiver="Ana"),
        entry("team", ORG, TEAM, 3, member=str(BEN), team_role="maintainer", receiver=None),
        entry("team", ORG, TEAM, 3, member=str(BEN), receiver=None),
    ],
    ids=[
        "no-member",
        "member-name",
        "no-role",
        "unknown-role",
        "no-receiver",
        "receiver-name",
        "unknown-team-role",
        "no-team-role",
    ],
)
def test_a_grant_or_team_line_without_what_it_needs_is_refused(bad: str) -> None:
    with pytest.raises(RevocationListError, match=r"^line 1 "):
        parse_revocations([bad])


def test_a_teams_only_lead_is_named_with_what_to_do_and_does_not_block_writes() -> None:
    code, out, _ = run(
        argparse.Namespace(file="-", all_tokens=False),
        CannedReapplication([Revoked.LAST_LEAD]),
        stdin=f"{entry('team', ORG, TEAM, 5, member=str(BEN), team_role=None, receiver=None)}\n",
    )

    assert code == 0
    assert out[0].startswith(
        f"last lead: membership in team {encode('team', TEAM)} of member {encode('mbr', BEN)} of organization "
        f"{encode('org', ORG)} (journal entry 5, recorded {T})"
    )
    assert out[0].endswith(
        "every admin was told to make another person a lead, then change this one again; "
        "tell the organization before writes open"
    )
