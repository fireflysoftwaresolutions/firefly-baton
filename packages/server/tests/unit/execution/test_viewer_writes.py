"""A viewer of a project only reads it (ADR 0048, D200): every execution write whose operation the contract marks
``viewer: refused`` answers 403 to a viewer of the project it writes in, and to their agents, through the central
marking (``Principal.viewer_refused``, which the REST filter sets by ``VIEWER_REFUSED_OPERATIONS`` and the ``/mcp``
dispatcher by the tool's operation). The role is read at the call, so a member lowered to viewer is refused at once,
and the same call passes once they work in the project again."""

import uuid
from typing import Any

import pytest

from baton_server.execution.application.assignments import AssigneeSpec, RoleChange
from baton_server.execution.application.runs import StepChanges
from baton_server.execution.domain.sessions import LaneOutcome
from baton_server.execution.domain.work import (
    ActivityState,
    DecisionState,
    ProgressRun,
    RunMode,
    RunState,
    Step,
    StepState,
)
from baton_server.shared.kernel.assignment import Holder
from baton_server.shared.kernel.errors import Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.web.security import marked
from packages.server.tests.unit.execution.world import (
    ANA,
    BEN,
    ORG,
    PROJECT,
    World,
    console_principal,
    device_principal,
    session_principal,
)
from packages.server.tests.unit.shared.clock import START

VIEWED = "You view this project, so you cannot change it."


def writing(principal: Principal, method: str, path: str) -> Principal:
    """The caller as the REST filter marks the operation it calls."""
    return marked(principal, method, path)


async def session_of(world: World) -> uuid.UUID:
    return (await world.start()).session.id


def refused_as_viewer(refused: pytest.ExceptionInfo[Forbidden]) -> None:
    assert (refused.value.detail, refused.value.extensions) == (VIEWED, {"role": "viewer"})


async def test_a_viewer_starts_no_activity_in_the_project_their_session_works_in() -> None:
    world = World()
    session = await session_of(world)
    world.items.add("T-ihu5cyodam75", PROJECT.project_id)
    world.projects.viewers.add(ANA)
    caller = writing(session_principal(session), "POST", "/v1/activities")

    with pytest.raises(Forbidden) as refused:
        await world.runs.start_activity(caller, item="T-ihu5cyodam75", title="read the survey")

    refused_as_viewer(refused)
    assert world.state.activities == {}
    world.projects.viewers.discard(ANA)
    assert (await world.runs.start_activity(caller, item="T-ihu5cyodam75", title="read the survey")).id


async def test_a_viewer_starts_no_activity_on_work_of_a_project_they_only_view() -> None:
    world = World()
    session = await session_of(world)
    viewed = uuid.uuid4()
    world.projects.also_visible.add(viewed)
    world.projects.viewers_in[viewed] = {ANA}
    world.items.add("T-ihu5cyodam76", viewed)
    caller = writing(session_principal(session), "POST", "/v1/activities")

    with pytest.raises(Forbidden) as refused:
        await world.runs.start_activity(caller, item="T-ihu5cyodam76", title="read the survey")

    refused_as_viewer(refused)
    assert world.state.activities == {}


async def test_an_activity_on_work_of_a_project_the_caller_cannot_see_is_unknown() -> None:
    world = World()
    session = await session_of(world)
    world.items.add("T-ihu5cyodam77", uuid.uuid4())  # a project Ana does not see
    caller = writing(session_principal(session), "POST", "/v1/activities")

    with pytest.raises(NotFound):
        await world.runs.start_activity(caller, item="T-ihu5cyodam77", title="read the survey")

    assert world.state.activities == {}


async def test_a_viewer_moves_no_activity() -> None:
    world = World()
    session = await session_of(world)
    world.items.add("T-ihu5cyodam75", PROJECT.project_id)
    activity = await world.runs.start_activity(session_principal(session), item="T-ihu5cyodam75", title="survey")
    world.projects.viewers.add(ANA)
    caller = writing(session_principal(session), "POST", f"/v1/activities/{activity.id}/transitions")

    with pytest.raises(Forbidden) as refused:
        await world.runs.transition_activity(caller, activity.id, "succeed")

    refused_as_viewer(refused)
    assert world.state.activities[activity.id].state is ActivityState.RUNNING


