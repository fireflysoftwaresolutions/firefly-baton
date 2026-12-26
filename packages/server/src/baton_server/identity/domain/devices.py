"""Devices and agents (R1.3, R38.6, R46.1, ADR 0017, ADR 0022). Cloud devices of a runner identity are the next
release (ADR 0041); v1 creates local and connector devices, and each member's cloud device per host, which a cloud
session started on the member's connector token runs on (R38.8, D30)."""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from pyfly.domain import AggregateRoot

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.attribution import agent_name
from baton_server.shared.kernel.errors import Conflict, Forbidden, ValidationFailed
from baton_server.shared.kernel.events import EntryDraft

_HOST_KIND = re.compile(
    r"^(claude-code|codex|claude-agent-sdk|openai-agents-sdk|direct|unknown|mcp:[A-Za-z0-9._:-]{1,120})$"
)
CONNECTOR_HOSTS = ("claude-ai", "claude-desktop", "chatgpt", "claude-code", "codex", "vscode", "other")
CONNECTOR_APPS = {"claude-ai": "Claude", "claude-desktop": "Claude", "chatgpt": "ChatGPT"}
"""A connector device's name by its host: the app people connected, in its product spelling (D780); any other host
is a "Chat connector"."""
CLOUD_RUNNERS = {"claude-code": ("claude-code-web", "Claude Code on the web"), "codex": ("codex-cloud", "Codex cloud")}
"""A cloud device's runner platform and the vendor's name for its cloud, by the host that runs there; any other host
runs on the platform ``other``, named by its product."""
_CAPABILITY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
MAX_AGENT_TAGS = 20


class DeviceKind(StrEnum):
    LOCAL = "local"
    CLOUD = "cloud"
    CONNECTOR = "connector"


class DeviceStatus(StrEnum):
    ACTIVE = "active"
    LOST = "lost"
    REVOKED = "revoked"


class ConnectorAuth(StrEnum):
    """How a connector device authenticates (D45): an OAuth client, or a header token issued in the console."""

    OAUTH = "oauth"
    HEADER_TOKEN = "header_token"  # noqa: S105 - a kind of authentication, not a secret


