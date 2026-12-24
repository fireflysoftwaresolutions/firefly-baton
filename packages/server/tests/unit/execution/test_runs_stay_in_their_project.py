"""A session runs only its own project's runs (R54.12, D537, D542, D543): a lane that takes a step, a start or a close
with evidence, a resume and a carry from a session of another project answer 409 ``run-in-another-project`` naming
the run's project by name and key, and change nothing; a caller who may not see the run gets 404 first (M3228); an
approval from a session of any project is still recorded. The console's sign-in session works in no project, so the
person in the console runs, resumes and carries the runs of any project she may see from it (D654); a session of hers
in another project still answers 409."""

import uuid
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.execution.application.assignments import AssigneeSpec
from baton_server.execution.application.playbooks import PlaybookStart
from baton_server.execution.application.ports import ProjectName
from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.execution.domain.sessions import EndReason, Session
from baton_server.execution.domain.work import ProgressRun, RunMode, RunState, Step, StepState
from baton_server.shared.kernel.errors import Conflict, NotFound
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.execution.world import (
    ANA,
    BEN,
    PROJECT,
    World,
    device_principal,
    session_principal,
)

FEE_PRICING = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000fee01")
BEN_DEVICE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000bed01")
ANA_STUDIO = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000a5701")
RUN_PROJECT = {"id": encode("prj", PROJECT.project_id), "key": "acme/payments", "name": "Payments"}


def two_projects() -> World:
    """Payments, the run's project, and Fee pricing study (``acme/fee-pricing``), which every member also works in."""
    world = World()
    world.identity.names.update({ANA: "Ana", BEN: "Ben"})
    world.projects.named[FEE_PRICING] = ProjectName("acme/fee-pricing", "Fee pricing study")
    world.projects.also_visible.add(FEE_PRICING)
    return world


async def session_in(
    world: World, member: uuid.UUID, device: uuid.UUID, project: uuid.UUID, host: str
) -> tuple[Principal, Session]:
    request = SessionStartRequest(host_kind="claude-code", host_session_id=host, project_id=project)
    started = await world.sessions.start(device_principal(member, device), request)
    return session_principal(started.session.id, member), started.session


async def run_with_a_step_for_ben(world: World) -> tuple[Principal, ProgressRun, Step]:
    """Ana's run in Payments, whose step "Fact check" is given to Ben."""
    owner = session_principal((await world.start()).session.id)
    run = await world.runs.start_run(
        owner,
        goal="EU fee benchmarks",
        mode=RunMode.AUTO,
        kind_of_work="research",
        estimate_minutes=60,
        project_id=None,
        session_id=None,
        steps=(Step(uuid.uuid4(), 0, "Fact check", assignee_member_id=BEN),),
    )
    return owner, run, run.steps[0]


def refused_as_elsewhere(refused: pytest.ExceptionInfo[Conflict]) -> None:
    assert refused.value.slug is ProblemType.RUN_IN_ANOTHER_PROJECT
    assert dict(refused.value.extensions) == {"run_project": RUN_PROJECT}
    assert "Payments (acme/payments)" in refused.value.detail


def types(world: World) -> list[str]:
    return world.types()


async def test_a_lane_of_a_session_in_another_project_takes_no_step_of_the_run() -> None:
    world = two_projects()
    _, run, step = await run_with_a_step_for_ben(world)
    caller, elsewhere = await session_in(world, BEN, BEN_DEVICE, FEE_PRICING, "ben-cowork")
    revision = world.state.runs[run.id].revision

    with pytest.raises(Conflict) as refused:
        await world.sessions.start_lane(caller, elsewhere.id, label="fact check", step_id=step.id)

    refused_as_elsewhere(refused)
    assert [lane for lane in world.state.lanes.values() if lane.session_id == elsewhere.id] == []
    kept = world.state.runs[run.id]
    assert (kept.revision, kept.step(step.id).state, kept.step(step.id).assignee_member_id) == (
        revision,
        StepState.PENDING,
        BEN,
    )
    assert "lane.started" not in types(world)


