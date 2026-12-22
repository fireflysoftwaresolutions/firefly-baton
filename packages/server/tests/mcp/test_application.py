"""``/mcp`` in the whole server on PostgreSQL: the route the server mounts, its authentication by baton tokens, and
the protocol sessions of 2025-11-25 clients in pyfly's shared SQL store (``pyfly.pyfly_mcp_sessions``)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from pyfly.mcp import McpSessionStore, SqlMcpSessionStore

from baton_server.configuration import BatonProperties
from baton_server.identity.domain.tokens import TokenKind
from baton_server.integration.mcp.catalog import Catalog
from baton_server.integration.mcp.profiles import CHAT_CORE
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import LEGACY, connected, http

pytestmark = pytest.mark.asyncio(loop_scope="module")

HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "probe", "version": "1"}},
}


async def test_the_scanned_server_starts_and_binds_the_cqrs_ports(application: Running) -> None:
    from pyfly.cqrs import CommandBus, QueryBus
    from pyfly.cqrs.command.bus import DefaultCommandBus
    from pyfly.cqrs.query.bus import DefaultQueryBus

    assert isinstance(application.bean(CommandBus), DefaultCommandBus)
    assert isinstance(application.bean(QueryBus), DefaultQueryBus)


async def test_the_server_keeps_protocol_sessions_in_the_sql_store(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    assert isinstance(application.bean(McpSessionStore), SqlMcpSessionStore)
    token = await issue(organization)
    async with connected(application.url, token, LEGACY) as client:
        listed = await client.list_tools()
        async with baton.connect() as connection:
            open_sessions = await connection.fetchval("SELECT count(*) FROM pyfly.pyfly_mcp_sessions")
    async with baton.connect() as connection:
        after_close = await connection.fetchval("SELECT count(*) FROM pyfly.pyfly_mcp_sessions")
    assert open_sessions == after_close + 1
    assert "baton_claim" in {tool.name for tool in listed.tools}


# The contract's tools whose commands and queries do not exist yet, by the operation each waits for.
WAITING_FOR_HANDLERS = {
    "baton_playbook_start": "startPlaybookRun",
    "baton_assignments": "listAssignments",
    "baton_team_view": "reportTeam",
    "baton_project_overview": "reportProjectOverview",
}


async def test_the_server_serves_every_tool_of_the_contract_whose_handlers_exist(
    application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    contract = [tool.name for tool in Catalog.load(application.bean(BatonProperties).contracts_dir).tools]
    token = await issue(organization)
    async with connected(application.url, token, "2026-07-28") as client:
        listed = await client.list_tools()
    assert [tool.name for tool in listed.tools] == [name for name in contract if name not in WAITING_FOR_HANDLERS]


async def test_a_chat_host_lists_the_core_set_reaches_every_tool_and_lists_all_on_the_full_sets_resource(
    application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    contract = [tool.name for tool in Catalog.load(application.bean(BatonProperties).contracts_dir).tools]
    served = [name for name in contract if name not in WAITING_FOR_HANDLERS]
    token = await issue(organization)
    async with connected(application.url, token, "2026-07-28", client_name="claude-ai") as chat:
        core = await chat.list_tools()
        unlisted = await chat.call_tool("baton_tasks", {})
    async with connected(application.url, token, LEGACY, client_name="claude-ai", path="/mcp/all") as full:
        every = await full.list_tools()
    async with connected(application.url, token, LEGACY, client_name="claude-code") as agent:
        agents = await agent.list_tools()
    assert [tool.name for tool in core.tools] == [name for name in served if name in CHAT_CORE]
    assert "baton_tasks" not in {tool.name for tool in core.tools}
    assert not unlisted.is_error
    assert [tool.name for tool in every.tools] == served
    assert [tool.name for tool in agents.tools] == served


async def test_without_a_token_mcp_answers_401_with_the_problem(application: Running) -> None:
    async with http(None, **HEADERS) as client:
        response = await client.post(f"{application.url}/mcp", json=INITIALIZE)
    assert response.status_code == 401
    assert response.json()["slug"] == "unauthorized"
    challenge = response.headers["www-authenticate"]
    assert challenge.startswith("Bearer ")
    assert f'resource_metadata="{application.url}/.well-known/oauth-protected-resource/mcp"' in challenge
    assert 'scope="baton.read baton.claims"' in challenge


async def test_the_full_sets_resource_names_its_own_metadata_in_its_challenge(application: Running) -> None:
    async with http(None, **HEADERS) as client:
        response = await client.post(f"{application.url}/mcp/all", json=INITIALIZE)
        metadata = await client.get(f"{application.url}/.well-known/oauth-protected-resource/mcp/all")
    assert response.status_code == 401
    challenge = response.headers["www-authenticate"]
    assert f'resource_metadata="{application.url}/.well-known/oauth-protected-resource/mcp/all"' in challenge
    assert metadata.json()["resource"] == f"{application.url}/mcp/all"


async def test_an_admin_token_is_refused_at_mcp(
    application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    from baton_server.shared.kernel.principal import Scope

    token = await issue(organization, kind=TokenKind.ADMIN, scopes=frozenset({Scope.READ, Scope.ADMIN}))
    async with http(token, **HEADERS) as client:
        response = await client.post(f"{application.url}/mcp", json=INITIALIZE)
    assert response.status_code == 403
    assert response.json()["detail"] == "Admin tokens are not accepted at /mcp."
