"""Creating again, after a restore, the data requests the restore lost (ADR 0037 decision 11, D814), on in-memory
ports: the list ``deploy/postgres/data-requests.sql`` writes, what each of its lines does, and what ``baton-server
data-requests reapply`` prints and answers. On PostgreSQL 17: ``tests/integration/test_data_requests_reapply.py``."""

import argparse
import contextlib
import datetime as dt
import io
import json
import uuid
from collections.abc import AsyncIterator, Sequence
from typing import Any

import pytest
import structlog

from baton_protocol.ids import encode
from baton_server.privacy.adapters import data_requests_command
from baton_server.privacy.application.restore import (
    DataRequestList,
    DataRequestListError,
    DataRequestReapplication,
    ListedDataRequest,
    ListedHead,
    RecreatedRequest,
    parse_data_requests,
)
from baton_server.privacy.application.services import DataRequestService
from baton_server.privacy.application.work import AskedEntry, DataRequestWork, Recreated
from baton_server.privacy.domain.requests import ERASURE_DUE, EXPORT_DUE, RequestKind, RequestState
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.privacy.fakes import ORG, MemberRow, World, member, person
from packages.server.tests.unit.shared.clock import START

OTHER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-000000000001")
REQUEST = uuid.uuid5(uuid.NAMESPACE_URL, "dsr:lost")
SECOND = uuid.uuid5(uuid.NAMESPACE_URL, "dsr:second")
ASKED = START - dt.timedelta(minutes=30)
HEAD = START - dt.timedelta(minutes=10)
ADA = person("ada", role=OrgRole.ADMIN, stepped_up=START + dt.timedelta(minutes=10))
CITED = "asked before the restore: journal entry 1042 of the replaced database, recorded 2026-12-21T09:30:00.000000Z"


def time(moment: dt.datetime) -> str:
    return moment.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def head(seq: int = 5000, at: dt.datetime = HEAD) -> str:
    return json.dumps({"kind": "head", "seq": seq, "recorded_at": time(at)})


def lost(**fields: Any) -> str:
    line: dict[str, Any] = {
        "kind": "data_request",
        "org": str(ORG),
        "id": str(REQUEST),
        "seq": 1042,
        "recorded_at": time(ASKED),
        "request_kind": "erasure",
        "member": str(member("ben")),
        "approved": False,
    }
    return json.dumps({**line, **fields})


@pytest.fixture
def world() -> World:
    found = World()
    found.people.admins = [member("ada")]
    return found


def work(world: World) -> DataRequestWork:
    return DataRequestWork(
        world.requests,
        world.people,
        world.profiles,
        world.source_list(),
        world.sweep,
        world.notices,
        world.journal,
        world.clock,
    )


async def recreate(
    world: World,
    *,
    request_id: uuid.UUID = REQUEST,
    org_id: uuid.UUID = ORG,
    kind: RequestKind = RequestKind.ERASURE,
    name: str = "ben",
    asked: dt.datetime = ASKED,
    approved: bool = False,
    head_at: dt.datetime = HEAD,
    since: dt.datetime = START,
) -> Recreated:
    """``since`` is ``START``: the restored database's newest entry before any write."""
    entry = AskedEntry(1042, asked)
    return await work(world).recreate_after_restore(
        org_id, request_id, kind, member(name), entry, approved=approved, head_at=head_at, since=since
    )


async def an_entry_at_start(world: World) -> None:
    """The restored organization's chain ends at ``START``: Ana asked for her data then."""
    await DataRequestService(world.requests, world.people, world.notices, world.journal, world.clock).ask(
        person("ana"), RequestKind.EXPORT, None, None
    )


# -- the list ---------------------------------------------------------------------------------------------------------


def test_the_list_is_its_head_then_each_request_in_its_organizations_journal_order() -> None:
    listing = parse_data_requests(
        [
            head(),
            lost(id=str(SECOND), seq=1050, request_kind="export", member=str(member("ana")), approved=False),
            "",
            lost(approved=True),
            lost(approved=True),
        ]
    )

    assert listing.head == ListedHead(5000, HEAD)
    assert listing.requests == [
        ListedDataRequest(ORG, 1042, REQUEST, ASKED, RequestKind.ERASURE, member("ben"), True),
        ListedDataRequest(ORG, 1050, SECOND, ASKED, RequestKind.EXPORT, member("ana"), False),
    ]


