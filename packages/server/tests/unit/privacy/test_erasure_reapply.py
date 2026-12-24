"""Applying again, after a restore, an erasure the restore lost, on in-memory ports: what each member of the restored
database needs, the erasure list ``deploy/postgres/erasures.sql`` writes, and what ``baton-server erasures reapply``
prints and answers."""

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
from baton_server.privacy.adapters import restore_command
from baton_server.privacy.application.restore import (
    ErasureListError,
    ErasureReapplication,
    ListedErasure,
    ReappliedErasure,
    parse_erasures,
)
from baton_server.privacy.application.services import DataRequestService
from baton_server.privacy.application.work import DataRequestWork, Outcome, Reapplied
from baton_server.privacy.domain.requests import RequestKind, RequestState
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.privacy.fakes import ORG, MemberRow, World, member, person
from packages.server.tests.unit.shared.clock import START

ANA = person("ana")
ADA = person("ada", role=OrgRole.ADMIN, stepped_up=START + dt.timedelta(minutes=10))
RECORDED = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)
T = "2026-12-22T09:00:00Z"


@pytest.fixture
def world() -> World:
    return World()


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


def service(world: World) -> DataRequestService:
    return DataRequestService(world.requests, world.people, world.notices, world.journal, world.clock)


async def test_a_deactivated_member_the_restore_brought_back_is_erased_in_the_jobs_order(world: World) -> None:
    await service(world).ask(ANA, RequestKind.EXPORT, None, "for my records")
    world.people.people[member("ana")] = MemberRow("deactivated")

    assert await work(world).reapply(ORG, member("ana")) is Reapplied.REAPPLIED

    assert world.people.locked == [member("ana")]
    assert world.people.erased == [member("ana")]
    assert world.sweep.calls == [(member("ana"), "former member 1")]
    assert world.store.texts, "her request's reason is a text she wrote"
    assert all(text_id in world.store.erased for text_id in world.store.texts)
    assert "data_request.completed" not in world.types(), "no erasure request of hers was restored"


async def test_her_approved_erasure_request_the_restore_brought_back_completes(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.ERASURE, None, None)
    world.people.people[member("ana")] = MemberRow("deactivated")
    await service(world).answer(ADA, request.id, approve=True, reason=None)

    assert await work(world).reapply(ORG, member("ana")) is Reapplied.REAPPLIED

    assert world.people.erased == [member("ana")]
    assert world.requests.rows[request.id].state is RequestState.COMPLETED
    assert world.types()[-1] == "data_request.completed"
    assert await work(world).process(ORG, request.id) is Outcome.NOTHING
    assert world.people.erased == [member("ana")], "the job finds her erasure done"


async def test_a_request_still_to_be_answered_stays_open_for_the_admin(world: World) -> None:
    request = await service(world).ask(ANA, RequestKind.ERASURE, None, None)
    world.people.people[member("ana")] = MemberRow("deactivated")

    assert await work(world).reapply(ORG, member("ana")) is Reapplied.REAPPLIED

    assert world.people.erased == [member("ana")]
    assert world.requests.rows[request.id].state is RequestState.REQUESTED


async def test_an_erased_member_is_left_as_restored(world: World) -> None:
    world.people.people[member("ana")] = MemberRow("erased")

    assert await work(world).reapply(ORG, member("ana")) is Reapplied.ALREADY_ERASED

    assert world.people.erased == []
    assert world.people.deactivated == []
    assert world.sweep.calls == []


async def test_an_active_member_is_deactivated_again_to_the_recorded_successor_then_erased(world: World) -> None:
    """She was deactivated after the restored moment too: her work goes to Ada, whom her deactivation named."""
    assert await work(world).reapply(ORG, member("ana"), member("ada")) is Reapplied.DEACTIVATED

    assert world.people.deactivated == [(member("ana"), member("ada"))]
    assert world.people.erased == [member("ana")]
    assert world.notices.to_admins == []


async def test_an_active_member_whose_successor_the_restore_lacks_is_erased_and_the_admins_are_told(
    world: World,
) -> None:
    world.people.admins = [member("ada"), member("ana")]

    assert await work(world).reapply(ORG, member("ana"), member("zoe")) is Reapplied.NO_SUCCESSOR

    assert world.people.deactivated == [(member("ana"), member("zoe"))]
    assert world.people.erased == [member("ana")]
    ((admins, about, summary),) = world.notices.to_admins
    assert (admins, about) == ((member("ada"),), member("ana"))
    assert summary.startswith("former member 1 was deactivated again after a restore, with no successor")
    assert "Ana" not in summary


async def test_a_member_the_restored_database_does_not_hold_needs_nothing(world: World) -> None:
    assert await work(world).reapply(ORG, member("zoe")) is Reapplied.ABSENT
    assert world.people.erased == []


