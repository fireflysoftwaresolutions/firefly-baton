"""Run, step, decision and message use cases against in-memory ports: who may change what, versioned writes, the
calibration a run starts with, approvals through the ledger, guided decisions in the inbox, and execution's
published reads for the ledger and knowledge."""

import datetime as dt
import uuid

import pytest

from baton_protocol.ids import encode
from baton_server.execution.application.runs import StepChanges
from baton_server.execution.domain.work import RunMode, RunState, Step, StepState
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, PreconditionRequired, StaleVersion
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.execution.world import (
    ANA,
    BEN,
    PROJECT,
    World,
    device_principal,
    session_principal,
)
from packages.server.tests.unit.shared.clock import START


async def started_run(world: World, *steps: Step, mode: RunMode = RunMode.AUTO) -> tuple[Principal, uuid.UUID]:
    session = (await world.start()).session
    principal = session_principal(session.id)
    run = await world.runs.start_run(
        principal,
        goal="ship refunds",
        mode=mode,
        kind_of_work="backend",
        estimate_minutes=60,
        project_id=None,
        session_id=None,
        steps=steps,
    )
    return principal, run.id


def journal(world: World, kind: str) -> list[dict[str, object]]:
    return [
        dict(entry.payload)
        for entries in world.journal_store.entries_by_chain.values()
        for entry in entries
        if entry.type == kind
    ]


async def test_a_run_starts_in_its_sessions_project_with_the_calibration_of_its_kind_of_work() -> None:
    world = World()
    people = [uuid.UUID(int=n) for n in (1, 2, 3)]
    world.state.calibration_rows = [(60, 84.0, people[0]), (60, 72.0, people[1]), (60, 96.0, people[2])]
    principal, run_id = await started_run(world, Step(uuid.uuid4(), 0, "api", estimate_minutes=60))
    run = await world.runs.run(principal, run_id)
    assert run.project_id == PROJECT.project_id
    (started,) = journal(world, "run.started")
    assert started["calibration_ratio_permille"] == 1400
    assert started["steps"] == 1


async def test_a_run_of_a_project_the_caller_cannot_see_is_unknown() -> None:
    world = World()
    principal, run_id = await started_run(world)
    reader = device_principal(BEN, uuid.uuid4())
    assert (await world.runs.run(reader, run_id)).id == run_id
    world.projects.outsiders.add(BEN)
    with pytest.raises(NotFound):
        await world.runs.run(reader, run_id)
    assert (await world.runs.run(principal, run_id)).id == run_id


async def test_updating_a_step_needs_the_version_read() -> None:
    world = World()
    principal, run_id = await started_run(world, Step(uuid.uuid4(), 0, "design"))
    step_id = (await world.runs.run(principal, run_id)).steps[0].id
    changes = StepChanges(estimate_minutes=45)
    with pytest.raises(PreconditionRequired):
        await world.runs.update_step(principal, run_id, step_id, changes, base_version=None, why=None)
    with pytest.raises(StaleVersion):
        await world.runs.update_step(principal, run_id, step_id, changes, base_version=2, why=None)
    _, step = await world.runs.update_step(principal, run_id, step_id, changes, base_version=1, why="smaller")
    assert (step.estimate_minutes, step.version) == (45, 2)
    (changed,) = journal(world, "step.changed")
    assert changed["changed"] == ["estimate_minutes"]


async def test_only_the_assignee_or_the_owner_moves_a_step() -> None:
    world = World()
    principal, run_id = await started_run(world, Step(uuid.uuid4(), 0, "review", assignee_member_id=BEN))
    step_id = (await world.runs.run(principal, run_id)).steps[0].id
    stranger = device_principal(uuid.uuid4(), uuid.uuid4())
    with pytest.raises(Forbidden):
        await world.runs.transition_step(stranger, run_id, step_id, "start")
    _, step = await world.runs.transition_step(device_principal(BEN, uuid.uuid4()), run_id, step_id, "start")
    assert step.state is StepState.RUNNING


