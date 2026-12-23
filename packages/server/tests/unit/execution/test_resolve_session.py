"""``ResolveSession`` when a tool call leaves its session out (contracts/mcp.md "Sessions"): the caller's only live
session counts, and only a session the caller may act in is the caller's. A delegated token's session is the one its
service account started; a device's are that device's; the console's is the one behind its sign-in."""

from collections.abc import Iterator

import pytest

from baton_server.execution.application.commands import ResolveSession, TakeNotices
from baton_server.execution.application.handlers import ResolveSessionHandler, TakeNoticesHandler
from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.principal import Principal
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