async def test_a_lane_on_a_step_of_a_run_the_caller_may_not_see_answers_404_not_409() -> None:
    world = two_projects()
    _, _, step = await run_with_a_step_for_ben(world)
    caller, elsewhere = await session_in(world, BEN, BEN_DEVICE, FEE_PRICING, "ben-cowork")
    world.projects.hidden[BEN] = {PROJECT.project_id}

    with pytest.raises(NotFound):
        await world.sessions.start_lane(caller, elsewhere.id, label="fact check", step_id=step.id)
    with pytest.raises(NotFound):
        await world.sessions.start_lane(caller, elsewhere.id, label="fact check", step_id=uuid.uuid4())

    assert [lane for lane in world.state.lanes.values() if lane.session_id == elsewhere.id] == []


async def test_a_lane_of_a_session_in_the_runs_project_takes_its_step() -> None:
    world = two_projects()
    _, _, step = await run_with_a_step_for_ben(world)
    caller, here = await session_in(world, BEN, BEN_DEVICE, PROJECT.project_id, "ben-cowork")

    lane = await world.sessions.start_lane(caller, here.id, label="fact check", step_id=step.id)

    assert (lane.session_id, lane.step_id) == (here.id, step.id)


async def test_a_session_of_another_project_cannot_start_the_step_even_as_its_responsible() -> None:
    """AC-437: A session of another project cannot start the step."""
    world = two_projects()
    _, run, step = await run_with_a_step_for_ben(world)
    caller, _ = await session_in(world, BEN, BEN_DEVICE, FEE_PRICING, "ben-cowork")
    revision = world.state.runs[run.id].revision

    with pytest.raises(Conflict) as refused:
        await world.runs.transition_step(caller, run.id, step.id, "start")

    refused_as_elsewhere(refused)
    kept = world.state.runs[run.id]
    assert (kept.revision, kept.step(step.id).state, kept.step(step.id).session_id) == (
        revision,
        StepState.PENDING,
        None,
    )
    assert "step.transitioned" not in types(world)


async def test_a_session_of_another_project_cannot_close_the_step_and_its_evidence_is_not_stored() -> None:
    """AC-438: A session of another project cannot close the step."""
    world = two_projects()
    _, run, step = await run_with_a_step_for_ben(world)
    runner, here = await session_in(world, BEN, BEN_DEVICE, PROJECT.project_id, "ben-cowork-eu")
    await world.runs.transition_step(runner, run.id, step.id, "start")
    other, _ = await session_in(world, BEN, BEN_DEVICE, FEE_PRICING, "ben-cowork-fees")
    revision = world.state.runs[run.id].revision
    texts = len(world.journal_store.texts)

    with pytest.raises(Conflict) as refused:
        await world.runs.transition_step(other, run.id, step.id, "close", glyph="✓", text="The fact check passed")

    refused_as_elsewhere(refused)
    kept = world.state.runs[run.id].step(step.id)
    assert (kept.state, kept.session_id, kept.evidence) == (StepState.RUNNING, here.id, None)
    assert world.state.runs[run.id].revision == revision
    assert len(world.journal_store.texts) == texts, "no evidence text is stored"


@pytest.mark.parametrize("event", ["unblock", "reopen", "unverify"])
async def test_a_session_of_another_project_cannot_run_the_step_again_or_close_it_unverified(event: str) -> None:
    world = two_projects()
    _, run, step = await run_with_a_step_for_ben(world)
    runner, _ = await session_in(world, BEN, BEN_DEVICE, PROJECT.project_id, "ben-cowork-eu")
    await world.runs.transition_step(runner, run.id, step.id, "start")
    if event == "unblock":
        await world.runs.transition_step(runner, run.id, step.id, "block")
    if event == "reopen":
        await world.runs.transition_step(runner, run.id, step.id, "close", glyph="✓", text="Checked")
    other, _ = await session_in(world, BEN, BEN_DEVICE, FEE_PRICING, "ben-cowork-fees")
    before = world.state.runs[run.id].step(step.id).state
    changes: dict[str, Any] = {"reason": "The figures changed"} if event == "reopen" else {}
    if event == "unverify":
        changes = {"glyph": "⚠", "text": "Not checked yet"}

    with pytest.raises(Conflict) as refused:
        await world.runs.transition_step(other, run.id, step.id, event, **changes)

    refused_as_elsewhere(refused)
    assert world.state.runs[run.id].step(step.id).state is before


