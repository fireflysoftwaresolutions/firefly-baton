"""A lane records its sub-agent, the step and the scope it works on, when it started and ended, and its outcome
(R28.6)."""

import datetime as dt

from baton_server.execution.domain.sessions import LaneOutcome
from packages.server.tests.unit.execution.test_runs_stay_in_their_project import (
    BEN,
    BEN_DEVICE,
    run_with_a_step_for_ben,
    session_in,
    two_projects,
)
from packages.server.tests.unit.execution.world import PROJECT


async def test_a_lane_records_its_sub_agent_step_scope_start_end_and_outcome() -> None:
    """AC-497: A lane records its sub-agent, step, scope and outcome."""
    world = two_projects()
    _, _, step = await run_with_a_step_for_ben(world)
    caller, here = await session_in(world, BEN, BEN_DEVICE, PROJECT.project_id, "ben-code")
    started = world.clock.current
    lane = await world.sessions.start_lane(
        caller,
        here.id,
        label="api",
        agent_type="general-purpose",
        host_agent_id="a-17",
        step_id=step.id,
        scope_patterns=("services/**",),
    )
    world.clock.advance(minutes=20)
    ended = await world.sessions.end_lane(caller, here.id, lane.id, LaneOutcome.DONE)
    assert (ended.agent_type, ended.host_agent_id, ended.step_id, ended.scope_patterns) == (
        "general-purpose",
        "a-17",
        step.id,
        ("services/**",),
    )
    assert (ended.started_at, ended.ended_at, ended.outcome) == (
        started,
        started + dt.timedelta(minutes=20),
        LaneOutcome.DONE,
    )
    assert world.types()[-2:] == ["lane.started", "lane.ended"]
