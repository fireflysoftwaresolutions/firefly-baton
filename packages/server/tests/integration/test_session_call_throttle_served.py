"""The beat of a chat's tool calls on the running server and PostgreSQL 17 (R38.7, R36.1): a session's MCP tool calls
renew it and extend its active interval at most once every 15 seconds on a replica, as its REST calls with a session
token do (D358), so a chat that calls a status tool many times a second writes neither its session row nor its
interval row on every call.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from baton_server.execution.adapters.web.heartbeat import BEAT_EVERY_SECONDS, BeatThrottle
from baton_server.identity.domain.tokens import TokenKind
from baton_server.integration.mcp.tools.kit import ToolKit
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import connected, text_of
from packages.server.tests.mcp.test_live_board_snapshot import VERSION, connector_of

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization = served.port, served.application, served.organization
issue = served.issue


class Clock:
    """The replica's monotonic clock as the throttle reads it, moved by the test."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def beats(application: Running) -> Iterator[Clock]:
    """The served replica's throttle of MCP calls, on a clock the test moves; on the replica's own clock afterwards."""
    kit = application.bean(ToolKit)
    clock = Clock()
    kit.beats = BeatThrottle(clock=clock)
    yield clock
    kit.beats = BeatThrottle()


async def tool(client: Any, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    answer = await client.call_tool(name, arguments)
    assert not answer.is_error, text_of(answer)
    return dict(answer.structured_content or {})


async def test_forty_status_calls_inside_fifteen_seconds_write_the_session_and_its_interval_once_on_postgresql(
    baton: Any, application: Running, organization: Organization, issue: Callable[..., Any], beats: Clock
) -> None:
    """Tom's chat reads its status 40 times within 15 seconds: the first call renews the session and extends its
    interval, and the 39 after it write neither row. Once 15 seconds have passed, the next call beats again."""
    tom = await add_member(baton, organization, "Tom")
    chat = await issue(organization, kind=TokenKind.CONNECTOR, member=await connector_of(baton, organization, tom))
    project = encode("prj", organization.project_id)

    async def rows(session_id: uuid.UUID) -> tuple[Any, ...]:
        """The session row's and its interval rows' versions (each UPDATE writes a new one) and times."""
        async with baton.transaction("baton_app", organization.id) as connection:
            session = await connection.fetchrow(
                "SELECT xmin::text AS version, last_heartbeat_at FROM sessions WHERE org_id = $1 AND id = $2",
                organization.id,
                session_id,
            )
            intervals = await connection.fetch(
                "SELECT xmin::text AS version, last_event_at FROM active_intervals WHERE org_id = $1 "
                "AND session_id = $2 ORDER BY lower(period)",
                organization.id,
                session_id,
            )
        return (tuple(session), *(tuple(interval) for interval in intervals))

    async with connected(application.url, chat, VERSION) as client:
        session = (await tool(client, "baton_session", {"project": project}))["session"]["id"]
        session_id = decode(session, "ses")
        status = {"session": session, "project": project}
        await tool(client, "baton_status", status)
        first = await rows(session_id)
        for _ in range(39):
            await tool(client, "baton_status", status)
        fortieth = await rows(session_id)
        beats.now += BEAT_EVERY_SECONDS
        await tool(client, "baton_status", status)
        later = await rows(session_id)

    assert fortieth == first
    assert later[0][1] > first[0][1]