async def test_a_viewer_records_no_checkpoint_of_an_activity() -> None:
    world = World()
    session = await session_of(world)
    world.items.add("T-ihu5cyodam75", PROJECT.project_id)
    activity = await world.runs.start_activity(session_principal(session), item="T-ihu5cyodam75", title="survey")
    world.projects.viewers.add(ANA)
    caller = writing(session_principal(session), "POST", f"/v1/activities/{activity.id}/checkpoints")

    with pytest.raises(Forbidden) as refused:
        await world.playbooks.post_activity_checkpoint(caller, activity.id, note="halfway through the survey")

    refused_as_viewer(refused)
    assert "step.checkpointed" not in world.types()


async def test_a_viewer_posts_no_status_block() -> None:
    world = World()
    session = await session_of(world)
    world.projects.viewers.add(ANA)
    caller = writing(session_principal(session), "POST", f"/v1/sessions/{session}/status")

    with pytest.raises(Forbidden) as refused:
        await world.sessions.post_status(caller, session, "- **Done:** viewer text")

    refused_as_viewer(refused)
    assert world.state.statuses == []


async def test_a_viewer_asks_no_decision() -> None:
    world = World()
    session = await session_of(world)
    world.projects.viewers.add(ANA)
    caller = writing(session_principal(session), "POST", "/v1/decisions")

    with pytest.raises(Forbidden) as refused:
        await world.runs.open_decision(
            caller,
            question="Stop the survey?",
            options=[("A", "Stop"), ("B", "Go on")],
            recommended="A",
            mode=RunMode.GUIDED,
            run_id=None,
            project_id=PROJECT.project_id,
            addressee_member_id=BEN,
        )

    refused_as_viewer(refused)
    assert world.state.decisions == {}


async def guided_for_ana(world: World, session: uuid.UUID) -> uuid.UUID:
    decision = await world.runs.open_decision(
        session_principal(session),
        question="Stop the survey?",
        options=[("A", "Stop"), ("B", "Go on")],
        recommended="A",
        mode=RunMode.GUIDED,
        run_id=None,
        project_id=PROJECT.project_id,
        addressee_member_id=ANA,
    )
    return decision.id


async def test_a_viewer_takes_no_decision_even_in_their_own_console() -> None:
    world = World()
    decision = await guided_for_ana(world, await session_of(world))
    world.projects.viewers.add(ANA)
    caller = writing(console_principal(), "POST", f"/v1/decisions/{decision}:decide")

    with pytest.raises(Forbidden) as refused:
        await world.runs.decide(caller, decision, "A", base_version=1)

    refused_as_viewer(refused)
    assert world.state.decisions[decision].state is DecisionState.OPEN


async def test_a_viewer_withdraws_no_decision() -> None:
    world = World()
    session = await session_of(world)
    decision = await guided_for_ana(world, session)
    world.projects.viewers.add(ANA)
    caller = writing(session_principal(session), "POST", f"/v1/decisions/{decision}:withdraw")

    with pytest.raises(Forbidden) as refused:
        await world.runs.withdraw_decision(caller, decision, "the survey moved to another team")

    refused_as_viewer(refused)
    assert world.state.decisions[decision].state is DecisionState.OPEN


async def test_runs_built_without_the_initiatives_readers_change_no_decision_asked_in_an_initiative() -> None:
    """Whether the caller only views an initiative's projects is the initiatives' readers' to say: without them the
    runs fail closed, as asking in an initiative does, and never let a viewer through."""
    world = World()
    session = await session_of(world)
    decision = await guided_for_ana(world, session)
    asked = world.state.decisions[decision]
    asked.project_id, asked.initiative_id = None, uuid.uuid4()
    caller = writing(session_principal(session), "POST", f"/v1/decisions/{decision}:withdraw")

    with pytest.raises(RuntimeError, match="built without the initiatives' readers"):
        await world.runs.withdraw_decision(caller, decision, "the survey moved to another team")

    assert world.state.decisions[decision].state is DecisionState.OPEN