async def test_a_legal_hold_leaves_the_erasure_to_the_people_who_set_it(world: World) -> None:
    """A deactivation touches no personal data: she leaves again at once, and only her erasure waits for the hold."""
    world.people.organization_row.legal_hold = True

    assert await work(world).reapply(ORG, member("ana"), member("ada")) is Reapplied.HELD

    assert world.people.deactivated == [(member("ana"), member("ada"))]
    assert world.people.erased == []
    assert world.sweep.calls == []
    assert world.notices.to_admins == []


async def test_a_held_member_with_no_successor_is_deactivated_and_the_admins_are_told_without_a_pseudonym(
    world: World,
) -> None:
    world.people.organization_row.legal_hold = True
    world.people.admins = [member("ada"), member("ana")]

    assert await work(world).reapply(ORG, member("ana"), member("zoe")) is Reapplied.HELD

    assert world.people.deactivated == [(member("ana"), member("zoe"))]
    assert world.people.erased == []
    ((admins, about, summary),) = world.notices.to_admins
    assert (admins, about) == ((member("ada"),), member("ana"))
    assert summary.startswith("a member was deactivated again after a restore, with no successor")
    assert "legal hold" in summary


async def test_the_only_active_admin_waits_for_the_operator_to_make_another_person_admin(world: World) -> None:
    """The last-admin rule refuses her deactivation, so nothing is changed and the rerun goes on once she is not."""
    world.people.admins = [member("ana")]

    assert await work(world).reapply(ORG, member("ana"), member("ada")) is Reapplied.LAST_ADMIN

    assert world.people.deactivated == []
    assert world.people.erased == []
    world.people.admins = [member("ana"), member("ben")]
    assert await work(world).reapply(ORG, member("ana"), member("ada")) is Reapplied.DEACTIVATED
    assert world.people.erased == [member("ana")]


async def test_a_held_member_deactivated_in_the_restored_database_is_left_deactivated(world: World) -> None:
    world.people.organization_row.legal_hold = True
    world.people.people[member("ana")] = MemberRow("deactivated")

    assert await work(world).reapply(ORG, member("ana"), member("ada")) is Reapplied.HELD

    assert world.people.deactivated == []
    assert world.people.erased == []


def line(
    org: uuid.UUID,
    member_id: uuid.UUID,
    seq: int,
    recorded_at: str = "2026-12-22T09:00:00.000000Z",
    successor: uuid.UUID | None = None,
) -> str:
    fields = {"org": str(org), "member": str(member_id), "seq": seq, "recorded_at": recorded_at}
    return json.dumps({**fields, "successor": str(successor) if successor is not None else None})


def test_the_list_is_read_in_each_organizations_journal_order_once_per_erasure() -> None:
    other = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-000000000001")
    lines = [line(ORG, member("ben"), 12), "", line(other, member("eve"), 3), line(ORG, member("ana"), 7)]

    listed = parse_erasures([*lines, lines[0]])

    assert [(item.org_id, item.seq, item.member_id) for item in listed] == sorted(
        [(other, 3, member("eve")), (ORG, 7, member("ana")), (ORG, 12, member("ben"))]
    )
    assert listed[0].recorded_at == RECORDED


def test_the_list_carries_the_successor_of_each_members_last_deactivation() -> None:
    listed = parse_erasures([line(ORG, member("ana"), 7, successor=member("ada")), line(ORG, member("ben"), 8)])

    assert [(item.member_id, item.successor_id) for item in listed] == [
        (member("ana"), member("ada")),
        (member("ben"), None),
    ]


@pytest.mark.parametrize(
    "bad",
    [
        "not json",
        "[1, 2]",
        json.dumps({"org": str(ORG), "seq": 1, "recorded_at": "2026-12-22T09:00:00Z"}),
        json.dumps({"org": "acme", "member": str(member("ana")), "seq": 1, "recorded_at": "2026-12-22T09:00:00Z"}),
        json.dumps({"org": str(ORG), "member": str(member("ana")), "seq": 0, "recorded_at": "2026-12-22T09:00:00Z"}),
        json.dumps({"org": str(ORG), "member": str(member("ana")), "seq": True, "recorded_at": "2026-12-22T09:00:00Z"}),
        json.dumps({"org": str(ORG), "member": str(member("ana")), "seq": 1, "recorded_at": "2026-12-22T09:00:00"}),
        json.dumps({"org": str(ORG), "member": str(member("ana")), "seq": 1, "recorded_at": T, "successor": "Ada"}),
    ],
)
def test_a_line_that_is_not_an_erasure_is_refused_by_its_number(bad: str) -> None:
    with pytest.raises(ErasureListError, match=r"^line 2 "):
        parse_erasures([line(ORG, member("ben"), 12), bad])


class CannedReapplication:
    def __init__(self, outcomes: dict[uuid.UUID, Reapplied]) -> None:
        self.outcomes = outcomes
        self.given: list[ListedErasure] = []

    async def reapply(self, erasures: Sequence[ListedErasure]) -> list[ReappliedErasure]:
        self.given = list(erasures)
        return [ReappliedErasure(item, self.outcomes[item.member_id]) for item in erasures]