@pytest.mark.parametrize(
    "bad",
    [
        "not json",
        "[1, 2]",
        lost(kind="revocation"),
        lost(request_kind="portability"),
        lost(id="dsr_lost"),
        lost(org="acme"),
        lost(member="Ben"),
        lost(seq=0),
        lost(seq="1042"),
        lost(recorded_at="2026-12-21T09:30:00"),
        lost(approved="yes"),
        json.dumps({"kind": "head", "seq": -1, "recorded_at": time(HEAD)}),
        json.dumps({"kind": "head", "seq": 5000, "recorded_at": "2026-12-21T09:50:00"}),
    ],
    ids=[
        "not-json",
        "not-an-object",
        "other-kind",
        "other-request-kind",
        "id-not-a-uuid",
        "organization-not-a-uuid",
        "member-not-a-uuid",
        "seq-zero",
        "seq-text",
        "time-without-zone",
        "approved-text",
        "head-seq-negative",
        "head-time-without-zone",
    ],
)
def test_a_malformed_line_refuses_the_whole_list_by_its_number(bad: str) -> None:
    with pytest.raises(DataRequestListError, match=r"^line 2 "):
        parse_data_requests([head(), bad, lost()])


@pytest.mark.parametrize("field", ["request_kind", "recorded_at", "member"])
def test_a_refused_line_names_its_field_and_never_quotes_its_value(field: str) -> None:
    with pytest.raises(DataRequestListError) as refused:
        parse_data_requests([head(), lost(**{field: "ana.garcia@example.com"})])

    assert str(refused.value) == f"line 2 is not a data request ({field})"
    assert "@" not in str(refused.value)


@pytest.mark.parametrize("lines", [[lost()], [head(), head(seq=5001), lost()]], ids=["no-head", "two-heads"])
def test_a_list_without_exactly_one_head_line_is_refused(lines: list[str]) -> None:
    with pytest.raises(DataRequestListError, match=r"head"):
        parse_data_requests(lines)


# -- one line ---------------------------------------------------------------------------------------------------------


async def test_a_lost_request_is_created_again_with_its_first_asked_time_and_deadline_as_system(world: World) -> None:
    await an_entry_at_start(world)

    assert await recreate(world) is Recreated.RECREATED

    request = world.requests.rows[REQUEST]
    assert (request.kind, request.member_id, request.requested_by_member_id) == (
        RequestKind.ERASURE,
        member("ben"),
        member("ben"),
    )
    assert (request.state, request.created_at, request.due_at) == (RequestState.REQUESTED, ASKED, ASKED + ERASURE_DUE)
    (created,) = [entry for entry in world.entries() if entry.subject_id == str(REQUEST)]
    assert (created.type, created.attribution.trust) == ("data_request.created", TrustLevel.SYSTEM)
    assert created.payload == {"kind": "erasure", "member": str(member("ben")), "asked_at": time(ASKED)}
    assert [text.body for text in created.texts] == [CITED]
    ((admins, about, summary),) = world.notices.of_requests
    assert (admins, about) == ((member("ada"),), REQUEST)
    assert summary == (
        f"A restore lost erasure request {encode('dsr', REQUEST)} of member {encode('mbr', member('ben'))}, asked "
        f"{time(ASKED)}: it is created again with its first deadline, {time(ASKED + ERASURE_DUE)}."
    )


async def test_one_approved_before_the_restore_comes_back_requested_under_a_legal_hold_too(world: World) -> None:
    await an_entry_at_start(world)
    world.people.organization_row.legal_hold = True

    assert await recreate(world, approved=True) is Recreated.RECREATED

    assert world.requests.rows[REQUEST].state is RequestState.REQUESTED
    assert world.requests.rows[REQUEST].approved_by_member_id is None
    assert "data_request.approved" not in world.types()
    ((_, _, summary),) = world.notices.of_requests
    assert summary.endswith(" It was approved before the restore: approve it again for it to run.")


async def test_a_lost_export_comes_back_due_for_the_job_with_its_first_deadline(world: World) -> None:
    await an_entry_at_start(world)

    assert await recreate(world, kind=RequestKind.EXPORT) is Recreated.RECREATED

    request = world.requests.rows[REQUEST]
    assert (request.due_at, request.due_for_work) == (ASKED + EXPORT_DUE, True)


