"""``/mcp`` on pyfly's streamable HTTP transport, through real MCP clients on both protocol versions
(contracts/mcp.md "Transport and protocol", "Answers"; mcp-auth.md for what the API tokens may do).

The tools here are a test ``ToolSet`` serving three contract tools, ``fetch`` (scope ``read``),
``baton_session_end`` and ``baton_claim`` (scope ``claims``), so that what the transport and the dispatcher do
(authentication, scopes, rate limits, argument and answer checks, refusals as tool errors, protocol sessions) is
tested apart from any context's handlers.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import pytest
from mcp import types
from mcp.shared.exceptions import MCPError
from pyfly.container import component

from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.mcp.support import (
    MODERN,
    PROTOCOL_OF,
    VERSIONS,
    caller,
    config,
    connected,
    http,
    served,
)

READER = "btn_reader"
CLAIMER = "btn_claimer"
ADMIN = "btn_admin"
CALLERS = {
    READER: caller(Scope.READ),
    CLAIMER: caller(Scope.READ, Scope.CLAIMS),
    ADMIN: caller(Scope.READ, Scope.CLAIMS, kind="admin"),
}
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "probe", "version": "1"}},
}
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@component
class ProbeTools(ToolSet):
    """``fetch`` answers the record named by ``id``: ``missing`` is unknown, ``broken`` answers outside its schema."""

    def tools(self) -> Mapping[str, ToolFunction]:
        return {"fetch": self.fetch, "baton_session_end": self.end, "baton_claim": self.claim}

    async def claim(self, call: ToolCall) -> ToolAnswer:
        raise NotFound("claimable resource")

    async def fetch(self, call: ToolCall) -> ToolAnswer:
        record = call.text("id")
        if record == "missing":
            raise NotFound("record")
        if record == "broken":
            return ToolAnswer({"id": record}, "broken")
        return ToolAnswer({"id": record, "title": "A title", "text": "A text", "url": "https://x.test/r"}, "found")

    async def end(self, call: ToolCall) -> ToolAnswer:
        return ToolAnswer({"ended": True}, "Session ended.")


def problem(result: types.CallToolResult) -> Mapping[str, Any]:
    assert result.is_error, result
    content = result.structured_content or {}
    assert set(content) == {"problem"}, content
    return content["problem"]


@pytest.mark.parametrize("version", VERSIONS)
async def test_tools_list_announces_the_served_tools_with_the_contracts_schemas(version: str) -> None:
    async with served(ProbeTools, callers=CALLERS) as url, connected(url, READER, version) as client:
        listed = await client.list_tools()
        assert client.protocol_version == PROTOCOL_OF[version]
    by_name = {tool.name: tool for tool in listed.tools}
    assert set(by_name) == {"fetch", "baton_session_end", "baton_claim"}
    end = by_name["baton_session_end"]
    assert end.output_schema == {
        "type": "object",
        "properties": {"ended": {"type": "boolean"}},
        "required": ["ended"],
        "additionalProperties": False,
    }
    assert end.annotations is not None
    assert end.annotations.destructive_hint is True
    fetch = by_name["fetch"].annotations
    assert fetch is not None
    assert fetch.read_only_hint is True


async def test_list_results_carry_the_contracts_cache_hints() -> None:
    async with served(ProbeTools, callers=CALLERS) as url, connected(url, READER, MODERN) as client:
        tools = await client.list_tools()
        templates = await client.list_resource_templates()
    assert (tools.ttl_ms, tools.cache_scope) == (3_600_000, "private")
    assert (templates.ttl_ms, templates.cache_scope) == (30_000, "private")


@pytest.mark.parametrize("version", VERSIONS)
async def test_a_tool_answers_its_structured_content_and_text(version: str) -> None:
    async with served(ProbeTools, callers=CALLERS) as url, connected(url, READER, version) as client:
        result = await client.call_tool("fetch", {"id": "fnd_1"})
    assert not result.is_error
    assert result.structured_content == {"id": "fnd_1", "title": "A title", "text": "A text", "url": "https://x.test/r"}
    assert [part.text for part in result.content if isinstance(part, types.TextContent)] == ["found"]


@pytest.mark.parametrize("version", VERSIONS)
async def test_a_refusal_is_a_tool_error_with_the_rest_problem(version: str) -> None:
    async with served(ProbeTools, callers=CALLERS) as url, connected(url, READER, version) as client:
        result = await client.call_tool("fetch", {"id": "missing"})
    found = problem(result)
    assert (found["slug"], found["status"], found["detail"]) == ("not-found", 404, "No such record.")
    assert found["type"] == "https://baton.firefly.dev/problems/not-found"
    assert isinstance(result.content[0], types.TextContent)
    assert result.content[0].text.startswith("Refused (not-found): Not found. No such record.")


@pytest.mark.parametrize("version", VERSIONS)
async def test_arguments_outside_the_input_schema_answer_validation_with_the_pointer(version: str) -> None:
    async with served(ProbeTools, callers=CALLERS) as url, connected(url, READER, version) as client:
        result = await client.call_tool("fetch", {"id": "fnd_1", "extra": 1})
        missing = await client.call_tool("fetch", {})
    assert problem(result)["slug"] == "validation"
    assert problem(result)["status"] == 422
    assert [error["pointer"] for error in problem(result)["errors"]] == ["/"]
    assert "extra" in problem(result)["errors"][0]["message"]
    assert "'id' is a required property" in problem(missing)["errors"][0]["message"]


async def test_an_answer_that_breaks_the_output_schema_is_never_sent() -> None:
    async with served(ProbeTools, callers=CALLERS) as url, connected(url, READER, MODERN) as client:
        result = await client.call_tool("fetch", {"id": "broken"})
    found = problem(result)
    assert (found["status"], found["slug"]) == (500, "unavailable")
    assert "broken" not in json.dumps(found)


CALL_SESSION_END = {
    "jsonrpc": "2.0",
    "id": 7,
    "method": "tools/call",
    "params": {
        "name": "baton_session_end",
        "arguments": {},
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {"name": "probe", "version": "1"},
            "io.modelcontextprotocol/clientCapabilities": {},
        },
    },
}
MODERN_HEADERS = {**HEADERS, "Mcp-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call"}


async def test_a_tool_call_without_its_scope_is_refused_with_the_step_up_challenge() -> None:
    async with served(ProbeTools, callers=CALLERS) as url:
        async with http(READER, **MODERN_HEADERS, **{"Mcp-Name": "baton_session_end"}) as reader:
            refused = await reader.post(f"{url}/mcp", json=CALL_SESSION_END)
        async with connected(url, CLAIMER, MODERN) as client:
            allowed = await client.call_tool("baton_session_end", {})
    assert refused.status_code == 403
    assert refused.json()["slug"] == "insufficient-scope"
    challenge = refused.headers["www-authenticate"]
    assert 'error="insufficient_scope"' in challenge
    assert 'scope="baton.claims"' in challenge
    assert allowed.structured_content == {"ended": True}


async def test_an_admin_token_is_refused_at_mcp() -> None:
    async with served(ProbeTools, callers=CALLERS) as url, http(ADMIN, **HEADERS) as client:
        response = await client.post(f"{url}/mcp", json=INITIALIZE)
    assert response.status_code == 403
    assert response.json()["slug"] == "forbidden"
    assert response.json()["detail"] == "Admin tokens are not accepted at /mcp."


async def test_a_tool_the_server_does_not_serve_is_a_tool_error() -> None:
    async with served(ProbeTools, callers=CALLERS) as url, connected(url, READER, MODERN) as client:
        result = await client.call_tool("baton_nothing", {})
    assert problem(result)["slug"] == "not-found"


@pytest.mark.parametrize("token", [None, "btn_unknown"])
async def test_without_a_valid_token_mcp_answers_401_with_the_problem(token: str | None) -> None:
    async with served(ProbeTools, callers=CALLERS) as url, http(token, **HEADERS) as client:
        response = await client.post(f"{url}/mcp", json=INITIALIZE)
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["slug"] == "unauthorized"
    challenge = response.headers["www-authenticate"]
    assert challenge.startswith("Bearer ")
    assert 'resource_metadata="http://127.0.0.1:8080/.well-known/oauth-protected-resource/mcp"' in challenge
    assert 'scope="baton.read baton.claims"' in challenge


async def test_a_legacy_protocol_session_is_bound_to_the_token_that_opened_it() -> None:
    async with served(ProbeTools, callers=CALLERS) as url:
        async with http(READER, **HEADERS) as reader:
            opened = await reader.post(f"{url}/mcp", json=INITIALIZE)
            session = opened.headers["mcp-session-id"]
            initialized = await reader.post(
                f"{url}/mcp",
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                headers={"Mcp-Session-Id": session, "Mcp-Protocol-Version": "2025-11-25"},
            )
            listed = await reader.post(
                f"{url}/mcp",
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                headers={"Mcp-Session-Id": session, "Mcp-Protocol-Version": "2025-11-25"},
            )
        async with http(CLAIMER, **HEADERS) as other:
            stolen = await other.post(
                f"{url}/mcp",
                json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
                headers={"Mcp-Session-Id": session, "Mcp-Protocol-Version": "2025-11-25"},
            )
    assert opened.status_code == 200
    assert opened.json()["result"]["protocolVersion"] == "2025-11-25"
    assert initialized.status_code == 202
    assert listed.status_code == 200
    assert len(listed.json()["result"]["tools"]) == 3
    assert stolen.status_code == 404


async def test_a_host_outside_the_allowed_hosts_is_refused() -> None:
    settings = config(mcp={"allowed-hosts": "baton.example.org"})
    async with served(ProbeTools, callers=CALLERS, settings=settings) as url, http(READER, **HEADERS) as client:
        response = await client.post(f"{url}/mcp", json=INITIALIZE)
    assert response.status_code == 421


async def test_a_browser_origin_other_than_the_deployments_is_refused() -> None:
    async with served(ProbeTools, callers=CALLERS) as url:
        async with http(READER, Origin="https://evil.example", **HEADERS) as client:
            foreign = await client.post(f"{url}/mcp", json=INITIALIZE)
        async with http(READER, Origin="http://127.0.0.1:8080", **HEADERS) as client:
            own = await client.post(f"{url}/mcp", json=INITIALIZE)
    assert foreign.status_code == 403
    assert own.status_code == 200


async def test_a_request_body_over_64_kib_is_refused() -> None:
    padded = {**INITIALIZE, "params": {**INITIALIZE["params"], "padding": "x" * 70_000}}
    async with served(ProbeTools, callers=CALLERS) as url, http(READER, **HEADERS) as client:
        response = await client.post(f"{url}/mcp", content=json.dumps(padded))
    assert response.status_code == 413


async def test_sixty_reads_in_a_second_all_answer() -> None:
    async with served(ProbeTools, callers=CALLERS) as url, connected(url, READER, MODERN) as client:
        results = [await client.call_tool("fetch", {"id": f"fnd_{index}"}) for index in range(60)]
    assert [result.is_error for result in results] == [False] * 60


async def test_claims_past_twenty_in_a_second_are_refused_as_tool_errors() -> None:
    """The bucket refills at 20 a second while the calls run, so thirty calls in a burst leave several refused."""
    async with served(ProbeTools, callers=CALLERS) as url, connected(url, CLAIMER, MODERN) as client:
        arguments = {"resource": {"kind": "named", "named": "env:staging"}, "mode": "exclusive"}
        problems = [problem(await client.call_tool("baton_claim", arguments)) for _ in range(30)]
    slugs = [found["slug"] for found in problems]
    assert slugs[:20] == ["not-found"] * 20
    assert set(slugs[20:]) <= {"not-found", "rate-limited"}
    refused = next(found for found in problems if found["slug"] == "rate-limited")
    assert refused["status"] == 429
    assert refused["retry_after"] >= 1


async def test_a_modern_client_discovers_the_server_and_an_unknown_prompt_is_invalid_params() -> None:
    async with served(ProbeTools, callers=CALLERS) as url, connected(url, READER, MODERN) as client:
        assert client.protocol_version == "2026-07-28"
        with pytest.raises(MCPError) as refused:
            await client.get_prompt("baton_nothing", {})
    assert refused.value.code == types.INVALID_PARAMS
