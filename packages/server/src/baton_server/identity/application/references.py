"""The contract's references to people and what acts for them (openapi ``MemberRef``, ``AgentRef``, ``DeviceRef``,
``Attribution``), for every context's answers.

``References`` holds what one answer names, loaded with one repository call per kind, so a page of 500 rows costs
four queries, not one per row. Bodies are plain JSON with TypeIDs. A placeholder merged into a member names that
member (R16.12, R32.3); a member who left or was erased is ``former``, and an erased member's name is the pseudonym
the erasure wrote.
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
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.surfaces import surface_of

type Body = dict[str, Any]

FORMER_MEMBER = "former member"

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


def write_surface(attribution: Attribution, session: Body | None, agent: Agent | None = None) -> str | None:
    """Where a write was made: its session's surface, else the console or the device CLI, else the chat a chat
    connector's agent runs in (a tool that takes no session, R26.12); ``None`` for baton's own facts and for anything
    else made without a session."""
    if session is not None:
        surface = session.get("surface")
        return surface if isinstance(surface, str) else None
    if attribution.device_label is DeviceLabel.WEB_CONSOLE or attribution.trust is TrustLevel.CONSOLE:
        return "console"
    if attribution.trust is TrustLevel.DEVICE_CLI:
        return "cli"
    if attribution.trust is TrustLevel.MCP_CONNECTOR and agent is not None:
        return surface_of(agent.host_kind)
    return None


def member_ref(member: Member) -> Body:
    return {"id": encode("mbr", member.id), "display_name": member.display_name, "former": member.former}


def agent_ref(
    agent: Agent, *, member: Body | None = None, service_account: Body | None = None, device: Body | None = None
) -> Body:
    """The agent with its person first (R46.5) or the integrating system it works for (R46.6), and the device or
    connector it runs on (R46.9), null for an agent on none."""
    return {
        "id": encode("agt", agent.id),
        "host_kind": agent.host_kind,
        "label": agent.label,
        "member": member,
        "service_account": service_account,
        "device": device,
    }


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
        """A placeholder merged into a member names that member once it is loaded: identity merges only an unmerged
        placeholder into a person, so one step is the whole chain."""
        found = self.members.get(member_id) if member_id is not None else None
        if found is not None and found.merged_into_member_id is not None:
            found = self.members.get(found.merged_into_member_id, found)
        return member_ref(found) if found is not None else None

    def agent(self, agent_id: uuid.UUID | None) -> Body | None:
        """An agent names its person in the same read; a person not loaded (erased, merged or left) reads as
        ``former member``."""
        found = self.agents.get(agent_id) if agent_id is not None else None
        if found is None:
            return None
        member = self.member(found.member_id)
        if member is None and found.member_id is not None:
            member = {"id": encode("mbr", found.member_id), "display_name": FORMER_MEMBER, "former": True}
        return agent_ref(
            found,
            member=member,
            service_account=self.service_account(found.service_account_id),
            device=self.device(found.device_id),
        )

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
        connector) names the label as a ``DeviceRef`` without an id; ``surface`` is the session's, else ``console``
        or ``cli`` for a sessionless write (R46.5)."""
        device = self.device(attribution.device_id)
        if device is None and attribution.device_label is not None:
            label = attribution.device_label
            device = {"id": None, "name": _LABEL_NAMES[label], "kind": _LABEL_KINDS[label], "platform": None}
        return {
            "surface": write_surface(
                attribution, session, self.agents.get(attribution.agent_id) if attribution.agent_id else None
            ),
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
