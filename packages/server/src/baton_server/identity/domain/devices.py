"""Devices and agents (R1.3, R38.6, ADR 0017, ADR 0022)."""

from __future__ import annotations

import datetime as dt
import re
import uuid
from dataclasses import dataclass
from enum import StrEnum

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import Conflict, Forbidden, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent

_HOST_KIND = re.compile(
    r"^(claude-code|codex|claude-agent-sdk|openai-agents-sdk|direct|unknown|mcp:[A-Za-z0-9._:-]{1,120})$"
)
CONNECTOR_HOSTS = ("claude-ai", "claude-desktop", "chatgpt", "claude-code", "codex", "vscode", "other")


class DeviceKind(StrEnum):
    LOCAL = "local"
    CLOUD = "cloud"
    CONNECTOR = "connector"


class DeviceStatus(StrEnum):
    ACTIVE = "active"
    LOST = "lost"
    REVOKED = "revoked"


@dataclass(slots=True)
class Device:
    org_id: uuid.UUID
    id: uuid.UUID
    kind: DeviceKind
    name: str
    created_at: dt.datetime
    member_id: uuid.UUID | None = None
    service_account_id: uuid.UUID | None = None
    platform: str | None = None
    os_version: str | None = None
    install_id_hash: bytes | None = None
    mcp_client_id: str | None = None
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
    ) -> tuple[Device, list[DomainEvent]]:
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
        client_id: str,
        host: str,
        now: dt.datetime,
        name: str | None = None,
    ) -> tuple[Device, list[DomainEvent]]:
        if host not in CONNECTOR_HOSTS:
            host = "other"
        device = cls(
            org_id=org_id,
            id=device_id,
            kind=DeviceKind.CONNECTOR,
            name=_device_name(name) if name is not None else f"{host} connector",
            created_at=now,
            member_id=member_id,
            platform="connector",
            mcp_client_id=client_id[:200],
            connector_host=host,
            last_seen_at=now,
        )
        return device, [device.registered_event(reused=False)]

    @classmethod
    def register_cloud(
        cls,
        *,
        org_id: uuid.UUID,
        device_id: uuid.UUID,
        member_id: uuid.UUID,
        environment_id: uuid.UUID,
        environment_name: str,
        runner_platform: str,
        now: dt.datetime,
    ) -> tuple[Device, list[DomainEvent]]:
        device = cls(
            org_id=org_id,
            id=device_id,
            kind=DeviceKind.CLOUD,
            name=_device_name(environment_name),
            created_at=now,
            member_id=member_id,
            platform="cloud",
            runner_platform=runner_platform,
            runner_environment_id=environment_id,
            last_seen_at=now,
        )
        return device, [device.registered_event(reused=False)]

    def registered_event(self, *, reused: bool) -> DomainEvent:
        return DomainEvent(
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

    def rename(self, name: str) -> list[DomainEvent]:
        new_name = _device_name(name)
        if new_name == self.name:
            return []
        self.name = new_name
        self.version += 1
        return [DomainEvent("device.renamed", "device", self.id, {})]

    def revoke(self, *, now: dt.datetime, lost: bool, tokens_revoked: int, sessions_ended: int) -> list[DomainEvent]:
        """A lost or revoked device never validates again (overview, Device invariants)."""
        if not self.active:
            raise Conflict(ProblemType.DEVICE_REVOKED, "The device is already revoked.")
        self.status = DeviceStatus.LOST if lost else DeviceStatus.REVOKED
        self.revoked_at = now
        self.version += 1
        return [
            DomainEvent(
                "device.revoked",
                "device",
                self.id,
                {
                    "reason": "lost" if lost else "revoked",
                    "tokens_revoked": tokens_revoked,
                    "sessions_ended": sessions_ended,
                },
            )
        ]


def _device_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not 1 <= len(cleaned) <= 80:
        raise ValidationFailed("A device name is 1 to 80 characters.", errors=[("/name", "length")])
    return cleaned


@dataclass(slots=True)
class Agent:
    """An AI identity acting for one member (or service account), unique per host kind and label (R1.3)."""

    org_id: uuid.UUID
    id: uuid.UUID
    host_kind: str
    label: str
    created_at: dt.datetime
    member_id: uuid.UUID | None = None
    service_account_id: uuid.UUID | None = None
    version: int = 1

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
    ) -> tuple[Agent, list[DomainEvent]]:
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
        )
        return agent, [
            DomainEvent("agent.registered", "agent", agent_id, {"host_kind": host_kind, "label": agent.label})
        ]

    def relabel(self, label: str) -> list[DomainEvent]:
        new_label = _agent_label(label)
        if new_label == self.label:
            return []
        self.label = new_label
        self.version += 1
        return [DomainEvent("agent.relabeled", "agent", self.id, {"label": new_label})]


def validate_host_kind(host_kind: str) -> str:
    if not _HOST_KIND.match(host_kind):
        raise ValidationFailed("Unknown host kind.", errors=[("/host_kind", "unknown")])
    return host_kind


def _agent_label(label: str) -> str:
    cleaned = " ".join(label.split())
    if len(cleaned) > 80:
        raise ValidationFailed("An agent label is at most 80 characters.", errors=[("/label", "length")])
    return cleaned