async def test_a_viewer_ends_no_lane() -> None:
    world = World()
    session = await session_of(world)
    lane = await world.sessions.start_lane(session_principal(session), session, label="reviewer")
    world.projects.viewers.add(ANA)
    caller = writing(session_principal(session), "POST", f"/v1/sessions/{session}/lanes/{lane.id}:end")

    with pytest.raises(Forbidden) as refused:
        await world.sessions.end_lane(caller, session, lane.id, LaneOutcome.DONE)

    refused_as_viewer(refused)
    assert world.state.lanes[lane.id].outcome is None


# -- runs, steps and messages (D425): every write of a run refuses a viewer of the run's project, the same way ---------


async def run_of_ana(world: World, *names: str) -> tuple[Principal, ProgressRun]:
    """A run of Ana's session in the project, with a step per name; Ana works in the project until a test lowers
    her to viewer."""
    world.identity.names.update({ANA: "Ana", BEN: "Ben"})
    session = await session_of(world)
    principal = session_principal(session)
    run = await world.runs.start_run(
        principal,
        goal="size the Nordic market",
        mode=RunMode.AUTO,
        kind_of_work="research",
        estimate_minutes=60,
        project_id=None,
        session_id=None,
        steps=[Step(uuid.uuid4(), 0, name) for name in names or ("sources",)],
    )
    return principal, run


def entries(world: World) -> int:
    return len(world.types())


async def refused_to(world: World, caller: Principal, write: Any) -> None:
    """``write`` answers 403 to the viewer and journals nothing."""
    before = entries(world)
    with pytest.raises(Forbidden) as refused:
        await write
    refused_as_viewer(refused)
    assert entries(world) == before


async def test_a_viewer_adds_no_step_to_their_own_run() -> None:
    world = World()
    principal, run = await run_of_ana(world)
    world.projects.viewers.add(ANA)
    caller = writing(principal, "POST", f"/v1/runs/{run.id}/steps")
    await refused_to(world, caller, world.runs.add_steps(caller, run.id, [Step(uuid.uuid4(), 0, "draft")]))
    assert len(world.state.runs[run.id].steps) == 1


async def test_a_viewer_changes_no_step_of_their_own_run() -> None:
    world = World()
    principal, run = await run_of_ana(world)
    step = run.steps[0]
    world.projects.viewers.add(ANA)
    caller = writing(principal, "PATCH", f"/v1/runs/{run.id}/steps/{step.id}")
    changes = StepChanges(estimate_minutes=20)
    await refused_to(world, caller, world.runs.update_step(caller, run.id, step.id, changes, base_version=1, why=None))
    assert world.state.runs[run.id].step(step.id).estimate_minutes is None


async def test_a_viewer_assigns_no_step() -> None:
    world = World()
    principal, run = await run_of_ana(world)
    step = run.steps[0]
    world.projects.viewers.add(ANA)
    caller = writing(principal, "POST", f"/v1/runs/{run.id}/steps/{step.id}:assign")
    change = RoleChange(responsible=AssigneeSpec(member_id=BEN), reason="Ben knows the Nordic sources")
    await refused_to(world, caller, world.runs.assign_step(caller, run.id, step.id, change, base_version=None))


async def test_a_viewer_reassigns_no_step() -> None:
    world = World()
    principal, run = await run_of_ana(world)
    step = run.steps[0]
    world.projects.viewers.add(ANA)
    caller = writing(principal, "POST", f"/v1/runs/{run.id}/steps/{step.id}:reassign")
    to = AssigneeSpec(member_id=BEN)
    reason = "Ben knows the Nordic sources"
    await refused_to(world, caller, world.playbooks.reassign(caller, run.id, step.id, to=to, reason=reason))
    kept = world.state.runs[run.id].step(step.id)
    assert (kept.assignee_member_id, kept.version) == (step.assignee_member_id, step.version)


