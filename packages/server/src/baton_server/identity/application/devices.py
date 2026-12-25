"""Devices and agents as their members and admins manage them (R1.3, R38.6, R46.1, C-BE-08, C-SE-04).

A member sees and changes their own devices and agents; admins and auditors see everyone's. Revoking someone else's
device is privileged (an admin with step-up); the device token revokes the device it is bound to, and every other
revocation of the member's devices only the person makes (C-BE-07). A revoked or lost device never validates again:
its tokens are revoked in the same unit, its sessions end through ``DeviceRevoked``, and an OAuth connector device
records the revocation watermark so a JWT signed in before it cannot re-create the device.
"""

from __future__ import annotations

import uuid

from pyfly.container import service

from baton_server.identity.application.accounts import refuse_agents, revoked_events
from baton_server.identity.application.authentication import require_step_up
from baton_server.identity.application.people import record
from baton_server.identity.application.ports import (
    AgentRepository,
    ConnectorRevocationStore,
    DeviceRepository,
    TeamRepository,
    TokenRevocationNotifier,
    TokenStore,
)
from baton_server.identity.domain.devices import Agent, ConnectorAuth, Device, DeviceKind
from baton_server.identity.domain.events import DeviceRevoked
from baton_server.identity.domain.organization import require_reason
from baton_server.identity.domain.teams import TeamRole
from baton_server.identity.domain.tokens import RevocationReason, TokenKind
from baton_server.journal.application.api import AsOf, Journal
from baton_server.shared.kernel.assignment import DIRECT_HOST, Channel, channel_of
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, NotFound, PersonRequired
from baton_server.shared.kernel.events import EntryDraft, TextField
from baton_server.shared.kernel.facts import FactPublisher
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal
from baton_server.shared.kernel.versions import require_version

OVERSEERS = (OrgRole.ADMIN, OrgRole.AUDITOR)
# Tokens an agent holds for itself: they change only the agent they call as.
AGENT_BOUND_KINDS = frozenset({"session", "connector", "oauth"})


def _member_scope(principal: Principal, member_id: uuid.UUID | None) -> uuid.UUID | None:
    """The member a list is limited to: the caller's own unless an admin or auditor asks for another or for all."""
    if principal.org_role in OVERSEERS:
        return member_id
    if principal.member_id is None:
        raise Forbidden("Only members list devices and agents.")
    if member_id is not None and member_id != principal.member_id:
        raise Forbidden("Another member's devices and agents are open to admins and auditors only.")
    return principal.member_id


