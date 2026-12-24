"""The trust of a session write is the writing call's, never the trust the session started with (contracts/events.md
"Trust levels", D752): a status, a lane, a hooks state, a resume or a wake-up written at ``/mcp`` is ``mcp_device`` in
a session the hooks started, and a hook call in a session an MCP call started stays ``device_hook``."""

import dataclasses
from collections.abc import Awaitable, Callable, Iterator

import pytest

from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.execution.domain.sessions import Session, SessionState
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.execution.world import World, device_principal
from packages.server.tests.unit.shared.transactions import MemoryTransactionManager, memory_transactions

HOOKS = SessionStartRequest(
    host_kind="claude-code", host_session_id="host-1", remote="github.com/acme/payments", branch="main"
)


@pytest.fixture(autouse=True)
def transactions() -> Iterator[MemoryTransactionManager]:
    with memory_transactions() as manager:
        yield manager


def at_mcp(principal: Principal) -> Principal:
    """The device token as the ``/mcp`` filter hands it on (trust ``mcp_device``)."""
    return dataclasses.replace(principal, trust=TrustLevel.MCP_DEVICE)


def trust_of(world: World, kind: str) -> TrustLevel:
    """The trust of the latest journal entry of ``kind``."""
    found = [e for entries in world.journal_store.entries_by_chain.values() for e in entries if e.type == kind]
    assert found, f"no {kind} entry"
    return found[-1].attribution.trust


async def post_status(world: World, caller: Principal, session: Session) -> str:
    await world.sessions.post_status(caller, session.id, "Drafting the Q3 summary")
    return "status.posted"


async def start_lane(world: World, caller: Principal, session: Session) -> str:
    await world.sessions.start_lane(caller, session.id, label="research", host_agent_id="sub-1")
    return "lane.started"


async def change_hooks_state(world: World, caller: Principal, session: Session) -> str:
    await world.sessions.change_hooks_state(caller, session.id, "inactive")
    return "session.hooks_state_changed"


async def resume(world: World, caller: Principal, session: Session) -> str:
    await world.sessions.start(caller, HOOKS)
    return "session.resumed"


async def wake(world: World, caller: Principal, session: Session) -> str:
    world.state.sessions[session.id].state = SessionState.IDLE
    await world.sessions.heartbeat(caller, session.id, activity=True)
    return "session.state_changed"


WRITES = [post_status, start_lane, change_hooks_state, resume, wake]
Write = Callable[[World, Principal, Session], Awaitable[str]]


@pytest.mark.parametrize("write", WRITES, ids=lambda write: write.__name__)
async def test_a_write_at_mcp_in_a_session_the_hooks_started_is_journaled_mcp_device(write: Write) -> None:
    world = World()
    session = (await world.sessions.start(device_principal(), HOOKS)).session
    assert session.trust is TrustLevel.DEVICE_HOOK

    kind = await write(world, at_mcp(device_principal()), session)

    assert trust_of(world, kind) is TrustLevel.MCP_DEVICE


@pytest.mark.parametrize("write", WRITES, ids=lambda write: write.__name__)
async def test_a_hook_write_in_a_session_an_mcp_call_started_keeps_device_hook(write: Write) -> None:
    world = World()
    session = (await world.sessions.start(at_mcp(device_principal()), HOOKS)).session
    assert session.trust is TrustLevel.MCP_DEVICE

    kind = await write(world, device_principal(), session)

    assert trust_of(world, kind) is TrustLevel.DEVICE_HOOK
