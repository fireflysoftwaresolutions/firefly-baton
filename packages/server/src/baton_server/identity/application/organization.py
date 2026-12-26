"""The organization and its directory: settings and surface switches with step-up (C-BE-08, D31), bootstrap
(C-BE-09), member and team lookups for other contexts, and agent registration on a first session (R1.3)."""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass

from pyfly.container import service

from baton_server.identity.application.authentication import require_step_up
from baton_server.identity.application.ports import (
    AgentRepository,
    InvitationRepository,
    MemberRepository,
    OrganizationRepository,
    TeamRepository,
)
from baton_server.identity.domain.devices import Agent
from baton_server.identity.domain.events import OrganizationFounded
from baton_server.identity.domain.organization import (
    MemberKind,
    MemberStatus,
    Organization,
    SurfaceContact,
    require_bootstrap_allowed,
)
from baton_server.identity.domain.teams import Invitation, Team, TeamRole
from baton_server.journal.application.api import AsOf, Journal
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.facts import FactPublisher
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, Surface
from baton_server.shared.kernel.versions import require_version

BOOTSTRAP_INVITATION_LIFETIME = dt.timedelta(days=30)
_HANDLE_SEPARATORS = re.compile(r"[\W_]+")


def handle_of(display_name: str) -> str:
    """The derived mention handle (openapi CommentWrite): NFC, case folded, each run of characters other than letters
    and digits as one hyphen, trimmed."""
    text = unicodedata.normalize("NFC", display_name).casefold()
    return _HANDLE_SEPARATORS.sub("-", text).strip("-")


@dataclass(frozen=True, slots=True)
class MemberSummary:
    id: uuid.UUID
    display_name: str
    handle: str
    status: MemberStatus

    @property
    def former(self) -> bool:
        return self.status in (MemberStatus.DEACTIVATED, MemberStatus.ERASED)


