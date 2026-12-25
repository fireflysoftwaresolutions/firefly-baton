"""The running step a session names (R16.24, D547, R54.7): the who report's ``run_step`` and the live board's run
steps, under one rule. A session names a step it runs, whose responsible is its person, its agent or one of its
lanes, of a run in the session's project; the lowest-numbered when it runs more than one, with how many more.

The work is a market study: Ana's EU pricing readout, its sources and its draft."""

import dataclasses
import uuid

from baton_protocol.ids import encode
from baton_server.execution.domain.work import RunMode, Step
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.execution.world import ANA, BEN, ORG, World, device_principal, session_principal


async def readout(world: World, principal: Principal, *steps: Step) -> uuid.UUID:
    """Ana's readout with ``steps``; Ana and Ben are members, so a step may be theirs."""
    world.identity.names.setdefault(ANA, "Ana")
    world.identity.names.setdefault(BEN, "Ben")
    run = await world.runs.start_run(
        principal,
        goal="EU pricing readout",
        mode=RunMode.AUTO,
        kind_of_work="market-research",
        estimate_minutes=60,
        project_id=None,
        session_id=None,
        steps=steps,
    )
    return run.id


async def test_a_session_names_the_lowest_step_it_runs_for_its_person_with_how_many_more() -> None:
    world = World()
    world.identity.names[ANA] = "Ana"
    session = (await world.start()).session
    principal = session_principal(session.id)
    sources, draft, review = (
        Step(uuid.uuid4(), 0, "collect the sources", assignee_member_id=ANA),
        Step(uuid.uuid4(), 0, "draft the readout", assignee_member_id=ANA),
        Step(uuid.uuid4(), 0, "review the readout", assignee_member_id=ANA),
    )
    run_id = await readout(world, principal, sources, draft, review)
    for step in (draft, sources):
        await world.runs.transition_step(principal, run_id, step.id, "start")

    found = await world.api.run_steps_of_sessions(principal, [session.id])
    assert found == {
        session.id: {
            "run": {"id": encode("run", run_id), "goal": found[session.id]["run"]["goal"]},
            "id": encode("stp", sources.id),
            "number": 1,
            "name": "collect the sources",
            "of": 3,
            "more": 1,
        }
    }
    assert found[session.id]["run"]["goal"]["text"] == "EU pricing readout"
    assert found[session.id]["run"]["goal"]["framed"].startswith("[baton: text by Ana,")


async def test_a_session_names_no_step_another_holds_one_of_another_project_or_one_the_reader_may_not_see() -> None:
    """Owning the run is not running its step; a step held by another person, or by a team, is not the session's;
    a run outside the session's project never stands for it (R54.12); and a reader who may not see the run reads
    nothing (R1.5)."""
    world = World()
    session = (await world.start()).session
    principal = session_principal(session.id)
    bens = Step(uuid.uuid4(), 0, "collect the sources", assignee_member_id=BEN)
    run_id = await readout(world, principal, bens)
    await world.runs.transition_step(principal, run_id, bens.id, "start")
    assert await world.api.run_steps_of_sessions(principal, [session.id]) == {}

    stored = world.state.runs[run_id]
    stored.steps[0].assignee_member_id = ANA
    assert set(await world.api.run_steps_of_sessions(principal, [session.id])) == {session.id}
    stored.project_id = uuid.uuid4()
    assert await world.api.run_steps_of_sessions(principal, [session.id]) == {}
    stored.project_id = session.project_id
    world.projects.outsiders.add(BEN)
    outsider = dataclasses.replace(device_principal(BEN), org_id=ORG)
    assert await world.api.run_steps_of_sessions(outsider, [session.id]) == {}


async def test_a_session_names_a_step_its_agent_or_one_of_its_lanes_holds_and_never_a_teams() -> None:
    world = World()
    session = (await world.start()).session
    principal = session_principal(session.id)
    lane = await world.sessions.start_lane(principal, session.id, label="reviewer", host_agent_id="a-1")
    other = (await world.start("host-2")).session
    elsewhere = await world.sessions.start_lane(
        session_principal(other.id), other.id, label="reviewer", host_agent_id="a-2"
    )
    step = Step(uuid.uuid4(), 0, "collect the sources", assignee_member_id=ANA)
    run_id = await readout(world, principal, step)
    await world.runs.transition_step(principal, run_id, step.id, "start")
    stored = world.state.runs[run_id].steps[0]
    held: list[bool] = []
    for lane_id, agent_id, team_id in (
        (lane.id, None, None),
        (None, session.agent_id, None),
        (None, None, uuid.uuid4()),
        (elsewhere.id, None, None),
    ):
        stored.assignee_member_id = None
        stored.assignee_lane_id, stored.assignee_agent_id, stored.assignee_team_id = lane_id, agent_id, team_id
        held.append(session.id in await world.api.run_steps_of_sessions(principal, [session.id]))
    assert session.agent_id is not None
    assert held == [True, True, False, False]