@dataclass(slots=True, eq=False)
class Device(AggregateRoot[uuid.UUID]):
    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored device has its id
    kind: DeviceKind
    name: str
    created_at: dt.datetime
    member_id: uuid.UUID | None = None
    service_account_id: uuid.UUID | None = None
    platform: str | None = None
    os_version: str | None = None
    install_id_hash: bytes | None = None
    mcp_client_id: str | None = None
    connector_auth: ConnectorAuth | None = None
    connector_host: str | None = None
    runner_platform: str | None = None
    runner_environment_id: uuid.UUID | None = None
    status: DeviceStatus = DeviceStatus.ACTIVE
    last_seen_at: dt.datetime | None = None
    revoked_at: dt.datetime | None = None
    version: int = 1

    @classmethod
    def register_local(
        cls,
        *,
        org_id: uuid.UUID,
        device_id: uuid.UUID,
        member_id: uuid.UUID,
        name: str,
        platform: str,
        os_version: str | None,
        install_id_hash: bytes,
        now: dt.datetime,
    ) -> tuple[Device, list[EntryDraft]]:
        device = cls(
            org_id=org_id,
            id=device_id,
            kind=DeviceKind.LOCAL,
            name=_device_name(name),
            created_at=now,
            member_id=member_id,
            platform=platform,
            os_version=os_version,
            install_id_hash=install_id_hash,
            last_seen_at=now,
        )
        return device, [device.registered_event(reused=False)]

    @classmethod
    def register_connector(
        cls,
        *,
        org_id: uuid.UUID,
        device_id: uuid.UUID,
        member_id: uuid.UUID,
        host: str,
        now: dt.datetime,
        client_id: str | None = None,
        name: str | None = None,
    ) -> tuple[Device, list[EntryDraft]]:
        """A connector device: an OAuth client's (``client_id`` set) or a console header token's (none, D45), named
        by the app people connected (``CONNECTOR_APPS``) unless the person typed a name."""
        if host not in CONNECTOR_HOSTS:
            host = "other"
        auth = ConnectorAuth.OAUTH if client_id is not None else ConnectorAuth.HEADER_TOKEN
        device = cls(
            org_id=org_id,
            id=device_id,
            kind=DeviceKind.CONNECTOR,
            name=_device_name(name) if name is not None else CONNECTOR_APPS.get(host, "Chat connector"),
            created_at=now,
            member_id=member_id,
            platform="connector",
            mcp_client_id=client_id[:200] if client_id is not None else None,
            connector_auth=auth,
            connector_host=host,
            last_seen_at=now,
        )
        return device, [device.registered_event(reused=False)]

    @classmethod
    def register_cloud(
        cls, *, org_id: uuid.UUID, device_id: uuid.UUID, member_id: uuid.UUID, host_kind: str, now: dt.datetime
    ) -> tuple[Device, list[EntryDraft]]:
        """The member's cloud device of a host (R38.8): where the member's cloud sessions of that host run, named as
        the vendor names its cloud, "cloud · Claude Code on the web"."""
        runner, cloud = CLOUD_RUNNERS.get(host_kind, ("other", agent_name(host_kind, None)))
        device = cls(
            org_id=org_id,
            id=device_id,
            kind=DeviceKind.CLOUD,
            name=_device_name(f"cloud · {cloud}"),
            created_at=now,
            member_id=member_id,
            platform="cloud",
            runner_platform=runner,
            last_seen_at=now,
        )
        return device, [device.registered_event(reused=False)]

    def registered_event(self, *, reused: bool) -> EntryDraft:
        return EntryDraft(
            "device.registered",
            "device",
            self.id,
            {"kind": self.kind.value, "platform": self.platform, "reused": reused},
        )

    @property
    def active(self) -> bool:
        return self.status is DeviceStatus.ACTIVE

    def require_active(self) -> None:
        if not self.active:
            raise Forbidden("The device was revoked.", slug=ProblemType.DEVICE_REVOKED)

    def rename(self, name: str) -> list[EntryDraft]:
        new_name = _device_name(name)
        if new_name == self.name:
            return []
        self.name = new_name
        self.version += 1
        return [EntryDraft("device.renamed", "device", self.id, {})]

    def require_revocable(self) -> None:
        """A second revocation answers 409 ``device-revoked`` before anything ends."""
        if not self.active:
            raise Conflict(ProblemType.DEVICE_REVOKED, "The device is already revoked.")

    def revoke(
        self, *, now: dt.datetime, lost: bool, tokens_revoked: int, sessions_ended: int, claims_released: int = 0
    ) -> list[EntryDraft]:
        """A lost or revoked device never validates again (overview, Device invariants)."""
        self.require_revocable()
        self.status = DeviceStatus.LOST if lost else DeviceStatus.REVOKED
        self.revoked_at = now
        self.version += 1
        return [
            EntryDraft(
                "device.revoked",
                "device",
                self.id,
                {
                    "reason": "lost" if lost else "revoked",
                    "tokens_revoked": tokens_revoked,
                    "sessions_ended": sessions_ended,
                    "claims_released": claims_released,
                },
            )
        ]


def _device_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not 1 <= len(cleaned) <= 80:
        raise ValidationFailed("A device name is 1 to 80 characters.", errors=[("/name", "length")])
    return cleaned