async def test_a_session_starts_no_run_of_another_project_and_stores_nothing() -> None:
    """AC-452: D646: the fee pricing study's session asks for a run in Payments, which no step of could ever start
    from it."""
    world = two_projects()
    caller, elsewhere = await session_in(world, ANA, ANA_STUDIO, FEE_PRICING, "ana-fees")
    journaled, texts = types(world), dict(world.journal_store.texts)

    with pytest.raises(Conflict) as refused:
        await world.runs.start_run(
            caller,
            goal="EU fee benchmarks",
            mode=RunMode.AUTO,
            kind_of_work="research",
            estimate_minutes=60,
            project_id=PROJECT.project_id,
            session_id=None,
        )

    refused_as_elsewhere(refused)
    assert [run for run in world.state.runs.values() if run.session_id == elsewhere.id] == []
    assert (types(world), world.journal_store.texts) == (journaled, texts)


async def test_the_console_starts_a_run_in_a_project_its_sign_in_is_not_in() -> None:
    """D646: a call in no working session (the console) starts a run in any project it may see."""
    world = two_projects()
    console = await world.console()

    run = await world.runs.start_run(
        console,
        goal="EU fee benchmarks",
        mode=RunMode.AUTO,
        kind_of_work="research",
        estimate_minutes=60,
        project_id=FEE_PRICING,
        session_id=None,
    )

    assert (run.project_id, run.session_id) == (FEE_PRICING, console.session_id)
    assert "run.started" in types(world)


async def test_a_run_is_carried_only_into_a_session_of_its_own_project() -> None:
    """AC-439: A run is carried only into its own project's session."""
    world = two_projects()
    owner, run, _ = await run_with_a_step_for_ben(world)
    assert owner.session_id is not None
    ended = world.state.sessions[owner.session_id]
    await world.sessions.end_session(ended, reason=EndReason.HOST_END, attribution=owner.attribution())
    assert world.state.runs[run.id].state is RunState.ORPHANED
    elsewhere, other = await session_in(world, ANA, ANA_STUDIO, FEE_PRICING, "ana-fees")
    revision = world.state.runs[run.id].revision

    with pytest.raises(Conflict) as refused:
        await world.runs.carry_run(elsewhere, run.id, other.id)

    refused_as_elsewhere(refused)
    kept = world.state.runs[run.id]
    assert (kept.state, kept.session_id, kept.revision) == (RunState.ORPHANED, owner.session_id, revision)
    here, mine = await session_in(world, ANA, ANA_STUDIO, PROJECT.project_id, "ana-eu")
    carried = await world.runs.carry_run(here, run.id, mine.id)
    assert (carried.state, carried.session_id) == (RunState.RUNNING, mine.id)