@service
class OrganizationService:
    def __init__(
        self,
        organizations: OrganizationRepository,
        members: MemberRepository,
        teams: TeamRepository,
        invitations: InvitationRepository,
        agents: AgentRepository,
        journal: Journal,
        clock: DatabaseClock,
        facts: FactPublisher | None = None,
    ) -> None:
        """``facts`` tells the registry of a new organization (``OrganizationFounded``) in the bootstrap's unit."""
        self._facts = facts
        self._organizations = organizations
        self._members = members
        self._teams = teams
        self._invitations = invitations
        self._agents = agents
        self._journal = journal
        self._clock = clock

    async def get(self, principal: Principal, *, moment: AsOf | None = None) -> Organization:
        organization = await self._organizations.get(principal.org_id, moment=moment)
        if organization is None:
            raise NotFound("organization")
        return organization

    async def update(
        self,
        principal: Principal,
        *,
        based_on: int | None,
        reason: str,
        name: str | None = None,
        retention_months: int | None = None,
        stale_end_minutes: int | None = None,
        idle_after_minutes: int | None = None,
        member_auto_join_group: str | object | None = ...,
        surfaces: Mapping[Surface, bool] | None = None,
        legal_hold: bool | None = None,
        legal_hold_reason: str | None = None,
        privacy_notice: Mapping[str, str] | None = None,
        surface_contact: tuple[SurfaceContact, str | None] | None = None,
    ) -> Organization:
        """``updateOrganization``: admin with step-up; surface switches and settings each journaled."""
        require_step_up(principal, await self._clock.now())
        organization = await self.get(principal)
        require_version(organization.version, based_on)
        previous = organization.version
        events = organization.change(
            reason=reason,
            name=name,
            retention_months=retention_months,
            stale_end_minutes=stale_end_minutes,
            idle_after_minutes=idle_after_minutes,
            member_auto_join_group=member_auto_join_group,
            surfaces=dict(surfaces or {}),
            legal_hold=legal_hold,
            legal_hold_reason=legal_hold_reason,
            privacy_notice=dict(privacy_notice) if privacy_notice is not None else None,
            surface_contact=surface_contact,
            author_member_id=principal.member_id,
        )
        if events:
            await self._organizations.save(organization, previous)
            await self._journal.record(
                principal.org_id, ChainRef.organization(principal.org_id), events, principal.attribution()
            )
        return organization

    async def bootstrap(
        self,
        *,
        org_id: uuid.UUID,
        slug: str,
        name: str,
        admin_issuer: str,
        admin_subject: str,
        allow_additional: bool = False,
    ) -> tuple[Organization, Invitation]:
        """``baton-server bootstrap``: the organization ``org_id``, its default team and a single-use admin binding,
        each journaled (``org.created``, ``team.created``, ``member.invited``; the binding's issuer and subject stay out
        of the entry).

        The caller binds ``org_id`` as the transaction's organization before the unit begins, so the inserts pass
        row-level security."""
        require_bootstrap_allowed(await self._organizations.count(), allow_additional=allow_additional)
        if not admin_issuer.startswith(("https://", "http://127.0.0.1", "http://localhost")) or not admin_subject:
            raise ValidationFailed("The admin needs an issuer URL and a subject.", errors=[("/admin", "missing")])
        now = await self._clock.now()
        team_id = uuid7()
        organization, events = Organization.found(org_id=org_id, slug=slug, name=name, default_team_id=team_id, now=now)
        await self._organizations.add(organization)
        await self._teams.add(Team(org_id, team_id, "Everyone", now))
        invitation = Invitation(
            org_id=org_id,
            id=uuid7(),
            org_role=OrgRole.ADMIN,
            invited_by=None,
            expires_at=now + BOOTSTRAP_INVITATION_LIFETIME,
            created_at=now,
            oidc_issuer=admin_issuer,
            oidc_subject=admin_subject,
            team_id=team_id,
            team_role=TeamRole.LEAD,
        )
        await self._invitations.add(invitation)
        writes = [
            *events,
            EntryDraft("team.created", "team", team_id, {"name": "Everyone"}),
            EntryDraft(
                "member.invited", "invitation", invitation.id, {"org_role": OrgRole.ADMIN.value, "team": str(team_id)}
            ),
        ]
        await self._journal.record(org_id, ChainRef.organization(org_id), writes, Attribution.system(org_id))
        if self._facts is not None:
            await self._facts.publish(OrganizationFounded(org_id=org_id))
        return organization, invitation

    async def members(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, MemberSummary]:
        if not member_ids:
            return {}
        found = await self._members.get_many(org_id, set(member_ids))
        return {
            member_id: MemberSummary(member.id, member.display_name, handle_of(member.display_name), member.status)
            for member_id, member in found.items()
        }

    async def teams_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> dict[uuid.UUID, TeamRole]:
        return {
            membership.team_id: membership.role for membership in await self._teams.memberships_of(org_id, member_id)
        }

    async def team_roles(
        self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, dict[uuid.UUID, TeamRole]]:
        """Each team's members with their role there (lead, member or viewer), in one read; unknown teams and teams
        without members are absent."""
        wanted = set(team_ids)
        found = await self._teams.members_of_teams(org_id, wanted) if wanted else {}
        return {
            team_id: {membership.member_id: membership.role for membership in members}
            for team_id, members in found.items()
            if members
        }

    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID, *, working: bool = False) -> list[uuid.UUID]:
        """The team's members; with ``working``, only those who do its work (leads and members, not viewers)."""
        return [
            membership.member_id
            for membership in await self._teams.members(org_id, team_id)
            if not working or membership.role.works
        ]

    async def team_names(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
        names: dict[uuid.UUID, str] = {}
        for team_id in dict.fromkeys(team_ids):
            team = await self._teams.get(org_id, team_id)
            if team is not None:
                names[team_id] = team.name
        return names

    async def people_roles(self, org_id: uuid.UUID) -> dict[uuid.UUID, OrgRole]:
        """Each active person's organization role; placeholders and former members are left out."""
        roles: dict[uuid.UUID, OrgRole] = {}
        page = PageRequest(limit=500)
        while True:
            chunk = await self._members.list(org_id, page, status=MemberStatus.ACTIVE.value)
            roles.update(
                (member.id, member.org_role)
                for member in chunk.items
                if member.status is MemberStatus.ACTIVE and member.kind is MemberKind.PERSON
            )
            if chunk.next_cursor is None:
                return roles
            page = PageRequest.of(500, chunk.next_cursor)

    async def active_members(self, org_id: uuid.UUID) -> list[MemberSummary]:
        summaries: list[MemberSummary] = []
        page = PageRequest(limit=500)
        while True:
            chunk = await self._members.list(org_id, page, status=MemberStatus.ACTIVE.value)
            summaries.extend(
                MemberSummary(member.id, member.display_name, handle_of(member.display_name), member.status)
                for member in chunk.items
                if member.status is MemberStatus.ACTIVE
            )
            if chunk.next_cursor is None:
                return summaries
            page = PageRequest.of(500, chunk.next_cursor)

    async def all_teams(self, org_id: uuid.UUID) -> list[Team]:
        teams: list[Team] = []
        page = PageRequest(limit=500)
        while True:
            chunk = await self._teams.list(org_id, page)
            teams.extend(team for team in chunk.items if team.archived_at is None)
            if chunk.next_cursor is None:
                return teams
            page = PageRequest.of(500, chunk.next_cursor)

    async def agent_members(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
        if not agent_ids:
            return {}
        found = await self._agents.get_many(org_id, set(agent_ids))
        return {agent_id: agent.member_id for agent_id, agent in found.items() if agent.member_id is not None}

    async def agents_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[uuid.UUID]]:
        """Each member's agents, in one read; members with none are absent."""
        wanted = set(member_ids)
        return await self._agents.ids_of_members(org_id, wanted) if wanted else {}

    async def agents_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[uuid.UUID]:
        agents: list[uuid.UUID] = []
        page = PageRequest(limit=500)
        while True:
            chunk = await self._agents.list(org_id, page, member_id=member_id)
            agents.extend(agent.id for agent in chunk.items if agent.member_id == member_id)
            if chunk.next_cursor is None:
                return agents
            page = PageRequest.of(500, chunk.next_cursor)

    async def default_team(self, org_id: uuid.UUID) -> uuid.UUID:
        organization = await self._organizations.get(org_id)
        if organization is None:
            raise NotFound("organization")
        return organization.default_team_id

    async def resolve_agent(self, principal: Principal, *, host_kind: str, label: str = "") -> tuple[Agent, bool]:
        """The agent of a session (R46.9, D528): found by its member (or service account), host kind and the caller's
        device or connector, none for the console, and created on first use. ``label`` only names a new agent: it
        never finds one, so a renamed agent keeps its name and its id in its next session; True when it was created."""
        member_id = principal.member_id
        service_account_id = None if member_id else principal.service_account_id

        agent = await self._agents.find(
            principal.org_id,
            member_id=member_id,
            service_account_id=service_account_id,
            host_kind=host_kind,
            device_id=principal.device_id,
        )
        if agent is not None:
            return agent, False
        agent, events = Agent.register(
            org_id=principal.org_id,
            agent_id=uuid7(),
            host_kind=host_kind,
            label=label,
            now=await self._clock.now(),
            member_id=member_id,
            service_account_id=service_account_id,
            device_id=principal.device_id,
        )
        stored = await self._agents.add(agent)
        if stored.id != agent.id:
            return stored, False  # a concurrent first session on the same device registered it
        await self._journal.record(
            principal.org_id, ChainRef.organization(principal.org_id), events, principal.attribution()
        )
        return agent, True