@service
class DeviceService:
    def __init__(
        self,
        devices: DeviceRepository,
        agents: AgentRepository,
        tokens: TokenStore,
        notifier: TokenRevocationNotifier,
        watermarks: ConnectorRevocationStore,
        journal: Journal,
        facts: FactPublisher,
        clock: DatabaseClock,
        teams: TeamRepository,
    ) -> None:
        self._devices = devices
        self._agents = agents
        self._tokens = tokens
        self._notifier = notifier
        self._watermarks = watermarks
        self._journal = journal
        self._facts = facts
        self._clock = clock
        self._teams = teams

    async def _leads(self, org_id: uuid.UUID, member_id: uuid.UUID, agent: Agent) -> bool:
        """``member_id`` leads a team the agent's person is in."""
        led = {m.team_id for m in await self._teams.memberships_of(org_id, member_id) if m.role is TeamRole.LEAD}
        person = agent.member_id
        return (
            bool(led)
            and person is not None
            and any(m.team_id in led for m in await self._teams.memberships_of(org_id, person))
        )

    async def list(
        self,
        principal: Principal,
        page: PageRequest,
        *,
        member_id: uuid.UUID | None,
        status: str | None,
        moment: AsOf | None = None,
    ) -> Page[Device]:
        """The devices the reader may list; as of ``moment``, those then, as they stood."""
        return await self._devices.list(
            principal.org_id, page, member_id=_member_scope(principal, member_id), status=status, moment=moment
        )

    async def get(self, principal: Principal, device_id: uuid.UUID, *, moment: AsOf | None = None) -> Device:
        """Another member's device answers 404 to a member (R1.5); as of ``moment``, the device as it stood then
        (404 ``did_not_exist_as_of`` when it was registered after it)."""
        device = await self._devices.get(principal.org_id, device_id)
        if device is None or not (principal.org_role in OVERSEERS or device.member_id == principal.member_id):
            raise NotFound("device")
        if moment is None:
            return device
        past = await self._devices.get(principal.org_id, device_id, moment=moment)
        if past is None:
            raise NotFound.did_not_exist("device", moment.committed_at)
        return past

    async def rename(self, principal: Principal, device_id: uuid.UUID, *, based_on: int | None, name: str) -> Device:
        device = await self.get(principal, device_id)
        if device.member_id != principal.member_id:
            raise Forbidden("Only the device's member renames it.")
        previous = device.version
        require_version(previous, based_on)
        events = device.rename(name)
        if events:
            await self._devices.save(device, previous)
            await record(self._journal, principal, events)
        return device

    async def revoke(self, principal: Principal, device_id: uuid.UUID, *, lost: bool, reason: str) -> Device:
        text = require_reason(reason)
        # The device's row first, before its tokens and sessions: a session start reads it FOR SHARE, so a start
        # that read it first commits before this ends the device's live sessions, and one that comes later reads
        # the device revoked.
        device = await self._devices.lock(principal.org_id, device_id)
        if device is None or not (principal.org_role in OVERSEERS or device.member_id == principal.member_id):
            raise NotFound("device")
        own = device.member_id is not None and device.member_id == principal.member_id
        now = await self._clock.now()
        if not own:
            if principal.org_role is not OrgRole.ADMIN:
                raise NotFound("device")
            require_step_up(principal, now)
        elif not (principal.token_kind == TokenKind.DEVICE and device.id == principal.device_id):
            # The device token revokes the device it is bound to, a logout of that device. Every other revocation of
            # the member's devices is the person's: a session token's device is her laptop, whose device token and
            # other sessions a revocation ends with it.
            refuse_agents(principal, "Only you revoke your devices", None)
        device.require_revocable()
        tokens_reason = (
            RevocationReason.LOST_DEVICE if lost else (RevocationReason.LOGOUT if own else RevocationReason.ADMIN)
        )
        revoked = await self._tokens.revoke_where(device.org_id, now, tokens_reason, device_id=device.id)
        if revoked:
            await self._notifier.token_revoked(device.org_id, [token.id for token in revoked])
        # The tokens are revoked first, in this unit, so no session of the device can adopt a claim after it; the
        # listeners then end its sessions and release their claims and count both on the fact (ADR 0052 decision 1).
        fact = DeviceRevoked(org_id=device.org_id, device_id=device.id, lost=lost)
        await self._facts.publish(fact)
        previous = device.version
        reason_field = TextField("reason", text, principal.member_id)
        events = [
            EntryDraft(event.type, event.subject_type, event.subject_id, event.payload, (reason_field,))
            for event in device.revoke(
                now=now,
                lost=lost,
                tokens_revoked=len(revoked),
                sessions_ended=fact.ended.sessions_ended,
                claims_released=fact.ended.claims_released,
            )
        ]
        await self._devices.save(device, previous)
        if (
            device.kind is DeviceKind.CONNECTOR
            and device.connector_auth is ConnectorAuth.OAUTH
            and device.mcp_client_id is not None
            and device.member_id is not None
        ):
            await self._watermarks.put(device.org_id, device.member_id, device.mcp_client_id, now)
        await record(self._journal, principal, [*revoked_events(revoked, tokens_reason), *events])
        return device

    async def list_agents(
        self, principal: Principal, page: PageRequest, *, member_id: uuid.UUID | None, moment: AsOf | None = None
    ) -> Page[Agent]:
        """The agents the reader may list; as of ``moment``, those then, with their capabilities then."""
        scope = _member_scope(principal, member_id)
        return await self._agents.list(principal.org_id, page, member_id=scope, moment=moment)

    async def update_agent(
        self,
        principal: Principal,
        agent_id: uuid.UUID,
        *,
        based_on: int | None,
        label: str | None,
        capabilities: list[str] | None,
        surfaces: list[str] | None,
        capacity: int | None = None,
    ) -> Agent:
        """The agent's member, from the console or the device CLI; a session or connector token changes only the
        agent it calls as (ADR 0043), and never its capacity, which only its person sets (403 ``person-required``,
        F11); an agent of a service account is changed by nobody here, and a person's direct record, which is the
        person herself, answers 404 as an unknown id does (D726). A lead of a team the agent's person is in reads the
        agent in the team view and changes nothing (403, R59.8); to anyone else another person's agent is unknown."""
        agent = await self._agents.get(principal.org_id, agent_id)
        if agent is None or agent.host_kind == DIRECT_HOST or agent.member_id is None:
            raise NotFound("agent")
        if agent.member_id != principal.member_id:
            if principal.member_id is not None and await self._leads(principal.org_id, principal.member_id, agent):
                raise Forbidden("Only the agent's person sets its capacity; a lead of their team reads it.")
            raise NotFound("agent")
        if capacity is not None and channel_of(principal) is Channel.AGENT:
            raise PersonRequired(
                "Only the agent's person sets its capacity, in the console or with baton agent set.",
                console_path="/my-agents",
                command="baton agent set",
            )
        if principal.token_kind in AGENT_BOUND_KINDS and principal.agent_id != agent.id:
            raise Forbidden("A session or connector token changes only its own agent.")
        previous = agent.version
        require_version(previous, based_on)
        events: list[EntryDraft] = []
        if label is not None:
            events += agent.relabel(label)
        events += agent.describe(capabilities=capabilities, surfaces=surfaces)
        if capacity is not None:
            events += agent.set_capacity(capacity)
        if events:
            await self._agents.save(agent, previous)
            await record(self._journal, principal, events)
        return agent