async def test_a_step_is_resumed_only_in_a_session_of_its_runs_project() -> None:
    world = two_projects()
    principal = session_principal((await world.start()).session.id)
    start = PlaybookStart(
        namespace="baton",
        name="code-change",
        project_id=PROJECT.project_id,
        inputs={},
        assignments={"plan": AssigneeSpec(member_id=ANA)},
    )
    run = await world.playbooks.start(principal, start)
    plan = next(step for step in run.steps if step.definition_key == "plan")
    await world.runs.transition_step(principal, run.id, plan.id, "start")
    assert principal.session_id is not None
    ended = world.state.sessions[principal.session_id]
    await world.sessions.end_session(ended, reason=EndReason.HOST_END, attribution=principal.attribution())
    here, mine = await session_in(world, ANA, ANA_STUDIO, PROJECT.project_id, "ana-eu")
    await world.runs.carry_run(here, run.id, mine.id)  # the run runs again, owned by her session in its project
    elsewhere, other = await session_in(world, ANA, ANA_STUDIO, FEE_PRICING, "ana-fees")

    with pytest.raises(Conflict) as refused:
        await world.playbooks.resume(elsewhere, run.id, plan.id, session_id=other.id)

    refused_as_elsewhere(refused)
    assert world.state.runs[run.id].step(plan.id).state is StepState.UNVERIFIED
    assert "step.resumed" not in types(world)


async def test_an_approver_answers_a_step_approval_from_a_session_of_another_project() -> None:
    """AC-440 (in part: Lea recorded as approver): An approver answers from any project."""
    world = two_projects()
    world.projects.maintainers.add(BEN)
    principal = session_principal((await world.start()).session.id)
    start = PlaybookStart(
        namespace="baton", name="market-research", project_id=PROJECT.project_id, inputs={"question": "Fees?"}
    )
    run = await world.playbooks.start(principal, start)
    frame = next(step for step in run.steps if step.definition_key == "frame")
    await world.runs.transition_step(principal, run.id, frame.id, "start")
    await world.runs.transition_step(principal, run.id, frame.id, "close", glyph="✓", text="The scope is written")
    approver, _ = await session_in(world, BEN, BEN_DEVICE, FEE_PRICING, "ben-fees")

    await world.runs.approve_step(
        approver, run.id, frame.id, evidence=(), reason=None, covers_version=None, session_id=None
    )

    approved = world.state.runs[run.id].step(frame.id)
    assert (approved.state, approved.outcome) == (StepState.DONE, "done")


async def _orphaned_run(world: World) -> tuple[ProgressRun, uuid.UUID]:
    """Ana's run in Payments whose session ended: the run is orphaned, waiting for a session to carry it."""
    owner, run, _ = await run_with_a_step_for_ben(world)
    assert owner.session_id is not None
    ended = world.state.sessions[owner.session_id]
    await world.sessions.end_session(ended, reason=EndReason.HOST_END, attribution=owner.attribution())
    assert world.state.runs[run.id].state is RunState.ORPHANED
    return run, owner.session_id


async def test_the_console_starts_and_closes_its_persons_step_of_a_run_in_a_project() -> None:
    """D654: Ben in the console moves his own step of Ana's run in Payments; his sign-in's session is in no project,
    so the step runs and closes with its evidence."""
    world = two_projects()
    _, run, step = await run_with_a_step_for_ben(world)
    console = await world.console(BEN)

    await world.runs.transition_step(console, run.id, step.id, "start")
    assert world.state.runs[run.id].step(step.id).state is StepState.RUNNING
    await world.runs.transition_step(console, run.id, step.id, "close", glyph="✓", text="The fact check passed")

    closed = world.state.runs[run.id].step(step.id)
    assert (closed.state, closed.evidence is not None) == (StepState.DONE, True)
    assert types(world).count("step.transitioned") == 2


