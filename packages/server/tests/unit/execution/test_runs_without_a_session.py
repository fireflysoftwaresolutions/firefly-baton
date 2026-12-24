"""A run whose session ended and was removed under the journal's retention (D573, contracts/openapi.yaml
``Run.session``): it keeps its owner, steps and state and reads with no session; its owner carries it into a live
session when it was orphaned; and nobody acts on it as "in the run's session" any more, so a member who is not its
owner changes nothing of it, whatever session they act in."""

import uuid

import pytest

from baton_server.execution.application.views import Names, run_body
from baton_server.execution.domain.sessions import EndReason
from baton_server.execution.domain.work import RunMode, RunState, Step
from baton_server.shared.kernel.errors import Forbidden
from packages.server.tests.unit.execution.world import BEN, World, device_principal, session_principal
from packages.server.tests.unit.shared.clock import START


async def run_retention_released(world: World) -> tuple[uuid.UUID, uuid.UUID]:
    """Ana's run, orphaned by the end of its session, then released from it by the sessions retention; and the new
    session of hers that can carry it."""
    first = session_principal((await world.start()).session.id)
    run = await world.runs.start_run(
        first,
        goal="market study",
        mode=RunMode.AUTO,
        kind_of_work=None,
        estimate_minutes=None,
        project_id=None,
        session_id=None,
        steps=(Step(uuid.uuid4(), 0, "interviews"),),
    )
    assert first.session_id is not None
    await world.sessions.end_session(
        world.state.sessions[first.session_id], reason=EndReason.HOST_END, attribution=first.attribution()
    )
    assert world.state.runs[run.id].state is RunState.ORPHANED
    world.state.runs[run.id].session_id = None  # what baton_sessions_apply_retention does to it
    laptop = (await world.start("host-2")).session
    return run.id, laptop.id


async def test_it_reads_with_no_session_and_keeps_its_owner_and_state() -> None:
    world = World()
    run_id, _ = await run_retention_released(world)
    run = await world.runs.run(await world.console(), run_id)

    body = run_body(run, Names(), START, 0, None)

    assert body["session"] is None
    assert body["state"] == "orphaned"


async def test_its_owner_carries_it_into_a_live_session() -> None:
    world = World()
    run_id, laptop = await run_retention_released(world)

    carried = await world.runs.carry_run(await world.console(), run_id, laptop)

    assert (carried.state, carried.session_id) == (RunState.RUNNING, laptop)
    assert "run.carried" in world.types()


async def test_another_member_changes_nothing_of_it_from_a_session_of_none() -> None:
    """Ben's device token acts in no session, and the run is in none: "the caller is in the run's session" must not
    hold for two absent sessions."""
    world = World()
    run_id, _ = await run_retention_released(world)
    ben = device_principal(BEN, uuid.uuid4())
    assert ben.session_id is None

    with pytest.raises(Forbidden):
        await world.runs.add_steps(ben, run_id, [Step(uuid.uuid4(), 0, "survey")])

    assert len(world.state.runs[run_id].steps) == 1