async def test_a_viewer_takes_no_step() -> None:
    world = World()
    _, run = await run_of_ana(world)
    step = run.steps[0]
    world.projects.viewers.add(BEN)
    caller = writing(
        session_principal((await world.start("host-2")).session.id, BEN),
        "POST",
        f"/v1/runs/{run.id}/steps/{step.id}:take",
    )
    await refused_to(
        world, caller, world.step_takes.take(caller, run.id, step.id, for_person=True, note=None, based_on=None)
    )


async def test_a_viewer_moves_no_step_of_their_own_run() -> None:
    world = World()
    principal, run = await run_of_ana(world)
    step = run.steps[0]
    world.projects.viewers.add(ANA)
    caller = writing(principal, "POST", f"/v1/runs/{run.id}/steps/{step.id}/transitions")
    await refused_to(world, caller, world.runs.transition_step(caller, run.id, step.id, "start"))
    assert world.state.runs[run.id].step(step.id).state is StepState.PENDING


async def test_a_viewer_approves_no_step() -> None:
    world = World()
    principal, run = await run_of_ana(world)
    step = run.steps[0]
    await world.runs.transition_step(principal, run.id, step.id, "start")
    await world.runs.transition_step(principal, run.id, step.id, "close", glyph="✓", text="nine sources read")
    world.projects.viewers.add(BEN)
    caller = writing(device_principal(BEN, uuid.uuid4()), "POST", f"/v1/runs/{run.id}/steps/{step.id}:approve")
    approve = world.runs.approve_step(
        caller, run.id, step.id, evidence=(), reason="looks right", covers_version=None, session_id=None
    )
    await refused_to(world, caller, approve)
    assert world.ledger.approvals == []


async def test_a_viewer_ends_no_run_of_their_own() -> None:
    world = World()
    principal, run = await run_of_ana(world)
    world.projects.viewers.add(ANA)
    caller = writing(principal, "POST", f"/v1/runs/{run.id}:end")
    await refused_to(world, caller, world.runs.end_run(caller, run.id, reason="stopped", base_version=None))
    assert world.state.runs[run.id].state is RunState.RUNNING


async def test_a_viewer_carries_no_run_of_their_own() -> None:
    world = World()
    principal, run = await run_of_ana(world)
    other = (await world.start("host-2")).session.id
    world.projects.viewers.add(ANA)
    caller = writing(device_principal(), "POST", f"/v1/runs/{run.id}:carry")  # her CLI, which holds both sessions
    await refused_to(world, caller, world.runs.carry_run(caller, run.id, other))
    assert world.state.runs[run.id].session_id == principal.session_id


async def test_a_viewer_posts_no_note_on_their_own_run() -> None:
    world = World()
    principal, run = await run_of_ana(world)
    world.projects.viewers.add(ANA)
    caller = writing(principal, "POST", f"/v1/runs/{run.id}/notes")
    await refused_to(world, caller, world.runs.post_note(caller, run.id, "four of nine reports read", None))


async def test_a_viewer_sends_no_run_message() -> None:
    world = World()
    principal, run = await run_of_ana(world)
    world.projects.viewers.add(ANA)
    caller = writing(principal, "POST", f"/v1/runs/{run.id}/messages")
    send = world.runs.send_message(caller, run.id, kind="question", text="which sources?", to_member_id=BEN)
    await refused_to(world, caller, send)
    assert world.state.messages == {}


async def test_a_viewer_acknowledges_no_run_message() -> None:
    world = World()
    principal, run = await run_of_ana(world)
    message = await world.runs.send_message(principal, run.id, kind="question", text="which sources?", to_member_id=BEN)
    world.projects.viewers.add(BEN)
    caller = writing(device_principal(BEN, uuid.uuid4()), "POST", f"/v1/messages/{message.id}:ack")
    await refused_to(world, caller, world.runs.acknowledge_message(caller, message.id))
    assert world.state.messages[message.id].acknowledged_at is None