async def test_a_guided_decision_waits_in_its_persons_inbox_and_an_auto_one_does_not() -> None:
    world = World()
    principal, run_id = await started_run(world, mode=RunMode.GUIDED)
    guided = await world.runs.open_decision(
        principal,
        question="Keep empty lines?",
        options=[("A", "Skip"), ("B", "Keep")],
        recommended="A",
        mode=None,
        run_id=run_id,
        project_id=None,
        addressee_member_id=None,
    )
    await world.runs.open_decision(
        principal,
        question="Retry twice?",
        options=[("A", "Yes"), ("B", "No")],
        recommended="A",
        mode=RunMode.AUTO,
        run_id=run_id,
        project_id=None,
        addressee_member_id=None,
    )
    assert world.inbox.waiting == [(ANA, guided.id)]


async def test_steps_a_decision_names_wait_for_their_approval_through_the_ledger() -> None:
    world = World()
    principal, run_id = await started_run(world, Step(uuid.uuid4(), 0, "api"))
    step_id = (await world.runs.run(principal, run_id)).steps[0].id
    await world.runs.open_decision(
        principal,
        question="Ship the api?",
        options=[("A", "Yes"), ("B", "No")],
        recommended="A",
        mode=RunMode.AUTO,
        run_id=run_id,
        project_id=None,
        addressee_member_id=None,
        approves_step_ids=(step_id,),
    )
    assert (await world.runs.run(principal, run_id)).missing_approvals() == [step_id]
    reviewer = device_principal(BEN, uuid.uuid4())
    with pytest.raises(Conflict):
        await world.runs.approve_step(
            reviewer, run_id, step_id, evidence=(), reason=None, covers_version=None, session_id=None
        )
    await world.runs.transition_step(principal, run_id, step_id, "start")
    await world.runs.transition_step(principal, run_id, step_id, "close", glyph="✓", text="12 tests pass")
    approval = await world.runs.approve_step(
        reviewer, run_id, step_id, evidence=(), reason="looks right", covers_version=None, session_id=None
    )
    assert approval["verdict"] == "approved"
    assert world.ledger.approvals == [(run_id, step_id, ())]


async def test_a_note_comes_from_the_runs_session_with_its_text_kept_apart() -> None:
    world = World()
    principal, run_id = await started_run(world)
    with pytest.raises(Forbidden):
        await world.runs.post_note(device_principal(BEN, uuid.uuid4()), run_id, "half way", None)
    await world.runs.post_note(principal, run_id, "half way", "the docs")
    (note,) = journal(world, "run.note_posted")
    assert "half way" not in str(note)
    assert note["after"] == {
        "state": "running", "owner": str(ANA), "session": str(principal.session_id), "playbook": None, "item": None,
        "version": 1,
    }  # fmt: skip


async def test_a_message_is_listed_until_its_receiver_acknowledges_it() -> None:
    world = World()
    principal, run_id = await started_run(world)
    message = await world.runs.send_message(principal, run_id, kind="question", text="which branch?", to_member_id=BEN)
    ben = device_principal(BEN, uuid.uuid4())
    unread = await world.runs.messages(
        principal, run_id, PageRequest.of(50, None), unacknowledged=True, to_lane_id=None
    )
    assert [m.id for m in unread.items] == [message.id]
    with pytest.raises(NotFound):
        await world.runs.acknowledge_message(principal, message.id)
    await world.runs.acknowledge_message(ben, message.id)
    assert (
        await world.runs.messages(principal, run_id, PageRequest.of(50, None), unacknowledged=True, to_lane_id=None)
    ).items == []


async def test_withdrawing_a_decision_needs_its_asker_and_a_reason() -> None:
    world = World()
    principal, run_id = await started_run(world, mode=RunMode.GUIDED)
    decision = await world.runs.open_decision(
        principal,
        question="Keep empty lines?",
        options=[("A", "Skip"), ("B", "Keep")],
        recommended="A",
        mode=None,
        run_id=run_id,
        project_id=None,
        addressee_member_id=BEN,
    )
    with pytest.raises(Forbidden):
        await world.runs.withdraw_decision(device_principal(BEN, uuid.uuid4()), decision.id, "not needed any more")
    with pytest.raises(Exception, match="reason"):
        await world.runs.withdraw_decision(principal, decision.id, "too short")
    withdrawn = await world.runs.withdraw_decision(principal, decision.id, "the step was dropped")
    assert withdrawn.state.value == "withdrawn"