class CannedBeans:
    def __init__(self, reapplication: CannedReapplication) -> None:
        self.reapplication = reapplication

    def get_bean(self, bean_type: type[Any]) -> Any:
        assert bean_type is ErasureReapplication
        return self.reapplication


def run(tmp_path: Path, lines: list[str], outcomes: dict[uuid.UUID, Reapplied]) -> tuple[int, str, str, list[Any]]:
    listing = tmp_path / "erasures.jsonl"
    listing.write_text("".join(f"{item}\n" for item in lines), encoding="utf-8")
    reapplication = CannedReapplication(outcomes)

    @contextlib.asynccontextmanager
    async def start() -> AsyncIterator[CannedBeans]:
        yield CannedBeans(reapplication)

    out, err = io.StringIO(), io.StringIO()
    code = restore_command.command(argparse.Namespace(file=str(listing)), start=start, out=out, err=err)
    return code, out.getvalue(), err.getvalue(), reapplication.given


def test_the_command_prints_each_erasure_by_its_ids_and_exits_0_when_nothing_waits(tmp_path: Path) -> None:
    lines = [line(ORG, member("ana"), 7), line(ORG, member("ben"), 12)]

    code, out, err, given = run(
        tmp_path, lines, {member("ana"): Reapplied.REAPPLIED, member("ben"): Reapplied.ALREADY_ERASED}
    )

    assert (code, err) == (0, "")
    assert [item.seq for item in given] == [7, 12]
    assert out.splitlines() == [
        f"re-applied: member {encode('mbr', member('ana'))} of organization {encode('org', ORG)} "
        "(journal entry 7, recorded 2026-12-22T09:00:00.000000Z)",
        f"already erased: member {encode('mbr', member('ben'))} of organization {encode('org', ORG)} "
        "(journal entry 12, recorded 2026-12-22T09:00:00.000000Z)",
        "2 erasures: 1 re-applied, 1 already erased",
    ]


@pytest.mark.parametrize("outcome", [Reapplied.HELD, Reapplied.FAILED])
def test_the_command_exits_1_and_says_what_to_do_for_a_member_still_waiting(tmp_path: Path, outcome: Reapplied) -> None:
    lines = [line(ORG, member("ana"), 7), line(ORG, member("ben"), 12)]

    code, out, _, _ = run(tmp_path, lines, {member("ana"): Reapplied.ABSENT, member("ben"): outcome})

    assert code == 1
    waiting = out.splitlines()[1]
    assert waiting.startswith(f"{outcome.value}: member {encode('mbr', member('ben'))}")
    assert "run this command again" in waiting
    assert out.splitlines()[-1] == f"2 erasures: 1 absent, 1 {outcome.value}"


def test_the_command_exits_1_and_names_the_command_that_makes_another_person_admin(tmp_path: Path) -> None:
    code, out, _, _ = run(tmp_path, [line(ORG, member("ana"), 7)], {member("ana"): Reapplied.LAST_ADMIN})

    assert code == 1
    waiting = out.splitlines()[0]
    assert waiting.startswith(f"last admin: member {encode('mbr', member('ana'))}")
    assert f"baton-server admins add {encode('org', ORG)} <member> --ticket <ticket>" in waiting
    assert waiting.endswith("then run this command again")


def test_the_command_says_the_admins_were_told_of_a_member_with_no_successor_and_exits_0(tmp_path: Path) -> None:
    code, out, _, _ = run(tmp_path, [line(ORG, member("ana"), 7)], {member("ana"): Reapplied.NO_SUCCESSOR})

    assert code == 0
    assert out.splitlines()[0].endswith("; every admin was told to hand their open work to another member")


def test_the_command_refuses_a_list_it_cannot_read_and_starts_nothing(tmp_path: Path) -> None:
    code, out, err, given = run(tmp_path, [line(ORG, member("ana"), 7), "{"], {})

    assert (code, out, given) == (2, "", [])
    assert "line 2 is not an erasure" in err


class UniqueViolationError(Exception):
    """A database refusal, as asyncpg raises one: its SQLSTATE, and a message that quotes the row's values."""

    sqlstate = "23505"


async def test_a_failed_erasure_is_logged_by_its_error_class_and_sqlstate_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """A message or a traceback can quote column values, an email among them: the log keeps the class and the state."""
    reapplication = ErasureReapplication(object.__new__(DataRequestWork))

    async def refuse(*_: object) -> Reapplied:
        raise UniqueViolationError("Key (email)=(ana@example.com) already exists.")

    monkeypatch.setattr(reapplication, "_one", refuse)
    erasure = ListedErasure(ORG, 7, member("ana"), RECORDED)

    with structlog.testing.capture_logs() as logs:
        (done,) = await reapplication.reapply([erasure])

    assert done.outcome is Reapplied.FAILED
    assert logs == [
        {
            "event": "erasure re-application failed",
            "log_level": "error",
            "org_id": str(ORG),
            "member_id": str(member("ana")),
            "error": "UniqueViolationError",
            "sqlstate": "23505",
        }
    ]
