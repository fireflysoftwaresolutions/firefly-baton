"""A person sets their agent's capacity; a lead only reads it (R46.8, R59.8): the agent's person changes its capacity,
journaled, and neither their lead nor the agent's own token changes it."""

import uuid

import pytest

from baton_server.identity.application.devices import DeviceService
from baton_server.identity.domain.devices import Agent
from baton_server.identity.domain.teams import Team, TeamMembership, TeamRole
from baton_server.shared.kernel.errors import Forbidden, NotFound, PersonRequired
from packages.server.tests.unit.identity.test_identity_access import BEA
from packages.server.tests.unit.identity.test_identity_services import ANA, ORG
from packages.server.tests.unit.identity.test_work_profiles import CARL, DORA, Profiles, _agent
from packages.server.tests.unit.shared.clock import START


async def test_the_person_sets_her_agents_capacity_and_neither_her_lead_nor_the_agent_changes_it() -> None:
    """AC-337 (in part: `baton agent set` through its console confirmation is the device CLI's): Bea's Claude Cowork
    agent has capacity 3; Bea sets it to 2 and it is journaled; Ana, her lead, is refused with 403 and reads capacity
    2 in the team view; Carl, who leads Sales, a team without Bea, and Dora, a member of Bea's team, are answered 404
    as for an unknown agent; the agent's own session token is refused too, and it stays 2."""
    world = Profiles()
    sales = Team(ORG, uuid.uuid4(), "Sales", START)
    world.state.teams[sales.id] = sales
    world.state.memberships[(sales.id, CARL)] = TeamMembership(sales.id, CARL, TeamRole.LEAD, START)
    world.state.memberships[(world.team.id, DORA)] = TeamMembership(world.team.id, DORA, TeamRole.MEMBER, START)
    agent = Agent(ORG, uuid.uuid4(), "claude-cowork", "Claude Cowork", START, member_id=BEA, capacity=3)
    world.state.agents[agent.id] = agent
    devices = DeviceService(
        world.devices, world.agents, world.tokens, world.notifier, world.watermarks, world.journal, world.facts,
        world.clock, world.teams,
    )  # fmt: skip

    changed = await devices.update_agent(
        world.person(BEA), agent.id, based_on=1, label=None, capabilities=None, surfaces=None, capacity=2
    )
    with pytest.raises(Forbidden) as lead:
        await devices.update_agent(
            world.person(ANA), agent.id, based_on=2, label=None, capabilities=None, surfaces=None, capacity=5
        )
    for other in (CARL, DORA):
        with pytest.raises(NotFound):
            await devices.update_agent(
                world.person(other), agent.id, based_on=2, label=None, capabilities=None, surfaces=None, capacity=5
            )
    own_session = _agent(world.person(BEA))
    with pytest.raises(PersonRequired):
        await devices.update_agent(
            own_session, agent.id, based_on=2, label=None, capabilities=None, surfaces=None, capacity=5
        )
    roster = await world.profiles.roster(world.person(ANA), world.team.id)

    assert changed.capacity == 2
    assert lead.value.detail == "Only the agent's person sets its capacity; a lead of their team reads it."
    assert world.entries("agent.capacity_changed") == [{"capacity": 2}]
    assert world.state.agents[agent.id].capacity == 2
    assert [a.capacity for row in roster.rows if row.member.id == BEA for a in row.agents] == [2]
