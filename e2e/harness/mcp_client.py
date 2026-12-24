"""The MCP reference client, on the official MCP Python SDK over streamable HTTP, for both protocol versions (R11.6).

- ``2025-11-25``: the ``initialize`` handshake (the SDK's ``mode="legacy"``, which offers 2025-11-25).
- ``2026-07-28``: the per-request envelope, reached through the ``server/discover`` probe, no handshake.

The client sends a bearer token when it has one (a baton token through the header helper, or a Keycloak access token
from a real sign-in), and checks that the negotiated version is the one asked for, so a server that silently falls
back to another version fails the scenario. ``challenge`` reads the 401 and 403 answers of the OAuth flow
(contracts/mcp-auth.md, "Challenges") with a raw HTTP call, because the SDK turns them into exceptions.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Literal

import httpx
import httpx2
import mcp_types
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp_types.version import HANDSHAKE_PROTOCOL_VERSIONS

ProtocolVersion = Literal["2025-11-25", "2026-07-28"]
PROTOCOL_VERSIONS: tuple[ProtocolVersion, ...] = ("2025-11-25", "2026-07-28")
_PARAMETER = re.compile(r'([A-Za-z_][A-Za-z0-9_-]*)="((?:[^"\\]|\\.)*)"')


@dataclass(frozen=True)
class ToolAnswer:
    is_error: bool
    structured: dict[str, Any] | None
    text: str
    meta: dict[str, Any] | None = None  # the result's ``_meta``

    @property
    def problem(self) -> str | None:
        """The problem slug of a tool error (``isError`` with a ``problem`` object, contracts/mcp.md)."""
        problem = (self.structured or {}).get("problem")
        if not isinstance(problem, dict):
            return None
        kind = str(problem.get("type", ""))
        return kind.rsplit("/", 1)[-1] or None


class McpReference:
    def __init__(self, client: Client, received: list[object] | None = None) -> None:
        self.client = client
        self.received: list[object] = received if received is not None else []
        """What the server sent on its own, in order: its notifications and requests, never a call's answer. v1
        pushes nothing over MCP (R10.3), so a scenario can say no message reached the agent between its calls."""

    @property
    def protocol_version(self) -> str:
        return self.client.protocol_version

    async def tools(self) -> list[mcp_types.Tool]:
        listed: list[mcp_types.Tool] = []
        cursor: str | None = None
        while True:
            page = await self.client.list_tools(cursor=cursor)
            listed.extend(page.tools)
            cursor = page.next_cursor
            if not cursor:
                return listed

    async def call(self, name: str, arguments: Mapping[str, Any] | None = None) -> ToolAnswer:
        result = await self.client.call_tool(name, dict(arguments or {}))
        if not isinstance(result, mcp_types.CallToolResult):
            raise AssertionError(f"{name} answered {type(result).__name__}, not a tool result")
        text = "\n".join(part.text for part in result.content if isinstance(part, mcp_types.TextContent))
        structured = result.structured_content if isinstance(result.structured_content, dict) else None
        meta = result.meta if isinstance(result.meta, dict) else None
        return ToolAnswer(bool(result.is_error), structured, text, meta)

    async def read(self, uri: str) -> list[mcp_types.TextResourceContents | mcp_types.BlobResourceContents]:
        result = await self.client.read_resource(uri)
        if not isinstance(result, mcp_types.ReadResourceResult):
            raise AssertionError(f"reading {uri} answered {type(result).__name__}")
        return list(result.contents)


@asynccontextmanager
async def connect(
    url: str, *, version: ProtocolVersion, token: str | None = None, client_name: str | None = None
) -> AsyncIterator[McpReference]:
    """An MCP session at ``url`` (``<origin>/mcp``) speaking exactly ``version``; ``client_name`` is the name the
    client calls itself (``clientInfo.name``), as a chat host names itself "Claude" or "ChatGPT"."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    # 2026-07-28 goes through the server/discover probe ("auto"), not the SDK's version pin: a pin adopts the version
    # without asking the server, while the probe falls back to the handshake when the server does not serve it, and
    # the check below then fails.
    mode = "legacy" if version in HANDSHAKE_PROTOCOL_VERSIONS else "auto"
    negotiated: str | None = None
    received: list[object] = []

    async def record(message: object) -> None:
        if not isinstance(message, Exception):  # a transport fault is the scenario's error, not a message
            received.append(message)

    try:
        async with httpx2.AsyncClient(headers=headers, timeout=30) as http:
            transport = streamable_http_client(url, http_client=http)
            info = mcp_types.Implementation(name=client_name, version="1") if client_name else None
            async with Client(transport, mode=mode, cache=None, client_info=info, message_handler=record) as client:
                negotiated = client.protocol_version
                if negotiated == version:
                    yield McpReference(client, received)
    except BaseExceptionGroup as group:
        # The SDK's task groups wrap whatever the session body raised; a scenario must see the error itself, so
        # that an assertion stays an assertion and FeatureMissingError still marks a slice that is not built.
        leaves = _leaves(group)
        if len(leaves) == 1:
            raise leaves[0] from group
        raise
    if negotiated != version:
        raise AssertionError(f"asked for MCP {version}, the server settled on {negotiated}")


def _leaves(group: BaseExceptionGroup[BaseException]) -> list[BaseException]:
    leaves: list[BaseException] = []
    for error in group.exceptions:
        leaves.extend(_leaves(error) if isinstance(error, BaseExceptionGroup) else [error])
    return leaves


@dataclass(frozen=True)
class Challenge:
    status: int
    scheme: str
    parameters: dict[str, str]
    body: Any


def parse_challenge(header: str) -> tuple[str, dict[str, str]]:
    """``Bearer resource_metadata="…", scope="a b"`` as its scheme and parameters."""
    scheme, _, rest = header.strip().partition(" ")
    return scheme, {name: value.replace('\\"', '"') for name, value in _PARAMETER.findall(rest)}


def challenge(url: str, *, token: str | None = None, version: ProtocolVersion = "2025-11-25") -> Challenge:
    """Send one MCP request without the SDK and read the authorization answer."""
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if version == "2025-11-25":
        message: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": version,
                "capabilities": {},
                "clientInfo": {"name": "baton-e2e", "version": "1"},
            },
        }
    else:
        headers["MCP-Protocol-Version"] = version
        message = {"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {}}
    answer = httpx.post(url, headers=headers, content=json.dumps(message), timeout=15)
    scheme, parameters = parse_challenge(answer.headers.get("www-authenticate", ""))
    try:
        body: Any = answer.json()
    except ValueError:
        body = answer.text
    return Challenge(answer.status_code, scheme, parameters, body)