async def test_the_ledger_reads_planned_work_finished_in_its_window() -> None:
    world = World()
    principal, run_id = await started_run(
        world, Step(uuid.uuid4(), 0, "api", estimate_minutes=30, kind_of_work="backend")
    )
    step_id = (await world.runs.run(principal, run_id)).steps[0].id
    await world.runs.transition_step(principal, run_id, step_id, "start")
    world.clock.advance(minutes=20)
    await world.runs.transition_step(principal, run_id, step_id, "close", glyph="✓", text="done")
    await world.runs.end_run(principal, run_id, reason=None, base_version=None)
    window = await world.api.planned(
        principal,
        project_ids=[PROJECT.project_id],
        run_id=None,
        kind_of_work=None,
        start=START,
        end=START + dt.timedelta(hours=1),
    )
    assert [(work.kind, work.id, work.estimate_minutes) for work in window] == [
        ("step", step_id, 30),
        ("run", run_id, 60),
    ]
    later = await world.api.planned(
        principal,
        project_ids=[PROJECT.project_id],
        run_id=None,
        kind_of_work=None,
        start=START + dt.timedelta(hours=1),
        end=START + dt.timedelta(hours=2),
    )
    assert later == []
    assert (await world.runs.run(principal, run_id)).state is RunState.DONE


async def test_the_ledger_sees_only_its_callers_own_session() -> None:
    world = World()
    session = (await world.start()).session
    own = await world.api.own_session(session_principal(session.id), session.id)
    assert own is not None
    assert (own.member_id, own.device_id, own.project_id) == (ANA, session.device_id, PROJECT.project_id)
    assert await world.api.own_session(device_principal(BEN, uuid.uuid4()), session.id) is None


async def test_presence_lists_each_devices_sessions_with_its_members_work_item_locks() -> None:
    world = World()
    session = (await world.start()).session
    lock = {"id": "clm_lock", "resource_key": "item:T-1"}
    world.coordination.locks[ANA] = [lock]
    principal = session_principal(session.id)
    found = await world.sessions.presence(principal, project_id=None, member_id=None)
    body = await world.views.presence(principal, found, world.clock.current)
    (entry,) = body["devices"]
    assert entry["member"]["id"] == encode("mbr", ANA)
    assert [s["id"] for s in entry["sessions"]] == [encode("ses", session.id)]
    assert entry["locks"] == [lock]


async def test_knowledge_reads_live_rows_with_the_running_step_and_each_projects_latest_status() -> None:
    world = World()
    principal, run_id = await started_run(world, Step(uuid.uuid4(), 0, "api"))
    step_id = (await world.runs.run(principal, run_id)).steps[0].id
    await world.runs.transition_step(principal, run_id, step_id, "start")
    assert principal.session_id is not None
    await world.sessions.post_status(principal, principal.session_id, "- **Done:** design")
    ((body, step, session_id),) = await world.api.live_session_rows(principal, [PROJECT.project_id])
    assert (step, session_id) == ("1. api", principal.session_id)
    assert body["run"]["headline"] == "0 of 1 steps · now 1. api"
    assert await world.api.live_session_rows(principal, [uuid.uuid4()]) == []
    latest = await world.api.latest_status(principal, [PROJECT.project_id])
    assert latest[PROJECT.project_id]["text"]["text"] == "- **Done:** design"
    assert await world.api.live_session_count(principal.org_id, PROJECT.project_id) == 1


async def test_knowledge_reads_session_lines_oldest_first_and_each_projects_last_one() -> None:
    world = World()
    session = (await world.start()).session
    principal = session_principal(session.id)
    for outcome in ("first", "second"):
        await world.sessions.write_log_line(
            principal, project_id=PROJECT.project_id, outcome=outcome, branch="main", commits=()
        )
        world.clock.advance(minutes=1)
    lines = await world.api.session_lines(principal, START, [PROJECT.project_id])
    assert [line["outcome"]["text"] for line in lines] == ["first", "second"]
    later = await world.api.session_lines(principal, START + dt.timedelta(seconds=30), [PROJECT.project_id])
    assert [line["outcome"]["text"] for line in later] == ["second"]
    last = await world.api.last_session_line(principal, [PROJECT.project_id])
    assert last[PROJECT.project_id]["outcome"]["text"] == "second"