async def test_running_it_again_finds_the_request_present_and_changes_nothing(world: World) -> None:
    await an_entry_at_start(world)
    await recreate(world)
    entries, notices = len(world.entries()), len(world.notices.of_requests)

    assert await recreate(world) is Recreated.PRESENT

    assert (len(world.entries()), len(world.notices.of_requests)) == (entries, notices)


async def test_a_member_erased_already_or_with_another_open_request_of_that_kind_gets_none(world: World) -> None:
    await an_entry_at_start(world)
    world.people.people[member("ben")] = MemberRow("erased")

    assert await recreate(world) is Recreated.ERASED
    assert await recreate(world, request_id=SECOND, kind=RequestKind.EXPORT, name="ana") is Recreated.OPEN_ALREADY

    assert REQUEST not in world.requests.rows
    assert SECOND not in world.requests.rows
    assert world.notices.of_requests == []


@pytest.mark.parametrize(
    ("org_id", "name"), [(OTHER, "ben"), (ORG, "nobody"), (ORG, "pat")], ids=["organization", "member", "placeholder"]
)
async def test_an_organization_or_member_the_restored_database_does_not_hold_as_a_person_is_absent(
    world: World, org_id: uuid.UUID, name: str
) -> None:
    await an_entry_at_start(world)
    world.people.people[member("pat")] = MemberRow(kind="placeholder")

    assert await recreate(world, org_id=org_id, name=name) is Recreated.ABSENT

    assert REQUEST not in world.requests.rows


@pytest.mark.parametrize(
    ("asked", "head_at"),
    [
        (HEAD + dt.timedelta(seconds=1), HEAD),
        (START + dt.timedelta(minutes=5), START + dt.timedelta(hours=1)),
        (START - dt.timedelta(hours=1, seconds=1), HEAD),
    ],
    ids=["after-the-head", "after-now", "over-an-hour-before-since"],
)
async def test_an_asked_time_outside_the_window_changes_nothing(
    world: World, asked: dt.datetime, head_at: dt.datetime
) -> None:
    await an_entry_at_start(world)

    assert await recreate(world, asked=asked, head_at=head_at) is Recreated.OUT_OF_WINDOW

    assert REQUEST not in world.requests.rows
    assert world.notices.of_requests == []


@pytest.mark.parametrize("written_first", [False, True], ids=["first-write", "after-an-earlier-steps-write"])
async def test_requests_asked_after_the_restored_moment_come_back_when_the_run_is_hours_later(
    world: World, written_first: bool
) -> None:
    """The restored chain ends at ``START``; the operator runs the command three hours later. Each line's own
    ``data_request.created``, and a write of the steps before it (revocations, erasures), is journaled at that later
    time: neither moves the window."""
    await an_entry_at_start(world)
    world.clock.advance(hours=3)
    if written_first:
        await DataRequestService(world.requests, world.people, world.notices, world.journal, world.clock).ask(
            person("ada"), RequestKind.EXPORT, None, None
        )
    head_at = START + dt.timedelta(hours=2)

    first = await recreate(world, asked=START + dt.timedelta(minutes=10), head_at=head_at)
    second = await recreate(
        world, request_id=SECOND, kind=RequestKind.EXPORT, asked=START + dt.timedelta(minutes=20), head_at=head_at
    )

    assert (first, second) == (Recreated.RECREATED, Recreated.RECREATED)
    assert {REQUEST, SECOND} <= set(world.requests.rows)


# -- the command ------------------------------------------------------------------------------------------------------


class CannedReapplication:
    def __init__(self, outcomes: Sequence[Recreated]) -> None:
        self.outcomes = outcomes
        self.given: DataRequestList | None = None
        self.since: dt.datetime | None = None

    async def reapply(self, listing: DataRequestList, *, since: dt.datetime) -> list[RecreatedRequest]:
        self.given, self.since = listing, since
        return [RecreatedRequest(item, outcome) for item, outcome in zip(listing.requests, self.outcomes, strict=True)]


def run(stdin: str, reapplication: CannedReapplication, since: dt.datetime = START) -> tuple[int, list[str], str]:
    class Beans:
        def get_bean(self, bean_type: type[Any]) -> Any:
            assert bean_type is DataRequestReapplication
            return reapplication

    @contextlib.asynccontextmanager
    async def start() -> AsyncIterator[Beans]:
        yield Beans()

    out, err = io.StringIO(), io.StringIO()
    code = data_requests_command.command(
        argparse.Namespace(file="-", since=since), start=start, out=out, err=err, stdin=io.StringIO(stdin)
    )
    return code, out.getvalue().splitlines(), err.getvalue()


