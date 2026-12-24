"""``reassignStep`` (R52.8, R54.4, R54.7, D807): who answers for a step gives it, with a reason, to another member,
team or agent. The state stays: an unverified step stays unverified with its last checkpoint, now the new
responsible's, whose next session resumes it from there. Execution's services on in-memory ports and the built-in
code change playbook, whose first step Ana's session runs."""

import uuid
from typing import Any

import pytest

from baton_protocol.problems import ProblemType
from baton_server.execution.application.assignments import AssigneeSpec
from baton_server.execution.application.runs import ASSIGNED_TO_YOU
from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.execution.domain.sessions import EndReason
from baton_server.execution.domain.work import ProgressRun, StepState
from baton_server.shared.kernel.assignment import Assignment, Holder, UnitKind, Via
from baton_server.shared.kernel.errors import DomainError
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.execution.test_playbook_runs import journal, session_of, started, step_of
from packages.server.tests.unit.execution.world import ANA, BEN, World, device_principal, session_principal

REASON = "Ana is out this week; Ben has the figures"


async def refused(slug: ProblemType, call: Any) -> DomainError:
    with pytest.raises(DomainError) as caught:
        await call
    assert caught.value.slug is slug
    return caught.value


async def running(world: World) -> tuple[Principal, ProgressRun, uuid.UUID]:
    """Ana's run of the code change playbook, its first step running in her session."""
    principal, run = await started(world, "code-change", assignments={"plan": AssigneeSpec(member_id=ANA)})
    plan = step_of(run, "plan")
    await world.runs.transition_step(principal, run.id, plan.id, "start")
    return principal, run, plan.id


async def orphaned(world: World) -> tuple[ProgressRun, uuid.UUID, uuid.UUID]:
    """The step Ana's ended session left unverified, and the checkpoint the end recorded; the run that session
    owned is orphaned."""
    principal, run, step_id = await running(world)
    assert principal.session_id is not None
    ended = world.state.sessions[principal.session_id]
    await world.sessions.end_session(ended, reason=EndReason.HOST_END, attribution=principal.attribution())
    (checkpoint,) = world.state.checkpoints
    return run, step_id, checkpoint.id


async def unverified(world: World) -> tuple[ProgressRun, uuid.UUID, uuid.UUID]:
    """``orphaned``, with the run carried into Ana's next session (UC-38)."""
    run, step_id, checkpoint_id = await orphaned(world)
    fresh = await session_of(world, "host-2")
    assert fresh.session_id is not None
    await world.runs.carry_run(fresh, run.id, fresh.session_id)
    return run, step_id, checkpoint_id


async def bens_session(world: World) -> Principal:
    request = SessionStartRequest(
        host_kind="claude-code", host_session_id="ben-1", remote="github.com/acme/payments", branch="main"
    )
    return session_principal((await world.sessions.start(device_principal(BEN), request)).session.id, BEN)


async def test_the_runs_owner_reassigns_an_unverified_step_and_its_new_responsible_resumes_it_from_its_checkpoint() -> (
    None
):
    world = World()
    run, step_id, checkpoint_id = await unverified(world)
    _, step = await world.playbooks.reassign(
        device_principal(ANA), run.id, step_id, to=AssigneeSpec(member_id=BEN), reason=REASON
    )
    assert (step.responsible, step.state) == (Holder.person(BEN), StepState.UNVERIFIED)
    (entry,) = journal(world, "step.reassigned")
    assert (entry["from_member"], entry["to_member"], entry["checkpoint"]) == (str(ANA), str(BEN), str(checkpoint_id))
    assert (BEN, "assignment", ASSIGNED_TO_YOU) in {
        (member, kind, summary) for member, kind, _, summary in world.inbox.told
    }
    ben = await bens_session(world)
    assert ben.session_id is not None
    _, resumed = await world.playbooks.resume(ben, run.id, step_id, session_id=ben.session_id)
    assert (resumed.state, resumed.session_id) == (StepState.RUNNING, ben.session_id)
    assert journal(world, "step.resumed")[0]["checkpoint"] == str(checkpoint_id)


