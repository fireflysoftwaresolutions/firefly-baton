"""``ExecutionApi.own_session``, the session a handoff is sent from and a result is produced in (D613): the caller's
member's, and one the caller may act in. A delegated token or the console naming the member's laptop session gets
none, so neither a handoff nor a result is ever attributed to the laptop's agent."""

import pytest

from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.execution.test_session_service import delegated_principal
from packages.server.tests.unit.execution.world import World, console_principal, device_principal


@pytest.mark.parametrize("caller", [delegated_principal(), console_principal()], ids=["delegated", "console"])
async def test_a_caller_without_a_device_never_gets_its_members_laptop_session(caller: Principal) -> None:
    world = World()
    laptop = (await world.start()).session
    assert await world.api.own_session(caller, laptop.id) is None


async def test_the_device_gets_its_own_session_with_its_agent() -> None:
    world = World()
    laptop = (await world.start()).session
    own = await world.api.own_session(device_principal(), laptop.id)
    assert own is not None
    assert (own.session_id, own.agent_id) == (laptop.id, laptop.agent_id)


async def test_a_delegated_token_gets_the_session_its_service_account_opened() -> None:
    world = World()
    opened = (await world.sessions.start(delegated_principal(), SessionStartRequest(host_kind="mcp:sdk"))).session
    own = await world.api.own_session(delegated_principal(), opened.id)
    assert own is not None
    assert own.session_id == opened.id
