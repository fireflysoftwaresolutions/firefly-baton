"""The MCP reference client speaks each protocol version over real streamable HTTP and reads OAuth challenges.

Its counterpart is the official SDK's own server behind a small resource-server gate, so the client is proven against
an independent implementation of both versions before baton's server exists.
"""

from __future__ import annotations

import secrets
from collections.abc import Awaitable, Callable, Iterator, MutableMapping
from typing import Any

import pytest
from mcp.server.mcpserver import MCPServer

from e2e.harness.errors import FeatureMissingError
from e2e.harness.mcp_client import PROTOCOL_VERSIONS, ProtocolVersion, challenge, connect, parse_challenge
from e2e.harness.tests.servers import asgi_server

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]
TOKEN = f"btn_ses_{secrets.token_hex(8)}"
METADATA = "http://127.0.0.1/.well-known/oauth-protected-resource/mcp"


def reference_server(*, handshake_only: bool = False) -> Any:
    server = MCPServer("reference")

    @server.tool(title="Check paths", structured_output=True)
    def baton_check(path: str) -> dict[str, Any]:
        return {"path": path, "decision": "deny", "holder": "Ana"}

    app = server.streamable_http_app()

    async def gate(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            if handshake_only and headers.get(b"mcp-protocol-version") == b"2026-07-28":
                await send({"type": "http.response.start", "status": 400, "headers": []})
                await send({"type": "http.response.body", "body": b""})
                return
            if headers.get(b"authorization") != f"Bearer {TOKEN}".encode():
                challenge_header = f'Bearer resource_metadata="{METADATA}", scope="baton.read baton.claims"'
                await send(
                    {
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [(b"www-authenticate", challenge_header.encode())],
                    }
                )
                await send({"type": "http.response.body", "body": b""})
                return
        await app(scope, receive, send)

    return gate


@pytest.fixture(scope="module")
def url() -> Iterator[str]:
    with asgi_server(reference_server()) as port:
        yield f"http://127.0.0.1:{port}/mcp"


@pytest.mark.parametrize("version", PROTOCOL_VERSIONS)
async def test_settles_on_the_version_it_asked_for(url: str, version: ProtocolVersion) -> None:
    async with connect(url, version=version, token=TOKEN) as client:
        assert client.protocol_version == version


@pytest.mark.parametrize("version", PROTOCOL_VERSIONS)
async def test_lists_tools_and_reads_structured_answers(url: str, version: ProtocolVersion) -> None:
    async with connect(url, version=version, token=TOKEN) as client:
        names = [tool.name for tool in await client.tools()]
        answer = await client.call("baton_check", {"path": "src/a.py"})
    assert (names, answer.is_error, answer.structured) == (
        ["baton_check"],
        False,
        {"path": "src/a.py", "decision": "deny", "holder": "Ana"},
    )


async def test_refuses_a_server_that_only_offers_the_handshake_for_2026_07_28() -> None:
    with asgi_server(reference_server(handshake_only=True)) as port, pytest.raises(AssertionError, match="2025-11-25"):
        async with connect(f"http://127.0.0.1:{port}/mcp", version="2026-07-28", token=TOKEN):
            pass


async def test_an_error_inside_a_session_reaches_the_scenario_as_itself(url: str) -> None:
    """A scenario's FeatureMissingError must not arrive wrapped, or its waits_for marker would not recognize it."""
    with pytest.raises(FeatureMissingError, match="baton_board"):
        async with connect(url, version="2025-11-25", token=TOKEN):
            raise FeatureMissingError("baton_board is not served yet")


def test_reads_the_challenge_of_a_call_without_a_token(url: str) -> None:
    answer = challenge(url)
    assert (answer.status, answer.scheme, answer.parameters) == (
        401,
        "Bearer",
        {"resource_metadata": METADATA, "scope": "baton.read baton.claims"},
    )


def test_parses_an_insufficient_scope_challenge_with_escaped_quotes() -> None:
    scheme, parameters = parse_challenge('Bearer error="insufficient_scope", scope="baton.claims", realm="a \\"b\\""')
    assert (scheme, parameters) == (
        "Bearer",
        {"error": "insufficient_scope", "scope": "baton.claims", "realm": 'a "b"'},
    )