async def test_a_viewer_records_no_checkpoint_of_a_step() -> None:
    world = World()
    principal, run = await run_of_ana(world)
    step = run.steps[0]
    await world.runs.transition_step(principal, run.id, step.id, "start")
    world.projects.viewers.add(ANA)
    caller = writing(principal, "POST", f"/v1/runs/{run.id}/steps/{step.id}/checkpoints")
    await refused_to(world, caller, world.playbooks.post_checkpoint(caller, run.id, step.id, note="halfway"))
    assert world.state.checkpoints == []


async def test_a_viewer_resumes_no_step() -> None:
    world = World()
    principal, run = await run_of_ana(world)
    step = run.steps[0]
    await world.runs.assign_step(
        principal, run.id, step.id, RoleChange(responsible=AssigneeSpec(member_id=ANA)), base_version=None
    )
    await world.runs.transition_step(principal, run.id, step.id, "start")
    await world.playbooks.post_checkpoint(principal, run.id, step.id, note="halfway")
    await world.runs.transition_step(principal, run.id, step.id, "unverify", glyph="⚠", text="the session stopped")
    world.projects.viewers.add(ANA)
    assert principal.session_id is not None
    caller = writing(principal, "POST", f"/v1/runs/{run.id}/steps/{step.id}:resume")
    resume = world.playbooks.resume(caller, run.id, step.id, session_id=principal.session_id)
    await refused_to(world, caller, resume)
    assert world.state.runs[run.id].step(step.id).state is StepState.UNVERIFIED


async def test_a_run_write_passes_again_once_the_member_works_in_the_project() -> None:
    world = World()
    principal, run = await run_of_ana(world)
    world.projects.viewers.add(ANA)
    caller = writing(principal, "POST", f"/v1/runs/{run.id}/notes")
    with pytest.raises(Forbidden):
        await world.runs.post_note(caller, run.id, "four of nine reports read", None)
    world.projects.viewers.discard(ANA)
    await world.runs.post_note(caller, run.id, "four of nine reports read", None)
    assert "run.note_posted" in world.types()


# -- an activity's item, a decision's project -------------------------------------------------------------------------


async def activity_on_work_of(world: World, project: uuid.UUID) -> tuple[Principal, uuid.UUID]:
    """Ana's activity in her session of the project, on an item of ``project``, which she works in for now."""
    session = await session_of(world)
    world.projects.also_visible.add(project)
    world.items.add("T-ihu5cyodam78", project)
    activity = await world.runs.start_activity(session_principal(session), item="T-ihu5cyodam78", title="survey")
    return session_principal(session), activity.id


async def test_a_viewer_moves_no_activity_on_work_of_a_project_they_only_view() -> None:
    world = World()
    viewed = uuid.uuid4()
    principal, activity = await activity_on_work_of(world, viewed)
    world.projects.viewers_in[viewed] = {ANA}  # lowered to viewer in the item's project only
    caller = writing(principal, "POST", f"/v1/activities/{activity}/transitions")

    await refused_to(world, caller, world.runs.transition_activity(caller, activity, "succeed"))
    assert world.state.activities[activity].state is ActivityState.RUNNING


async def test_a_viewer_records_no_checkpoint_of_an_activity_on_work_of_a_project_they_only_view() -> None:
    world = World()
    viewed = uuid.uuid4()
    principal, activity = await activity_on_work_of(world, viewed)
    world.projects.viewers_in[viewed] = {ANA}
    caller = writing(principal, "POST", f"/v1/activities/{activity}/checkpoints")

    await refused_to(world, caller, world.playbooks.post_activity_checkpoint(caller, activity, note="halfway"))
    assert world.state.checkpoints == []


