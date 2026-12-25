"""A call of a session counts to its active time (R36.1). An MCP tool call, or a REST call with the session's token,
is the session's heartbeat (``TouchSession``), and counts at its server time to the work the session runs then: its
running activity, that activity's item and its step. A chat or Cowork session reports its activity only by its calls.

The ledger is the boundary here: the fake records each event counted, with its time and the work it counted to.
"""

import dataclasses
import uuid

from baton_server.execution.application.commands import TouchSession
from baton_server.execution.application.handlers import TouchSessionHandler
from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.execution.test_connector_call_renewal import chat_principal
from packages.server.tests.unit.execution.world import PROJECT, World
from packages.server.tests.unit.shared.transactions import memory_transactions

RESEARCH_STEP = uuid.UUID(int=0x5E)


async def chat_session(world: World) -> Principal:
    """Ana's Claude chat in the project, as its calls act in its session."""
    chat = chat_principal()
    request = SessionStartRequest(host_kind="mcp:claude-ai", project_id=PROJECT.project_id)
    session = (await world.sessions.start(chat, request)).session
    return dataclasses.replace(chat, session_id=session.id)


async def call(world: World, chat: Principal) -> None:
    assert chat.session_id is not None
    with memory_transactions():
        await TouchSessionHandler(world.sessions, world.clock).do_handle(TouchSession(chat, chat.session_id))


async def test_a_chats_call_counts_to_the_activity_it_runs_its_item_and_its_step() -> None:
    world = World()
    chat = await chat_session(world)
    item = world.items.add("RS-ihu5cyodam75")
    activity = await world.runs.start_activity(
        chat, item="RS-ihu5cyodam75", title="Collect sources", step_id=RESEARCH_STEP
    )

    await call(world, chat)

    assert world.ledger.counted == [(chat.session_id, world.clock.current, item, activity.id, RESEARCH_STEP)]


async def test_a_chats_call_while_its_activity_is_paused_counts_to_the_project_only() -> None:
    """A paused activity's time stops, as its own active time does."""
    world = World()
    chat = await chat_session(world)
    world.items.add("RS-ihu5cyodam75")
    activity = await world.runs.start_activity(chat, item="RS-ihu5cyodam75", title="Collect sources")
    world.state.activities[activity.id].transition("pause", world.clock.current)

    await call(world, chat)

    assert world.ledger.counted == [(chat.session_id, world.clock.current, None, None, None)]
