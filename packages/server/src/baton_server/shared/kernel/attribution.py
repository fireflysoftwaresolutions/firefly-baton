"""Attribution: member → agent → device → session (R1.2), carried by every journal entry and record."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from enum import StrEnum


class TrustLevel(StrEnum):
    """How a fact reached baton (contracts/events.md, "Trust levels")."""

    SYSTEM = "system"
    DEVICE_HOOK = "device_hook"
    GIT_HOOK = "git_hook"
    DEVICE_CLI = "device_cli"
    CONSOLE = "console"
    MCP_DEVICE = "mcp_device"
    MCP_CONNECTOR = "mcp_connector"
    CLOUD_RUNNER = "cloud_runner"
    CLOUD_REPORTED = "cloud_reported"
    SERVICE = "service"
    REPLAYED = "replayed"
    IMPORTED = "imported"
    DEVICE_WATCH = "device_watch"
    """baton watch on a registered device: the file change is observed, its actor is the signal's inference
    (ADR 0039)."""

    @property
    def observed(self) -> bool:
        """True for sources the views show as observed (R33.5); the rest are reported."""
        return self in _OBSERVED


_OBSERVED = frozenset(
    {
        TrustLevel.SYSTEM,
        TrustLevel.DEVICE_HOOK,
        TrustLevel.GIT_HOOK,
        TrustLevel.DEVICE_CLI,
        TrustLevel.CONSOLE,
        TrustLevel.CLOUD_RUNNER,
        TrustLevel.DEVICE_WATCH,
    }
)


class DeviceLabel(StrEnum):
    """Set when there is no device record (events.md)."""

    WEB_CONSOLE = "web_console"
    CONNECTOR = "connector"
    CLOUD = "cloud"
    RUNNER = "runner"


def _uuid(value: uuid.UUID | None) -> str | None:
    return str(value) if value is not None else None


@dataclass(frozen=True, slots=True)
class Attribution:
    org_id: uuid.UUID
    trust: TrustLevel
    member_id: uuid.UUID | None = None
    agent_id: uuid.UUID | None = None
    device_id: uuid.UUID | None = None
    device_label: DeviceLabel | None = None
    session_id: uuid.UUID | None = None
    lane_id: uuid.UUID | None = None
    service_account_id: uuid.UUID | None = None
    on_behalf_of: uuid.UUID | None = None
    activity_id: uuid.UUID | None = None
    item_id: uuid.UUID | None = None

    @classmethod
    def system(cls, org_id: uuid.UUID) -> Attribution:
        """baton's own decision or timer (a grant from the queue, an expiry, the sweeper)."""
        return cls(org_id=org_id, trust=TrustLevel.SYSTEM)

    def with_trust(self, trust: TrustLevel) -> Attribution:
        return replace(self, trust=trust)

    def with_context(self, *, activity_id: uuid.UUID | None = None, item_id: uuid.UUID | None = None) -> Attribution:
        return replace(self, activity_id=activity_id or self.activity_id, item_id=item_id or self.item_id)

    def canonical(self) -> dict[str, str | None]:
        """The ``attribution`` object of a journal entry's canonical content (ids only, never names)."""
        return {
            "member": _uuid(self.member_id),
            "agent": _uuid(self.agent_id),
            "device": _uuid(self.device_id),
            "device_label": self.device_label.value if self.device_label is not None else None,
            "session": _uuid(self.session_id),
            "lane": _uuid(self.lane_id),
            "service_account": _uuid(self.service_account_id),
            "on_behalf_of": _uuid(self.on_behalf_of),
            "activity": _uuid(self.activity_id),
            "item": _uuid(self.item_id),
        }


PRODUCT_NAMES = {
    "claude-code": "Claude Code",
    "codex": "Codex",
    "claude-agent-sdk": "Claude Agent SDK",
    "openai-agents-sdk": "OpenAI Agents SDK",
    "mcp:claude-ai": "Claude",
    "mcp:claude-desktop": "Claude Desktop",
    "mcp:chatgpt": "ChatGPT",
    "mcp:claude-code": "Claude Code",
    "mcp:codex": "Codex",
    "mcp:vscode": "VS Code",
}
"""The product an agent runs in, by its host kind, as people know it (R46.5, D963)."""


def agent_name(host_kind: str | None, label: str | None) -> str:
    """The name people know an agent by: its label, else its host's product name ("claude-code" reads "Claude Code"),
    else its host kind as it is. Whoever places it in a text cleans it there."""
    if label:
        return label
    if not host_kind:
        return "an agent"
    return PRODUCT_NAMES.get(host_kind, host_kind)
