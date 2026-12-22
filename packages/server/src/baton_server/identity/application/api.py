"""The identity context's published interface (layout.md rule 3: other contexts import only this and
``identity.domain.events``). ``IdentityApi`` is a pyfly bean; the other contexts' directory ports are satisfied by
it through the composition root."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence

from pyfly.container import service

from baton_server.identity.application.authentication import (
    Authenticator,
    PrincipalCache,
    require_recent_sign_in,
    require_step_up,
)
from baton_server.identity.application.commands import BootstrapOrganization, OrganizationBootstrapped
from baton_server.identity.application.connectors import ConnectorSignIn, ConnectorTokenAuthenticator
from baton_server.identity.application.erasure import ErasedMember, MemberErasure
from baton_server.identity.application.history import HistoryAccess
from baton_server.identity.application.imports import IdentityMapping, ImportIdentities, ImportIdentity
from baton_server.identity.application.organization import MemberSummary, OrganizationService, handle_of
from baton_server.identity.application.outbound import ConsoleSessionStarter
from baton_server.identity.application.ports import (
    AgentRepository,
    DeviceRepository,
    MemberRepository,
    OrganizationRepository,
    ServiceAccountRepository,
)
from baton_server.identity.application.references import References
from baton_server.identity.application.tokens import TokenSecret, TokenService
from baton_server.identity.application.work_profiles import (
    RosterRow,
    TeamRoster,
    WorkFacts,
    WorkProfileService,
)
from baton_server.identity.domain.availability import Availability
from baton_server.identity.domain.devices import Agent, Device, DeviceKind
from baton_server.identity.domain.history import HistoryOperation, HistoryRead
from baton_server.identity.domain.organization import MemberStatus, Organization, TeamRole
from baton_server.shared.kernel.assignment import WorkLimits
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.principal import Principal, Surface

__all__ = [
    "Agent",
    "Availability",
    "BootstrapOrganization",
    "ConnectorSignIn",
    "ConnectorTokenAuthenticator",
    "ConsoleSessionStarter",
    "Device",
    "DeviceKind",
    "ErasedMember",
    "HistoryOperation",
    "HistoryRead",
    "IdentityApi",
    "IdentityMapping",
    "ImportIdentity",
    "MemberStatus",
    "MemberSummary",
    "Organization",
    "OrganizationBootstrapped",
    "PrincipalCache",
    "References",
    "RosterRow",
    "TeamRole",
    "TeamRoster",
    "TokenSecret",
    "WorkFacts",
    "handle_of",
    "require_recent_sign_in",
    "require_step_up",
]


@service
class IdentityApi:
    """What other contexts may ask of identity: who people are, their teams, agents, devices and tokens, the
    references their answers carry, and the history access reason (D51)."""

    def __init__(
        self,
        authenticator: Authenticator,
        organizations: OrganizationService,
        tokens: TokenService,
        organization_repository: OrganizationRepository,
        devices: DeviceRepository,
        member_repository: MemberRepository,
        agent_repository: AgentRepository,
        service_accounts: ServiceAccountRepository,
        history: HistoryAccess,
        imports: ImportIdentities,
        profiles: WorkProfileService,
        erasure: MemberErasure,
    ) -> None:
        self.authenticator = authenticator
        self._organizations = organizations
        self._tokens = tokens
        self._organization_repository = organization_repository
        self._devices = devices
        self._members = member_repository
        self._agents = agent_repository
        self._service_accounts = service_accounts
        self._history = history
        self._imports = imports
        self._profiles = profiles
        self._erasure = erasure

    async def resolve_import_identities(
        self, principal: Principal, identities: Sequence[str], identity_map: Mapping[str, IdentityMapping]
    ) -> dict[str, ImportIdentity]:
        """devkit-import's identities as members and devices, in the importer's open unit (``ImportIdentities``)."""
        return await self._imports.resolve(principal, identities, identity_map)

    async def organization(self, org_id: uuid.UUID) -> Organization:
        organization = await self._organization_repository.get(org_id)
        if organization is None:
            raise NotFound("organization")
        return organization

    async def organization_ids(self) -> list[uuid.UUID]:
        """Every organization of the deployment, oldest id first, in any unit (a resolver unit included): what the
        signed-out pages need to name the deployment's organization (``getMeta``)."""
        return list(await self._organization_repository.list_ids())

    async def require_surface(self, org_id: uuid.UUID, surface: Surface) -> None:
        (await self.organization(org_id)).require_surface(surface)

    async def members(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, MemberSummary]:
        """One query for the whole collection; unknown ids are left out."""
        return await self._organizations.members(org_id, member_ids)

    async def member_of_email_sha256(self, org_id: uuid.UUID, digest: str) -> uuid.UUID | None:
        """The member a commit's ``author_email_sha256`` names (hooks.md, G-3), or None; a value that is not 64 hex
        characters names nobody. The caller passes the digest on and drops it."""
        if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
            return None
        member = await self._members.find_by_email_sha256(org_id, bytes.fromhex(digest))
        return member.id if member is not None and member.active else None

    async def active_member_count(self, org_id: uuid.UUID) -> int:
        """The organization's active people (R33.8: a one-member organization approves its own results)."""
        return await self._members.count_active_people(org_id)

    async def agents(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Agent]:
        return await self._agents.get_many(org_id, agent_ids) if agent_ids else {}

    async def devices(self, org_id: uuid.UUID, device_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Device]:
        return await self._devices.get_many(org_id, device_ids) if device_ids else {}

    async def references(
        self,
        org_id: uuid.UUID,
        *,
        members: Collection[uuid.UUID] = (),
        agents: Collection[uuid.UUID] = (),
        devices: Collection[uuid.UUID] = (),
        service_accounts: Collection[uuid.UUID] = (),
    ) -> References:
        """Everything one answer names, one repository call per kind that is asked for. The agents are read first,
        so their persons and integrating systems come in the same member and service account reads (R46.5)."""
        found_agents = await self._agents.get_many(org_id, set(agents)) if agents else {}
        wanted_members = set(members) | {a.member_id for a in found_agents.values() if a.member_id is not None}
        wanted_accounts = set(service_accounts) | {
            a.service_account_id for a in found_agents.values() if a.service_account_id is not None
        }
        return References(
            members=await self._members.get_many(org_id, wanted_members) if wanted_members else {},
            agents=found_agents,
            devices=await self._devices.get_many(org_id, set(devices)) if devices else {},
            service_accounts=(
                await self._service_accounts.get_many(org_id, wanted_accounts) if wanted_accounts else {}
            ),
        )

    @staticmethod
    def attribution_body(
        attribution: Attribution,
        references: References,
        *,
        at: dt.datetime,
        session: dict[str, object] | None = None,
        lane: dict[str, object] | None = None,
    ) -> dict[str, object]:
        return references.attribution_body(attribution, at=at, session=session, lane=lane)

    async def permit_history_read(
        self,
        principal: Principal,
        *,
        subject_member_id: uuid.UUID,
        operation: HistoryOperation,
        filters: Sequence[str],
        reason_header: str | None,
    ) -> HistoryRead | None:
        """D51: call before a history query that names another member; it records the read in its own unit."""
        return await self._history.permit(
            principal,
            subject_member_id=subject_member_id,
            operation=operation,
            filters=filters,
            reason_header=reason_header,
        )

    async def team_roster(self, principal: Principal, team_id: uuid.UUID) -> TeamRoster:
        """Identity's part of the team view (R31.6): each active person in name order with role, capacity, agents,
        and the capabilities and availability this reader may see (D152, H1). Load and current work are the work
        contexts' to add, over the projects the reader may see; nothing is ordered by load (R36.2)."""
        return await self._profiles.roster(principal, team_id)

    async def work_facts(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, WorkFacts]:
        """Capacity, capabilities and availability of each active person, for routing work (distributions, take
        requests, warnings over capacity). These are not reader-filtered: show a reader only what D152 lets them see
        (``Member.availability`` and the team view do)."""
        return await self._profiles.work_facts(org_id, member_ids)

    async def work_limits(self, org_id: uuid.UUID) -> WorkLimits:
        """The organization's limits on open take requests (R56.7) and on the units of one distribution (ADR 0044)."""
        organization = await self.organization(org_id)
        return WorkLimits(
            take_requests_per_person=organization.take_requests_per_person,
            take_requests_per_agent=organization.take_requests_per_agent,
            distribution_units=organization.distribution_units,
        )

    async def erase_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> ErasedMember:
        """An approved erasure's identity part, in the caller's unit (ADR 0016): see ``MemberErasure``."""
        return await self._erasure.erase(org_id, member_id)

    async def teams_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> dict[uuid.UUID, TeamRole]:
        return await self._organizations.teams_of(org_id, member_id)

    async def team_roles(
        self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, dict[uuid.UUID, TeamRole]]:
        """Each team's members with their role there (lead, member or viewer, D213); unknown teams and teams without
        members are absent."""
        return await self._organizations.team_roles(org_id, team_ids)

    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID, *, working: bool = False) -> list[uuid.UUID]:
        """The team's members; with ``working``, only its leads and members: a team viewer never takes team work,
        never receives the team's handoffs and is never a distribution candidate (ADR 0048)."""
        return await self._organizations.team_members(org_id, team_id, working=working)

    async def agent_members(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
        """Each agent's member (agents of service accounts are left out)."""
        return await self._organizations.agent_members(org_id, agent_ids)

    async def agents_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[uuid.UUID]]:
        """Each member's agents in one read (the team view); members with none are absent."""
        return await self._organizations.agents_of_members(org_id, member_ids)

    async def agents_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[uuid.UUID]:
        return await self._organizations.agents_of(org_id, member_id)

    async def default_team(self, org_id: uuid.UUID) -> uuid.UUID:
        return await self._organizations.default_team(org_id)

    async def team_names(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
        """Names of known teams; unknown ids are left out."""
        return await self._organizations.team_names(org_id, team_ids)

    async def resolve_handles(
        self, org_id: uuid.UUID, handles: Collection[str], candidates: Collection[uuid.UUID] | None = None
    ) -> dict[str, uuid.UUID]:
        """Handles that name exactly one active member (among ``candidates``, or the whole organization when None);
        others stay plain text. Keys are the handles as given."""
        if candidates is None:
            summaries = await self._organizations.active_members(org_id)
        else:
            summaries = list((await self._organizations.members(org_id, candidates)).values())
        by_handle: dict[str, list[uuid.UUID]] = {}
        for summary in summaries:
            if summary.status is MemberStatus.ACTIVE:
                by_handle.setdefault(summary.handle, []).append(summary.id)
        resolved: dict[str, uuid.UUID] = {}
        for handle in handles:
            ids = by_handle.get(handle_of(handle), [])
            if len(ids) == 1:
                resolved[handle] = ids[0]
        return resolved

    async def resolve_team_names(self, org_id: uuid.UUID, names: Collection[str]) -> dict[str, uuid.UUID]:
        """Team names folded like handles; only unambiguous ones resolve."""
        by_handle: dict[str, list[uuid.UUID]] = {}
        for team in await self._organizations.all_teams(org_id):
            by_handle.setdefault(handle_of(team.name), []).append(team.id)
        resolved: dict[str, uuid.UUID] = {}
        for name in names:
            ids = by_handle.get(handle_of(name), [])
            if len(ids) == 1:
                resolved[name] = ids[0]
        return resolved

    async def resolve_agent(self, principal: Principal, *, host_kind: str, label: str = "") -> tuple[Agent, bool]:
        return await self._organizations.resolve_agent(principal, host_kind=host_kind, label=label)

    async def device(self, org_id: uuid.UUID, device_id: uuid.UUID) -> Device | None:
        return await self._devices.get(org_id, device_id)

    async def issue_session_token(
        self, principal: Principal, *, session_id: uuid.UUID, device_id: uuid.UUID, agent_id: uuid.UUID | None
    ) -> TokenSecret:
        return await self._tokens.issue_session_token(
            principal, session_id=session_id, device_id=device_id, agent_id=agent_id
        )

    async def end_session_tokens(self, org_id: uuid.UUID, session_id: uuid.UUID) -> int:
        return await self._tokens.revoke_for_session(org_id, session_id)

    async def reissue_token(self, principal: Principal, token_id: uuid.UUID) -> TokenSecret:
        return await self._tokens.reissue(principal, token_id)
