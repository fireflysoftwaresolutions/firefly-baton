"""A person sets their agent's capacity; a lead only reads it (R46.8, R59.8): the agent's person changes its capacity,
journaled, and neither their lead nor the agent's own token changes it."""

import uuid

import pytest

from baton_server.identity.application.devices import DeviceService
from baton_server.identity.domain.devices import Agent
from baton_server.shared.kernel.errors import DomainError, PersonRequired
from packages.server.tests.unit.identity.test_identity_access import BEA
from packages.server.tests.unit.identity.test_identity_services import ANA, ORG
from packages.server.tests.unit.identity.test_work_profiles import Profiles, _agent
from packages.server.tests.unit.shared.clock import START


async def test_the_person_sets_her_agents_capacity_and_neither_her_lead_nor_the_agent_changes_it() -> None:
    """AC-337 (in part: the lead's change answers 404 not-found where the criterion says 403, and neither `baton agent
    set` through its console confirmation nor the team view showing the lead the capacity is proved here): Bea's Claude
    Cowork agent has capacity 3; Bea sets it to 2 and it is journaled; Ana, her lead, and the agent's own session
    token try other values, are refused, and it stays 2."""
    world = Profiles()
    agent = Agent(ORG, uuid.uuid4(), "claude-cowork", "Claude Cowork", START, member_id=BEA, capacity=3)
    world.state.agents[agent.id] = agent
    devices = DeviceService(
        world.devices, world.agents, world.tokens, world.notifier, world.watermarks, world.journal, world.facts,
        world.clock,
    )  # fmt: skip

    changed = await devices.update_agent(
        world.person(BEA), agent.id, based_on=1, label=None, capabilities=None, surfaces=None, capacity=2
    )
    with pytest.raises(DomainError):
        await devices.update_agent(
            world.person(ANA), agent.id, based_on=2, label=None, capabilities=None, surfaces=None, capacity=5
        )
    own_session = _agent(world.person(BEA))
    with pytest.raises(PersonRequired):
        await devices.update_agent(
            own_session, agent.id, based_on=2, label=None, capabilities=None, surfaces=None, capacity=5
        )

    assert changed.capacity == 2
    assert world.entries("agent.capacity_changed") == [{"capacity": 2}]
    assert world.state.agents[agent.id].capacity == 2