async def test_a_decision_of_a_run_is_asked_in_the_runs_project_only() -> None:
    world = World()
    principal, run = await run_of_ana(world)
    elsewhere = uuid.uuid4()
    world.projects.also_visible.add(elsewhere)  # Ana works there: a project of her own to name
    world.projects.viewers_in[PROJECT.project_id] = {ANA}  # and only views the run's project
    caller = writing(principal, "POST", "/v1/decisions")

    with pytest.raises(ValidationFailed) as other:
        await world.runs.open_decision(
            caller,
            question="Stop the survey?",
            options=[("A", "Stop"), ("B", "Go on")],
            recommended="A",
            mode=RunMode.GUIDED,
            run_id=run.id,
            project_id=elsewhere,
            addressee_member_id=BEN,
        )
    assert other.value.extensions["errors"] == [{"pointer": "/project", "message": "another project"}]
    with pytest.raises(Forbidden) as refused:
        await world.runs.open_decision(
            caller,
            question="Stop the survey?",
            options=[("A", "Stop"), ("B", "Go on")],
            recommended="A",
            mode=RunMode.GUIDED,
            run_id=run.id,
            project_id=PROJECT.project_id,
            addressee_member_id=BEN,
        )
    refused_as_viewer(refused)
    assert world.state.decisions == {}


# -- a plan's runs and a distribution's steps (D425): work's plans change no run of a project the caller views -------

PLAN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000091a0")
WHY = TextField("reason", "Part of the EU fee launch plan")


def run_of_ben_in_a_project_ana_views(world: World, plan: uuid.UUID | None = None) -> ProgressRun:
    """Ben's run, in ``plan``, of a project Ana sees and only views."""
    viewed = uuid.uuid4()
    world.projects.also_visible.add(viewed)
    world.projects.viewers_in[viewed] = {ANA}
    run, _ = ProgressRun.start(
        org_id=ORG,
        run_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        owner_member_id=BEN,
        goal=TextField("goal", "EU fee benchmarks"),
        now=START,
        steps=(Step(uuid.uuid4(), 1, "survey"),),
        project_id=viewed,
    )
    run.plan_id = plan
    world.state.runs[run.id] = run
    return run


async def test_a_viewer_moves_no_run_of_a_project_they_view_into_a_plan_or_out_of_one() -> None:
    world = World()
    loose = run_of_ben_in_a_project_ana_views(world)
    planned = run_of_ben_in_a_project_ana_views(world, PLAN)
    viewed = loose.project_id
    assert viewed is not None
    adding = writing(device_principal(), "POST", "/v1/plans/pln_x/work")
    removing = writing(device_principal(), "POST", "/v1/plans/pln_x/work:remove")
    superseding = writing(device_principal(), "POST", "/v1/plans/pln_x:supersede")

    await refused_to(
        world,
        adding,
        world.api.move_runs_to_plan(adding, [loose.id], PLAN, reason=WHY, within={viewed}, leaving=None),
    )
    await refused_to(
        world,
        removing,
        world.api.move_runs_to_plan(removing, [planned.id], None, reason=WHY, within=None, leaving=PLAN),
    )
    successor = uuid.uuid4()
    await refused_to(
        world,
        superseding,
        world.api.move_runs_to_plan(superseding, [planned.id], successor, reason=WHY, within=None, leaving=PLAN),
    )
    assert (loose.plan_id, planned.plan_id) == (None, PLAN)
    world.projects.viewers_in[viewed] = set()  # Ana works in the project again
    assert await world.api.move_runs_to_plan(adding, [loose.id], PLAN, reason=WHY, within={viewed}, leaving=None) == [
        loose.id
    ]


async def test_a_viewer_assigns_no_step_of_the_project_they_view_through_a_distribution() -> None:
    world = World()
    _, run = await run_of_ana(world)
    step = run.steps[0]
    world.projects.viewers.add(ANA)
    caller = writing(console_principal(), "POST", "/v1/plans/pln_x/distribution")

    await refused_to(
        world,
        caller,
        world.runs.assign_for_distribution(
            caller, run.id, step.id, Holder.person(BEN), reason=WHY, distribution_id=uuid.uuid4()
        ),
    )
    assert world.state.runs[run.id].step(step.id).responsible is None