@dataclass(slots=True, eq=False)
class Agent(AggregateRoot[uuid.UUID]):
    """One host acting for one member (or service account) on one device or connector (R46.9, D528), with the
    capabilities and surfaces its member declares (R46.1). baton finds it by its member or service account, its host
    kind and its device, never by its label, which only names it: a new label renames the agent. ``device_id`` is
    None only for an agent that runs on no device (the console's direct agent, an integrating system's)."""

    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored agent has its id
    host_kind: str
    label: str
    created_at: dt.datetime
    member_id: uuid.UUID | None = None
    service_account_id: uuid.UUID | None = None
    device_id: uuid.UUID | None = None
    capabilities: tuple[str, ...] = ()
    surfaces: tuple[str, ...] = ()
    version: int = 1
    capacity: int = 3

    @classmethod
    def register(
        cls,
        *,
        org_id: uuid.UUID,
        agent_id: uuid.UUID,
        host_kind: str,
        label: str,
        now: dt.datetime,
        member_id: uuid.UUID | None = None,
        service_account_id: uuid.UUID | None = None,
        device_id: uuid.UUID | None = None,
    ) -> tuple[Agent, list[EntryDraft]]:
        validate_host_kind(host_kind)
        if (member_id is None) == (service_account_id is None):
            raise ValueError("an agent acts for one member or one service account")
        agent = cls(
            org_id=org_id,
            id=agent_id,
            host_kind=host_kind,
            label=_agent_label(label),
            created_at=now,
            member_id=member_id,
            service_account_id=service_account_id,
            device_id=device_id,
        )
        return agent, [
            EntryDraft("agent.registered", "agent", agent_id, {"host_kind": host_kind, "label": agent.label})
        ]

    def set_capacity(self, capacity: int) -> list[EntryDraft]:
        """Its own capacity, counted inside its person's (1 to 20, R46.8, H4): ``agent.capacity_changed``. Only its
        person sets it (F11): the caller refuses a token an agent holds."""
        if isinstance(capacity, bool) or not 1 <= capacity <= 20:
            raise ValidationFailed("capacity is 1 to 20.", errors=[("/capacity", "range")])
        if capacity == self.capacity:
            return []
        self.capacity = capacity
        self.version += 1
        return [EntryDraft("agent.capacity_changed", "agent", self.id, {"capacity": capacity})]

    def relabel(self, label: str) -> list[EntryDraft]:
        new_label = _agent_label(label)
        if new_label == self.label:
            return []
        self.label = new_label
        self.version += 1
        return [EntryDraft("agent.relabeled", "agent", self.id, {"label": new_label})]

    def describe(
        self, *, capabilities: Sequence[str] | None = None, surfaces: Sequence[str] | None = None
    ) -> list[EntryDraft]:
        """Set what the agent can do and where it runs (R46.1); both kept sorted, at most 20 each."""
        new_capabilities = self.capabilities if capabilities is None else _tags(capabilities, "/capabilities")
        new_surfaces = self.surfaces if surfaces is None else _tags(surfaces, "/surfaces")
        for capability in new_capabilities:
            if not _CAPABILITY.match(capability):
                raise ValidationFailed("A capability is a lowercase word.", errors=[("/capabilities", capability)])
        for surface in new_surfaces:
            if not 1 <= len(surface) <= 60:
                raise ValidationFailed("A surface is 1 to 60 characters.", errors=[("/surfaces", "length")])
        if new_capabilities == self.capabilities and new_surfaces == self.surfaces:
            return []
        self.capabilities, self.surfaces = new_capabilities, new_surfaces
        self.version += 1
        return [
            EntryDraft(
                "agent.capabilities_changed",
                "agent",
                self.id,
                {"capabilities": list(new_capabilities), "surfaces": list(new_surfaces)},
            )
        ]


def _tags(values: Sequence[str], pointer: str) -> tuple[str, ...]:
    unique = tuple(sorted(set(values)))
    if len(unique) != len(values) or len(unique) > MAX_AGENT_TAGS:
        raise ValidationFailed("At most 20 different values.", errors=[(pointer, "duplicate or too many")])
    return unique


def validate_host_kind(host_kind: str) -> str:
    if not _HOST_KIND.match(host_kind):
        raise ValidationFailed("Unknown host kind.", errors=[("/host_kind", "unknown")])
    return host_kind


def _agent_label(label: str) -> str:
    cleaned = " ".join(label.split())
    if len(cleaned) > 80:
        raise ValidationFailed("An agent label is at most 80 characters.", errors=[("/label", "length")])
    return cleaned
