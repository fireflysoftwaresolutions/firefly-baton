"""``ResolveSession`` when a tool call leaves its session out (contracts/mcp.md "Sessions"): the caller's only live
session counts, and only a session the caller may act in is the caller's. A delegated token's session is the one its
service account started; a device's are that device's; the console's is the one behind its sign-in."""

import dataclasses
from collections.abc import Iterator

import pytest

from baton_protocol.problems import ProblemType
from baton_server.execution.application.commands import ResolveSession, TakeNotices
from baton_server.execution.application.handlers import ResolveSessionHandler, TakeNoticesHandler
from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.execution.domain.sessions import EndReason, Session
from baton_server.shared.kernel.assignment import DIRECT_HOST
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.principal import DIRECT_SESSION_REFUSED, Principal
from packages.server.tests.unit.execution.test_session_service import delegated_principal
from packages.server.tests.unit.execution.world import ORG, World, console_principal, device_principal
from packages.server.tests.unit.shared.transactions import MemoryTransactionManager, memory_transactions


@pytest.fixture(autouse=True)
def transactions() -> Iterator[MemoryTransactionManager]:
    with memory_transactions() as manager:
        yield manager


async def test_a_delegated_token_resolves_its_own_session_while_its_member_works_on_a_laptop() -> None:
    world = World()
    await world.start()
    delegated = (await world.sessions.start(delegated_principal(), SessionStartRequest(host_kind="mcp:sdk"))).session
    handler = ResolveSessionHandler(world.sessions)

    resolved = await handler.do_handle(ResolveSession(delegated_principal(), None))

    assert resolved == delegated.id


async def test_a_device_resolves_its_own_session_while_a_delegated_token_has_one_too() -> None:
    world = World()
    laptop = (await world.start()).session
    await world.sessions.start(delegated_principal(), SessionStartRequest(host_kind="mcp:sdk"))
    handler = ResolveSessionHandler(world.sessions)

    assert await handler.do_handle(ResolveSession(device_principal(), None)) == laptop.id


async def test_the_console_resolves_its_own_sign_ins_session_never_its_members_laptop_session() -> None:
    """The console's principal names the execution session behind its sign-in, as identity builds it: a call that
    leaves the session out resolves that one, while Ana's laptop session is live too."""
    world = World()
    laptop = (await world.start()).session
    console = await world.console()
    handler = ResolveSessionHandler(world.sessions)

    resolved = await handler.do_handle(ResolveSession(console, None))

    assert (resolved, resolved == laptop.id) == (console.session_id, False)


@pytest.mark.parametrize("caller", [delegated_principal(), console_principal()], ids=["delegated", "console"])
async def test_a_named_session_the_caller_cannot_act_in_is_unknown(caller: Principal) -> None:
    """``baton_session``'s resume, the status, the briefing resource and the work prompt all name their session here:
    a delegated token or the console naming Ana's laptop session gets the 404 of an unknown id."""
    world = World()
    laptop = (await world.start()).session
    handler = ResolveSessionHandler(world.sessions)

    with pytest.raises(NotFound):
        await handler.do_handle(ResolveSession(caller, laptop.id))


async def test_a_device_naming_its_own_session_resolves_it() -> None:
    world = World()
    laptop = (await world.start()).session
    handler = ResolveSessionHandler(world.sessions)

    assert await handler.do_handle(ResolveSession(device_principal(), laptop.id)) == laptop.id


async def test_a_delegated_token_cannot_take_the_notices_of_its_members_laptop_session() -> None:
    world = World()
    laptop = (await world.start()).session
    await world.sessions.add_notice(ORG, laptop.id, "lease_warning", "baton: one of your claims runs out")
    handler = TakeNoticesHandler(world.sessions)

    with pytest.raises(NotFound):
        await handler.do_handle(TakeNotices(delegated_principal(), laptop.id))

    assert await world.sessions.pending_notices(ORG, laptop.id) == 1


def at_mcp(principal: Principal) -> Principal:
    """The device token as the ``/mcp`` filter hands it on: an agent's call (trust ``mcp_device``, events.md)."""
    return dataclasses.replace(principal, trust=TrustLevel.MCP_DEVICE)


async def started_direct(world: World) -> Session:
    """Ana's CLI in a terminal on the laptop: her direct session, on the same device as her coding session."""
    request = SessionStartRequest(host_kind=DIRECT_HOST, remote="github.com/acme/payments", branch="main")
    return (await world.sessions.start(device_principal(), request)).session


async def test_a_device_token_at_mcp_naming_its_direct_session_is_refused_as_the_person() -> None:
    """The person's direct session never acts at ``/mcp`` (contracts/mcp.md "Sessions"), whether its own token or
    the device token names it: 403 with the refusal the direct session's token gets."""
    world = World()
    await world.start()
    direct = await started_direct(world)

    with pytest.raises(Forbidden) as refused:
        await world.sessions.act_in(at_mcp(device_principal()), direct.id)

    assert refused.value.detail == DIRECT_SESSION_REFUSED


async def test_a_device_token_at_mcp_naming_its_direct_session_to_resolve_is_refused() -> None:
    world = World()
    await world.start()
    direct = await started_direct(world)
    handler = ResolveSessionHandler(world.sessions)

    with pytest.raises(Forbidden):
        await handler.do_handle(ResolveSession(at_mcp(device_principal()), direct.id))


async def test_a_device_token_at_mcp_still_acts_in_its_devices_agent_session() -> None:
    world = World()
    laptop = (await world.start()).session
    await started_direct(world)

    acting = await world.sessions.act_in(at_mcp(device_principal()), laptop.id)

    assert (acting.session_id, acting.agent_id) == (laptop.id, laptop.agent_id)


async def test_a_device_token_at_mcp_that_names_no_session_never_counts_its_direct_session() -> None:
    """With the coding session and the direct session both live, the coding session is the only one an MCP call
    acts in, so it resolves; with the direct session alone, the call must start its own session."""
    world = World()
    laptop = (await world.start()).session
    direct = await started_direct(world)
    handler = ResolveSessionHandler(world.sessions)

    assert await handler.do_handle(ResolveSession(at_mcp(device_principal()), None)) == laptop.id

    await world.sessions.end(device_principal(), laptop.id, reason=EndReason.HOST_END)
    with pytest.raises(ValidationFailed) as required:
        await handler.do_handle(ResolveSession(at_mcp(device_principal()), None))
    assert required.value.slug is ProblemType.SESSION_REQUIRED
    assert await handler.do_handle(ResolveSession(device_principal(), None)) == direct.id, "REST is unchanged"


async def test_the_device_cli_over_rest_still_acts_in_its_direct_session() -> None:
    world = World()
    await world.start()
    direct = await started_direct(world)

    acting = await world.sessions.act_in(device_principal(), direct.id)

    assert acting.session_id == direct.id
