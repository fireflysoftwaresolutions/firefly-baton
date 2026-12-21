"""Whether a call comes from the person's own chat or Cowork session (ADR 0043 decision 5, ADR 0044 decision 7).

The destructive tools that give a person's answer or change another person's work (``baton_step_approve``,
``baton_take_answer``, ``baton_assign``, ``baton_distribute_apply``) count as the person's own only from their chat
or Cowork session, where the host asks the person to confirm the call. Two facts must hold, both of them baton's own
records rather than anything the client says about itself:

- the caller's credential is an OAuth grant to a chat connector (``Surface.CLAUDE_CONNECTORS`` or
  ``Surface.CHATGPT_APP``, token kind ``oauth``): the vendor holds that token, so a coding agent on the person's
  machine never has it. A header connector credential (D45) is pasted into a client's configuration and can sit in
  a file a local agent reads, so it never counts;
- the session the call acts in (already resolved to one of the caller's own sessions) runs on a chat host:
  claude.ai, Claude Desktop or ChatGPT, never Claude Code, Codex, an IDE or an SDK.

The answer is passed to the handler, which raises 409 ``session-not-eligible`` when it is false.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any, cast

from baton_server.execution.application.commands import GetSession
from baton_server.identity.application.connectors import TOKEN_KIND as OAUTH_TOKEN_KIND
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.tools.kit import ToolKit
from baton_server.shared.kernel.principal import Surface

CHAT_SURFACES = frozenset({Surface.CLAUDE_CONNECTORS, Surface.CHATGPT_APP})
CHAT_HOSTS = frozenset({"mcp:claude-ai", "mcp:claude-desktop", "mcp:chatgpt"})


async def own_chat_session(kit: ToolKit, call: ToolCall, session_id: uuid.UUID) -> bool:
    """True when ``session_id`` (one of the caller's) is a chat or Cowork session reached through a chat connector."""
    if call.principal.surface not in CHAT_SURFACES or call.principal.token_kind != OAUTH_TOKEN_KIND:
        return False
    session = cast("Mapping[str, Any]", await kit.ask(GetSession(call.principal, session_id)))
    return str(session.get("host_kind") or "") in CHAT_HOSTS
