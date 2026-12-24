"""AC-52 (R11.1, R11.2): an MCP client with a valid token lists every tool of R11.1, the briefing tool among them, and
the briefing resource, whose read carries ttlMs 30000 and cacheScope private; every other resource's read carries
its own cache hint from contracts/mcp.md "Resources", never the SDK's default ttlMs 0 (immediately stale)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import MODERN, connected

pytestmark = pytest.mark.asyncio(loop_scope="module")

R11_1 = {
    "baton_session", "baton_session_end", "baton_briefing", "baton_status", "baton_check", "baton_claim",
    "baton_renew", "baton_release", "baton_handoff", "baton_request_handoff", "baton_tasks", "baton_task_add",
    "baton_task_start", "baton_task_update", "baton_activity_start", "baton_activity_record", "baton_activity_end",
    "baton_result_record", "baton_result_check", "baton_trace", "baton_who", "baton_ask", "baton_inbox",
}  # fmt: skip


async def test_a_client_finds_every_tool_and_the_briefing_resource_whose_read_carries_its_cache_hint(
    application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    token = await issue(organization)
    async with connected(application.url, token, MODERN) as client:
        tools = {tool.name for tool in (await client.list_tools()).tools}
        templates = [template.uri_template for template in (await client.list_resource_templates()).resource_templates]
        handle = ((await client.call_tool("baton_session", {})).structured_content or {})["session"]["id"]
        read = await client.read_resource(f"baton://sessions/{handle}/briefing")

    assert R11_1 - tools == set()
    assert "baton://sessions/{session}/briefing" in templates
    assert (read.ttl_ms, read.cache_scope) == (30_000, "private")


async def test_the_note_policy_and_board_reads_carry_their_own_cache_hints(
    application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    token = await issue(organization)
    project = encode("prj", organization.project_id)
    async with connected(application.url, token, MODERN) as client:
        note = await client.read_resource(f"baton://projects/{project}/note")
        policy = await client.read_resource(f"baton://projects/{project}/policy")
        board = await client.read_resource("ui://baton/board")

    assert [(read.ttl_ms, read.cache_scope) for read in (note, policy, board)] == [
        (60_000, "private"),
        (300_000, "private"),
        (3_600_000, "private"),
    ]