async def test_the_console_resumes_its_persons_step_in_its_own_sign_in_session() -> None:
    """D654: Ana's laptop session ended while her plan step ran; from the console she resumes it from its checkpoint."""
    world = two_projects()
    principal = session_principal((await world.start()).session.id)
    start = PlaybookStart(
        namespace="baton",
        name="code-change",
        project_id=PROJECT.project_id,
        inputs={},
        assignments={"plan": AssigneeSpec(member_id=ANA)},
    )
    run = await world.playbooks.start(principal, start)
    plan = next(step for step in run.steps if step.definition_key == "plan")
    await world.runs.transition_step(principal, run.id, plan.id, "start")
    assert principal.session_id is not None
    ended = world.state.sessions[principal.session_id]
    await world.sessions.end_session(ended, reason=EndReason.HOST_END, attribution=principal.attribution())
    here, mine = await session_in(world, ANA, ANA_STUDIO, PROJECT.project_id, "ana-eu")
    await world.runs.carry_run(here, run.id, mine.id)
    console = await world.console()
    assert console.session_id is not None

    await world.playbooks.resume(console, run.id, plan.id, session_id=console.session_id)

    resumed = world.state.runs[run.id].step(plan.id)
    assert (resumed.state, resumed.session_id) == (StepState.RUNNING, console.session_id)
    assert "step.resumed" in types(world)


async def test_the_console_carries_its_persons_orphaned_run_into_its_own_sign_in_session() -> None:
    """D654: the person carries her orphaned Payments run into the console, which works in no project."""
    world = two_projects()
    run, _ = await _orphaned_run(world)
    console = await world.console()

    carried = await world.runs.carry_run(console, run.id, console.session_id or uuid.uuid4())

    assert (carried.state, carried.session_id) == (RunState.RUNNING, console.session_id)
    assert "run.carried" in types(world)


async def test_the_console_carries_no_run_into_a_session_of_hers_in_another_project() -> None:
    """D654 exempts the console's own sign-in session only: a carry from the console into Ana's fee pricing session
    still answers 409, since no step of the run could start from that session."""
    world = two_projects()
    run, ended = await _orphaned_run(world)
    _, elsewhere = await session_in(world, ANA, ANA_STUDIO, FEE_PRICING, "ana-fees")
    console = await world.console()
    revision = world.state.runs[run.id].revision

    with pytest.raises(Conflict) as refused:
        await world.runs.carry_run(console, run.id, elsewhere.id)

    refused_as_elsewhere(refused)
    kept = world.state.runs[run.id]
    assert (kept.state, kept.session_id, kept.revision) == (RunState.ORPHANED, ended, revision)


def _market_research(project: uuid.UUID) -> PlaybookStart:
    return PlaybookStart(namespace="baton", name="market-research", project_id=project, inputs={"question": "Fees?"})


async def test_a_session_starts_no_playbook_run_of_another_project_and_stores_nothing() -> None:
    """AC-452: D646: the fee pricing study's session asks for a market research run in Payments, which no step of could
    ever start from it; the goal and the inputs are not stored either."""
    world = two_projects()
    caller, elsewhere = await session_in(world, ANA, ANA_STUDIO, FEE_PRICING, "ana-fees")
    journaled, texts = types(world), dict(world.journal_store.texts)

    with pytest.raises(Conflict) as refused:
        await world.playbooks.start(caller, _market_research(PROJECT.project_id))

    refused_as_elsewhere(refused)
    assert [run for run in world.state.runs.values() if run.session_id == elsewhere.id] == []
    assert (types(world), world.journal_store.texts) == (journaled, texts)


async def test_a_playbook_run_in_a_project_the_caller_may_not_see_answers_404_not_409() -> None:
    """M3228: the 409 names the run's project, so it comes only after the start proved the caller sees it."""
    world = two_projects()
    caller, _ = await session_in(world, ANA, ANA_STUDIO, FEE_PRICING, "ana-fees")
    world.projects.hidden[ANA] = {PROJECT.project_id}

    with pytest.raises(NotFound):
        await world.playbooks.start(caller, _market_research(PROJECT.project_id))


async def test_the_console_starts_a_playbook_run_in_a_project_its_sign_in_is_not_in() -> None:
    """D654: the console's sign-in session works in no project, so it starts a playbook run in Payments, as startRun."""
    world = two_projects()
    console = await world.console()

    run = await world.playbooks.start(console, _market_research(PROJECT.project_id))

    assert (run.project_id, run.session_id) == (PROJECT.project_id, console.session_id)
    assert "run.started" in types(world)
