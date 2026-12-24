"""The surface a host kind runs on, by the names of R38 and R12.1, shown beside an agent in every record (R46.5).

Shared because a session names its surface (execution) and so does a write made without one, such as a plan a person
saves from a chat connector (identity's attribution, R26.12).
"""

from __future__ import annotations

from typing import Final

_SURFACES: Final = {
    "claude-code": "Claude Code",
    "codex": "Codex",
    "claude-agent-sdk": "Claude Agent SDK",
    "openai-agents-sdk": "OpenAI Agents SDK",
    "direct": "API",
}
_MCP_SURFACES: Final = {
    "claude-ai": "claude.ai",  # claude.ai and Claude Desktop sign in through the same Claude connector (D791)
    "claude-desktop": "Claude Desktop",
    "chatgpt": "ChatGPT",
    "vscode": "VS Code",
    "claude-code": "Claude Code",
    "codex": "Codex",
}


def surface_of(host_kind: str) -> str:
    """The surface a host kind runs on, by the names of R38 and R12.1, shown beside the agent (R46.5)."""
    if host_kind.startswith("mcp:"):
        return _MCP_SURFACES.get(host_kind.removeprefix("mcp:"), "MCP client")
    return _SURFACES.get(host_kind, "Other")