async def test_a_step_a_live_session_runs_is_not_reassigned() -> None:
    """AC-296 (in part: 409 naming the session, delegation): A step a live session runs is not reassigned."""
    world = World()
    _, run, step_id = await running(world)
    await refused(
        ProblemType.WORK_IN_PROGRESS,
        world.playbooks.reassign(device_principal(ANA), run.id, step_id, to=AssigneeSpec(member_id=BEN), reason=REASON),
    )


@pytest.mark.parametrize(
    ("event", "glyph", "text", "reason", "closed"),
    [
        ("close", "✓", "The plan is in the ticket", None, StepState.DONE),
        ("skip", None, None, "Planned in the ticket already", StepState.SKIPPED),
    ],
    ids=["done", "skipped"],
)
async def test_a_closed_step_is_reopened_before_anyone_reassigns_it(
    event: str, glyph: str | None, text: str | None, reason: str | None, closed: StepState
) -> None:
    world = World()
    principal, run, step_id = await running(world)
    _, step = await world.runs.transition_step(principal, run.id, step_id, event, glyph=glyph, text=text, reason=reason)
    assert step.state is closed
    error = await refused(
        ProblemType.TRANSITION_NOT_ALLOWED,
        world.playbooks.reassign(device_principal(ANA), run.id, step_id, to=AssigneeSpec(member_id=BEN), reason=REASON),
    )
    assert error.context["allowed_transitions"] == ["reopen"]


async def test_a_member_who_answers_for_nothing_of_the_step_does_not_reassign_it() -> None:
    world = World()
    run, step_id, _ = await unverified(world)
    await refused(
        ProblemType.FORBIDDEN,
        world.playbooks.reassign(device_principal(BEN), run.id, step_id, to=AssigneeSpec(member_id=BEN), reason=REASON),
    )


async def test_an_agent_reassigns_another_persons_step_only_through_its_person() -> None:
    """An agent of Ana's, in a session that does not own the run, gets ``person-required``: from her device token,
    the refusal the command gateway turns into a person confirmation (ADR 0047)."""
    world = World()
    run, step_id, _ = await unverified(world)
    agent = await session_of(world, "host-3")
    await refused(
        ProblemType.PERSON_REQUIRED,
        world.playbooks.reassign(agent, run.id, step_id, to=AssigneeSpec(member_id=BEN), reason=REASON),
    )


async def test_the_step_of_an_orphaned_run_is_reassigned_once_its_owner_carries_the_run() -> None:
    world = World()
    run, step_id, _ = await orphaned(world)
    error = await refused(
        ProblemType.TRANSITION_NOT_ALLOWED,
        world.playbooks.reassign(device_principal(ANA), run.id, step_id, to=AssigneeSpec(member_id=BEN), reason=REASON),
    )
    assert error.context["allowed_transitions"] == ["carry"]


async def test_a_reassignment_to_the_same_responsible_records_nothing_and_keeps_the_steps_version() -> None:
    world = World()
    run, step_id, checkpoint_id = await unverified(world)
    step = run.step(step_id)
    version, responsible = step.version, step.responsible
    same = Assignment(
        kind=UnitKind.STEP,
        via=Via.ASSIGN,
        responsible=responsible,
        accountable=None,
        consulted=frozenset(),
        informed=frozenset(),
        previous_responsible=responsible,
        previous_accountable=None,
    )
    assert run.reassign_step(step_id, same, reason=None, checkpoint_id=checkpoint_id) == []
    assert (step.version, step.responsible, step.state) == (version, responsible, StepState.UNVERIFIED)


async def test_a_reassignment_based_on_an_older_version_of_the_step_is_refused() -> None:
    world = World()
    run, step_id, _ = await unverified(world)
    current = (await world.runs.run(device_principal(), run.id)).step(step_id).version
    await refused(
        ProblemType.STALE_VERSION,
        world.playbooks.reassign(
            device_principal(ANA),
            run.id,
            step_id,
            to=AssigneeSpec(member_id=BEN),
            reason=REASON,
            base_version=current - 1,
        ),
    )
    assert journal(world, "step.reassigned") == []
