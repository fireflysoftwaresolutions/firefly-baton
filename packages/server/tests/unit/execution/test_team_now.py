"""What the team view shows of each person now (reportTeam's ``now`` and ``agents``, R31.6, AC-327), from
execution: the running steps the person or one of their agents is responsible for, and each agent's live
sessions; no measured time."""

import uuid

from baton_protocol.ids import encode
from baton_server.execution.domain.sessions import EndReason
from baton_server.execution.domain.work import ProgressRun, Step, StepState
from baton_server.shared.kernel.events import TextField
from packages.server.tests.unit.execution.world import ANA, BEN, ORG, World
from packages.server.tests.unit.shared.clock import START

ANA_AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a6e1")


def run_with(world: World, *steps: Step) -> ProgressRun:
    run, _ = ProgressRun.start(
        org_id=ORG,
        run_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        owner_member_id=ANA,
        goal=TextField("goal", "EU fee benchmarks"),
        now=START,
        steps=steps,
    )
    world.state.runs[run.id] = run
    return run


def step(number: int, state: StepState, member: uuid.UUID | None, agent: uuid.UUID | None = None) -> Step:
    return Step(
        id=uuid.uuid4(),
        number=number,
        name=f"step {number}",
        state=state,
        assignee_member_id=member,
        assignee_agent_id=agent,
    )


async def test_a_persons_running_steps_include_their_agents_and_leave_out_steps_that_do_not_run() -> None:
    world = World()
    own = step(1, StepState.RUNNING, ANA)
    agents = step(2, StepState.RUNNING, ANA, ANA_AGENT)
    run_with(world, own, agents, step(3, StepState.PENDING, ANA), step(4, StepState.RUNNING, BEN))

    found = await world.api.team_now(ORG, [ANA])

    assert sorted(found[ANA].steps_running) == sorted([own.id, agents.id])
    assert set(found) == {ANA}


async def test_each_agent_lists_its_live_sessions_and_ended_ones_are_left_out() -> None:
    world = World()
    live = (await world.start("host-1")).session
    ended = (await world.start("host-2")).session
    await world.sessions.end_sessions(ORG, [ended.id], EndReason.CLI)

    found = await world.api.team_now(ORG, [ANA, BEN])

    assert [body["id"] for body in found[ANA].sessions_by_agent[live.agent_id]] == [encode("ses", live.id)]
    assert (found[BEN].sessions_by_agent, found[BEN].steps_running) == ({}, ())


async def test_a_running_step_of_an_agent_with_no_live_session_counts_for_its_person() -> None:
    world = World()
    world.identity.member_agents[ANA] = [ANA_AGENT]
    unattended = step(1, StepState.RUNNING, None, ANA_AGENT)
    run_with(world, unattended)

    found = await world.api.team_now(ORG, [ANA, BEN])

    assert found[ANA].steps_running == (unattended.id,)
    assert world.identity.agent_reads == [2], "one read of the agents for the whole team"
