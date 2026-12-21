"""The contract's references to people and what acts for them (openapi ``MemberRef``, ``AgentRef``, ``DeviceRef``,
``Attribution``), for every context's answers.

``References`` holds what one answer names, loaded with one repository call per kind, so a page of 500 rows costs
four queries, not one per row. Bodies are plain JSON with TypeIDs. A member who left, was erased or merged into
another member is ``former``; an erased member's name is the pseudonym the erasure wrote.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.identity.domain.accounts import ServiceAccount
from baton_server.identity.domain.devices import Agent, Device
from baton_server.identity.domain.organization import Member
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel

type Body = dict[str, Any]

_LABEL_NAMES = {
    DeviceLabel.WEB_CONSOLE: "Web console",
    DeviceLabel.CONNECTOR: "Connector",
    DeviceLabel.CLOUD: "Cloud",
    DeviceLabel.RUNNER: "Cloud runner",
}
_LABEL_KINDS = {
    DeviceLabel.WEB_CONSOLE: "web_console",
    DeviceLabel.CONNECTOR: "connector",
    DeviceLabel.CLOUD: "cloud",
    DeviceLabel.RUNNER: "cloud",
}


def member_ref(member: Member) -> Body:
    return {"id": encode("mbr", member.id), "display_name": member.display_name, "former": member.former}


def agent_ref(agent: Agent) -> Body:
    return {"id": encode("agt", agent.id), "host_kind": agent.host_kind, "label": agent.label}


def device_ref(device: Device) -> Body:
    return {"id": encode("dev", device.id), "name": device.name, "kind": device.kind.value, "platform": device.platform}


def service_account_ref(account: ServiceAccount) -> Body:
    return {"id": encode("sva", account.id), "name": account.name}


@dataclass(frozen=True, slots=True)
class References:
    members: Mapping[uuid.UUID, Member] = field(default_factory=dict[uuid.UUID, Member])
    agents: Mapping[uuid.UUID, Agent] = field(default_factory=dict[uuid.UUID, Agent])
    devices: Mapping[uuid.UUID, Device] = field(default_factory=dict[uuid.UUID, Device])
    service_accounts: Mapping[uuid.UUID, ServiceAccount] = field(default_factory=dict[uuid.UUID, ServiceAccount])

    def member(self, member_id: uuid.UUID | None) -> Body | None:
        found = self.members.get(member_id) if member_id is not None else None
        return member_ref(found) if found is not None else None

    def agent(self, agent_id: uuid.UUID | None) -> Body | None:
        found = self.agents.get(agent_id) if agent_id is not None else None
        return agent_ref(found) if found is not None else None

    def device(self, device_id: uuid.UUID | None) -> Body | None:
        found = self.devices.get(device_id) if device_id is not None else None
        return device_ref(found) if found is not None else None

    def service_account(self, service_account_id: uuid.UUID | None) -> Body | None:
        found = self.service_accounts.get(service_account_id) if service_account_id is not None else None
        return service_account_ref(found) if found is not None else None

    def attribution_body(
        self, attribution: Attribution, *, at: dt.datetime, session: Body | None = None, lane: Body | None = None
    ) -> Body:
        """The contract's ``Attribution``. A fact with a device label but no device record (the console, a header
        connector) names the label as a ``DeviceRef`` without an id."""
        device = self.device(attribution.device_id)
        if device is None and attribution.device_label is not None:
            label = attribution.device_label
            device = {"id": None, "name": _LABEL_NAMES[label], "kind": _LABEL_KINDS[label], "platform": None}
        return {
            "member": self.member(attribution.member_id),
            "agent": self.agent(attribution.agent_id),
            "device": device,
            "session": session,
            "lane": lane,
            "service_account": self.service_account(attribution.service_account_id),
            "on_behalf_of": self.member(attribution.on_behalf_of),
            "trust": attribution.trust.value,
            "at": format_time(at),
        }
