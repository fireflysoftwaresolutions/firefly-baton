"""``TakeNotices``: an MCP answer takes its session's pending notices once, as the hooks do (contracts/mcp.md,
"Notices"), and only from the caller's own session."""

from collections.abc import Iterator

import pytest

from baton_server.execution.application.commands import TakeNotices
from baton_server.execution.application.handlers import TakeNoticesHandler
from baton_server.shared.kernel.errors import NotFound
from packages.server.tests.unit.execution.world import BEN, ORG, World, device_principal, session_principal
from packages.server.tests.unit.shared.transactions import MemoryTransactionManager, memory_transactions

CLAIM = "clm_01jfb0q4z6x8n2m4k6h8g0f2d4"


@pytest.fixture(autouse=True)
def transactions() -> Iterator[MemoryTransactionManager]:
    with memory_transactions() as manager:
        yield manager


async def test_the_session_takes_its_notices_once_as_contract_bodies() -> None:
    world = World()
    session = (await world.start()).session
    await world.sessions.add_notice(ORG, session.id, "lease_warning", "baton: one of your claims runs out", ref=CLAIM)
    handler = TakeNoticesHandler(world.sessions)

    taken = await handler.do_handle(TakeNotices(session_principal(session.id), session.id))

    assert [{key: value for key, value in body.items() if key != "id"} for body in taken] == [
        {
            "kind": "lease_warning",
            "summary": "baton: one of your claims runs out",
            "ref": CLAIM,
            "created_at": "2026-12-21T10:00:00.000000Z",
        }
    ]
    assert taken[0]["id"].startswith("ntc_")
    assert len(taken[0]["id"]) == 30
    assert await handler.do_handle(TakeNotices(session_principal(session.id), session.id)) == []


async def test_another_members_session_answers_not_found_and_keeps_its_notices() -> None:
    world = World()
    session = (await world.start()).session
    await world.sessions.add_notice(ORG, session.id, "broken", "baton: a maintainer broke one of your claims")
    handler = TakeNoticesHandler(world.sessions)

    with pytest.raises(NotFound):
        await handler.do_handle(TakeNotices(device_principal(member=BEN, device=BEN), session.id))

    assert await world.sessions.pending_notices(ORG, session.id) == 1
