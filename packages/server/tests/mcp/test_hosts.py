"""Which host a client is (contracts/mcp-auth.md: the agent ``mcp:<host>``; docs/security/controls.md C-AI-10).

A chat host is recognized only by the exact name its client sends (``clientInfo.name``): claude.ai and Claude Desktop
through the Claude connector, and ChatGPT. Any other name, however much it looks like one, is a coding host or
``other``, so a coding agent or an SDK never gets a chat session's host, and never the chat profile by its name.
"""

from __future__ import annotations

import pytest

from baton_server.integration.mcp.profiles import ToolProfile, profile_of
from baton_server.integration.mcp.tools.sessions import host_of
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.mcp.support import caller


@pytest.mark.parametrize(
    ("client", "host"),
    [
        ("claude-ai", "claude-ai"),
        ("claude.ai", "claude-ai"),
        ("Claude", "claude-ai"),
        ("Claude Desktop", "claude-ai"),
        ("  CLAUDE-AI ", "claude-ai"),
        ("ChatGPT", "chatgpt"),
        ("openai-mcp", "chatgpt"),
        ("OpenAI", "chatgpt"),
    ],
)
def test_a_chat_host_is_recognized_by_the_exact_name_its_client_sends(client: str, host: str) -> None:
    assert host_of(client) == host


@pytest.mark.parametrize(
    ("client", "host"),
    [
        ("Claude Code", "claude-code"),
        ("claude-code", "claude-code"),
        ("Claude Code (VS Code)", "claude-code"),
        ("codex-mcp-client", "codex"),
        ("Visual Studio Code", "vscode"),
        ("claude-agent-sdk", "other"),
        ("claude-code-sdk", "claude-code"),
        ("my-claude-bot", "other"),
        ("my-research-agent", "other"),
        ("", "other"),
        (None, "other"),
    ],
)
def test_every_other_client_is_its_coding_host_or_other(client: str | None, host: str) -> None:
    assert host_of(client) == host


@pytest.mark.parametrize(
    "client",
    [
        "claude-ai-proxy",
        "not-claude.ai",
        "claude desktop helper",
        "chatgpt-bridge",
        "openai-agents",
        "\u0441laude-ai",  # a Cyrillic es where the c should be
        "claude-ai\u200b",  # a zero-width space after the name
        "claude-ai\nchatgpt",
        "claude" * 100,
    ],
)
def test_a_name_that_only_looks_like_a_chat_hosts_is_never_one(client: str) -> None:
    assert host_of(client) not in {"claude-ai", "chatgpt"}
    assert profile_of(client, caller(Scope.READ), full=False) is ToolProfile.ALL