def test_the_command_prints_each_request_by_its_ids_then_a_total_and_exits_0() -> None:
    listing = "\n".join([head(), lost(), lost(id=str(SECOND), seq=1050, request_kind="export")])

    code, out, err = run(listing, CannedReapplication([Recreated.RECREATED, Recreated.PRESENT]))

    assert (code, err) == (0, "")
    organization, ben = encode("org", ORG), encode("mbr", member("ben"))
    assert out == [
        f"re-created: erasure request {encode('dsr', REQUEST)} of member {ben} of organization {organization} "
        f"(journal entry 1042, recorded {time(ASKED)}); every admin was told",
        f"present: export request {encode('dsr', SECOND)} of member {ben} of organization {organization} "
        f"(journal entry 1050, recorded {time(ASKED)})",
        "2 data requests: 1 re-created, 1 present",
    ]


@pytest.mark.parametrize("outcome", [Recreated.OUT_OF_WINDOW, Recreated.FAILED])
def test_a_line_out_of_window_or_failed_exits_1_and_says_what_to_do(outcome: Recreated) -> None:
    code, out, _ = run(f"{head()}\n{lost()}", CannedReapplication([outcome]))

    assert code == 1
    assert out[0].startswith(f"{outcome.value}: erasure request {encode('dsr', REQUEST)} ")
    assert "; " in out[0]


@pytest.mark.parametrize("outcome", [Recreated.ERASED, Recreated.OPEN_ALREADY, Recreated.ABSENT])
def test_a_line_that_needs_nothing_exits_0(outcome: Recreated) -> None:
    code, _, _ = run(f"{head()}\n{lost()}", CannedReapplication([outcome]))

    assert code == 0


def test_a_refused_list_exits_2_and_starts_nothing() -> None:
    reapplication = CannedReapplication([])

    code, out, err = run(f"{head()}\n{lost(request_kind='portability')}", reapplication)

    assert (code, out, reapplication.given) == (2, [], None)
    assert err.startswith("baton-server data-requests reapply: -: line 2 is not a data request")


def parser() -> argparse.ArgumentParser:
    found = argparse.ArgumentParser(prog="baton-server data-requests")
    data_requests_command.add_arguments(found)
    return found


def test_since_is_read_as_psql_prints_it_and_bounds_every_line() -> None:
    arguments = parser().parse_args(["reapply", "-", "--since", "2026-12-22 10:14:00.5+01"])
    reapplication = CannedReapplication([Recreated.RECREATED])

    code, _, _ = run(f"{head()}\n{lost()}", reapplication, since=arguments.since)

    assert code == 0
    assert reapplication.since == dt.datetime(2026, 12, 22, 9, 14, 0, 500000, tzinfo=dt.UTC)


@pytest.mark.parametrize("since", [None, "2026-12-22 09:14:00", "yesterday"], ids=["missing", "no-zone", "not-a-time"])
def test_a_since_missing_without_a_zone_or_not_a_time_is_refused_before_anything_runs(since: str | None) -> None:
    with pytest.raises(SystemExit) as refused:
        parser().parse_args(["reapply", "-", *([] if since is None else ["--since", since])])

    assert refused.value.code == 2


class SerializationFailureError(Exception):
    sqlstate = "40001"


async def test_a_failed_line_is_logged_by_its_kind_organization_request_error_class_and_sqlstate_only(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing(*_: Any, **__: Any) -> Recreated:
        raise SerializationFailureError("ben@acme.test asked")

    listing = parse_data_requests([head(), lost()])
    reapplication = DataRequestReapplication(work(world))
    monkeypatch.setattr(reapplication, "_one", failing)

    with structlog.testing.capture_logs() as logs:
        (done,) = await reapplication.reapply(listing, since=START)

    assert done.outcome is Recreated.FAILED
    (logged,) = [log for log in logs if log["event"] == "data request re-creation failed"]
    assert {key: value for key, value in logged.items() if key not in ("event", "log_level")} == {
        "request_kind": "erasure",
        "org_id": str(ORG),
        "request_id": str(REQUEST),
        "error": "SerializationFailureError",
        "sqlstate": "40001",
    }
