"""Which calls count as the person's own chat or Cowork session (ADR 0043 decision 5, ADR 0044 decision 7).

Both facts the eligibility rests on are baton's records: the credential's surface and the resolved session's host
kind. A coding agent on the person's machine that calls itself ``claude-ai`` still holds a local token, so it is
never eligible.
"""

from __future__ import annotations

import dataclasses
import uuid
from pathlib import Path
from typing import Any

import pytest

from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.catalog import Catalog
from baton_server.integration.mcp.tools.chat import own_chat_session
from baton_server.shared.kernel.principal import Scope, Surface
from packages.server.tests.mcp.support import caller

CONTRACTS = Path(__file__).resolve().parents[4] / "contracts"
SESSION = uuid.UUID("0193e1c0-0000-7000-8000-0000000000aa")


class Sessions:
    """The session query's answer for the one session the call resolved to (the bus is the boundary here)."""

    def __init__(self, host_kind: str) -> None:
        self.host_kind = host_kind
        self.asked: list[Any] = []

    async def ask(self, query: Any) -> dict[str, Any]:
        self.asked.append(query)
        return {"id": "ses_x", "host_kind": self.host_kind}


OAUTH = "oauth"
HEADER_CONNECTOR = "connector"


def call_from(surface: Surface, token_kind: str = OAUTH) -> ToolCall:
    spec = Catalog.load(CONTRACTS).tool("baton_step_approve")
    assert spec is not None
    principal = dataclasses.replace(caller(Scope.INBOX), surface=surface, token_kind=token_kind)
    return ToolCall(spec, principal, {"request": "req_x", "approve": True})


@pytest.mark.parametrize(
    ("surface", "host_kind", "eligible"),
    [
        (Surface.CLAUDE_CONNECTORS, "mcp:claude-ai", True),
        (Surface.CLAUDE_CONNECTORS, "mcp:claude-desktop", True),
        (Surface.CHATGPT_APP, "mcp:chatgpt", True),
        (Surface.CLAUDE_CONNECTORS, "mcp:claude-code", False),
        (Surface.CLAUDE_CONNECTORS, "claude-code", False),
        (Surface.LOCAL, "mcp:claude-ai", False),
        (Surface.API_TOKENS, "mcp:chatgpt", False),
    ],
)
@pytest.mark.asyncio
async def test_only_a_chat_connectors_chat_session_is_the_persons_own(
    surface: Surface, host_kind: str, eligible: bool
) -> None:
    assert await own_chat_session(Sessions(host_kind), call_from(surface), SESSION) is eligible  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_a_header_connector_credential_is_never_the_persons_own_chat() -> None:
    """A header connector credential (D45) lives in a client's configuration, where a local agent can read it."""
    pasted = call_from(Surface.CLAUDE_CONNECTORS, token_kind=HEADER_CONNECTOR)
    assert not await own_chat_session(Sessions("mcp:claude-ai"), pasted, SESSION)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_a_local_token_is_refused_without_reading_the_session() -> None:
    sessions = Sessions("mcp:claude-ai")
    assert not await own_chat_session(sessions, call_from(Surface.LOCAL), SESSION)  # type: ignore[arg-type]
    assert sessions.asked == []
