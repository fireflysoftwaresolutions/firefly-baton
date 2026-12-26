"""The identity context's published interface (layout.md rule 3: other contexts import only this and
``identity.domain.events``). ``IdentityApi`` is a pyfly bean; the other contexts' directory ports are satisfied by
it through the composition root."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from pyfly.container import service

from baton_server.identity.application.authentication import (
    Authenticator,
    PrincipalCache,
    require_recent_sign_in,
    require_step_up,
)
from baton_server.identity.application.cloud import CloudDevices
from baton_server.identity.application.commands import BootstrapOrganization, OrganizationBootstrapped
from baton_server.identity.application.connectors import ConnectorSignIn, ConnectorTokenAuthenticator
from baton_server.identity.application.erasure import ErasedMember, MemberErasure
from baton_server.identity.application.history import HistoryAccess
from baton_server.identity.application.imports import IdentityMapping, ImportIdentities, ImportIdentity
from baton_server.identity.application.organization import MemberSummary, OrganizationService, handle_of
from baton_server.identity.application.outbound import ConsoleSessionReader, ConsoleSessionStarter
from baton_server.identity.application.people import MemberService
from baton_server.identity.application.ports import (
    AgentRepository,
    DeviceRepository,
    IdentityProviderRepository,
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
from baton_server.identity.domain.organization import (
    SURFACE_ADMINS,
    MemberKind,
    MemberStatus,
    Organization,
    SurfaceContact,
    TeamRole,
)
from baton_server.identity.domain.sign_in_policy import ProviderStatus
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.assignment import WorkLimits
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.pagination import MAX_LIMIT, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, Surface


@dataclass(frozen=True, slots=True)
class SurfaceContacts:
    """Whom a ``surface-disabled`` refusal names (R38.25): the organization whose surface is off, its whom-to-ask
    setting and text as a refusal shows them (``Organization.shown_contact``), the active admins the setting
    ``admins`` names (display names only, never an email or id) and the sentence that ends the refusal's ``detail``."""

    org_id: uuid.UUID
    org_name: str
    setting: SurfaceContact
    text: str | None
    admins: tuple[MemberSummary, ...]
    whom_to_ask: str


@dataclass(frozen=True, slots=True)
class SignInProvider:
    """An organization's provider as the signed-out sign-in page names it: its id, kind and name."""

    id: uuid.UUID
    kind: str
    name: str


__all__ = [
    "Agent",
    "Availability",
    "BootstrapOrganization",
    "ConnectorSignIn",
    "ConnectorTokenAuthenticator",
    "ConsoleSessionReader",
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
    "SignInProvider",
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
        cloud: CloudDevices,
        providers: IdentityProviderRepository | None = None,
        people: MemberService | None = None,
    ) -> None:
        """``providers`` is the application's (always registered); a slice without it names no organization
        provider on the signed-out pages. ``people`` is the application's member service too, which a slice without
        it needs only to apply a deactivation again after a restore."""
        self._providers = providers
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
        self._cloud = cloud
        self._people = people

    async def resolve_import_identities(
        self, principal: Principal, identities: Sequence[str], identity_map: Mapping[str, IdentityMapping]
    ) -> dict[str, ImportIdentity]:
        """devkit-import's identities as members and devices, in the importer's open unit (``ImportIdentities``)."""
        return await self._imports.resolve(principal, identities, identity_map)

    async def import_members(self, org_id: uuid.UUID, entries: Mapping[str, str]) -> dict[str, uuid.UUID]:
        """The active person each identity map entry's reference (an ``mbr_`` TypeID or a handle, by identity) names,
        by the rule ``resolve_import_identities`` maps an entry with; an entry that names none is left out, and a
        handle two active people share answers 422 validation at its entry, naming each of them."""
        return await self._imports.members_named(org_id, entries)

    async def organization(self, org_id: uuid.UUID) -> Organization:
        organization = await self._organization_repository.get(org_id)
        if organization is None:
            raise NotFound("organization")
        return organization

    async def organization_id_by_slug(self, slug: str) -> uuid.UUID | None:
        """In a resolver unit: the organization a sign-in page's slug names, or None (an unknown slug behaves as
        none, so a slug cannot be probed)."""
        organization = await self._organization_repository.get_by_slug(slug)
        return organization.id if organization is not None else None

    async def sign_in_provider(self, org_id: uuid.UUID) -> SignInProvider | None:
        """In the organization's read-only unit: its provider while it is on, as the signed-out sign-in page names
        it (``Meta.auth.organization_provider``), else None. Nothing else about the provider or its settings."""
        if self._providers is None:
            return None
        stored = await self._providers.current(org_id)
        provider = stored.provider if stored is not None else None
        if stored is None or provider is None or provider.status is not ProviderStatus.ON or provider.live is None:
            return None
        return SignInProvider(provider.id, stored.kind.value, provider.name)

    async def organization_ids(self) -> list[uuid.UUID]:
        """Every organization of the deployment, oldest id first, in any unit (a resolver unit included): what the
        signed-out pages need to name the deployment's organization (``getMeta``)."""
        return list(await self._organization_repository.list_ids())

    async def require_surface(self, org_id: uuid.UUID, surface: Surface) -> None:
        (await self.organization(org_id)).require_surface(surface)

    async def surface_contacts(self, org_id: uuid.UUID, member_id: uuid.UUID) -> SurfaceContacts | None:
        """Whom an active member asks to switch a surface on, as the organization's whom-to-ask setting says
        (R38.25): with the setting ``admins``, at most ``SURFACE_ADMINS`` of its active admins by display name, then
        id, read now, at this refusal, and never kept (D577). None for anyone who is not an active member of it, so
        a refused credential of a former member or another organization learns nothing."""
        member = (await self._organizations.members(org_id, [member_id])).get(member_id)
        if member is None or member.status is not MemberStatus.ACTIVE:
            return None
        organization = await self.organization(org_id)
        named: list[MemberSummary] = []
        if organization.surface_contact is SurfaceContact.ADMINS:
            admins = await self._organizations.members(org_id, await self._members.active_admin_ids(org_id))
            named = [admin for admin in admins.values() if admin.status is MemberStatus.ACTIVE]
            named.sort(key=lambda admin: (admin.display_name, str(admin.id)))
            named = named[:SURFACE_ADMINS]
        setting, text = organization.shown_contact()
        return SurfaceContacts(
            org_id=organization.id,
            org_name=organization.name,
            setting=setting,
            text=text,
            admins=tuple(named),
            whom_to_ask=organization.whom_to_ask([admin.display_name for admin in named]),
        )

    async def members(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, MemberSummary]:
        """One query for the whole collection; unknown ids are left out."""
        return await self._organizations.members(org_id, member_ids)

    async def lock_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> MemberSummary | None:
        """The member as it stands, its row locked ``FOR UPDATE`` until the unit ends (a reactivation locks it first,
        so a decision on the member's status made under it waits for the reactivation's answer, D584); None when
        unknown."""
        member = await self._members.lock(org_id, member_id)
        if member is None:
            return None
        return MemberSummary(member.id, member.display_name, handle_of(member.display_name), member.status)

    async def is_person(self, org_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        """Whether the member is a person of the organization, whatever their status: a placeholder is not."""
        member = await self._members.get(org_id, member_id)
        return member is not None and member.kind is MemberKind.PERSON

    async def member_of_email_sha256(self, org_id: uuid.UUID, digest: str) -> uuid.UUID | None:
        """The member a commit's ``author_email_sha256`` names (hooks.md, G-3), or None; a value that is not 64 hex
        characters names nobody. The caller passes the digest on and drops it."""
        if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
            return None
        member = await self._members.find_by_email_sha256(org_id, bytes.fromhex(digest))
        return member.id if member is not None and member.active else None

    async def people_roles(self, org_id: uuid.UUID) -> dict[uuid.UUID, OrgRole]:
        """Each active person's organization role, placeholders and former members left out: whom confirmed
        imported lessons reach counts admins and leaves auditors out (D98)."""
        return await self._organizations.people_roles(org_id)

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
        """What ``_named_references`` reads, with the member each merged placeholder among them merged into, so every
        record the placeholder named names that member (R16.12, R32.3); one more read only when one is named."""
        named = await self._named_references(
            org_id, members=members, agents=agents, devices=devices, service_accounts=service_accounts
        )
        merged_into = {
            member.merged_into_member_id
            for member in named.members.values()
            if member.merged_into_member_id is not None and member.merged_into_member_id not in named.members
        }
        if not merged_into:
            return named
        return References(
            members={**named.members, **await self._members.get_many(org_id, merged_into)},
            agents=named.agents,
            devices=named.devices,
            service_accounts=named.service_accounts,
        )

    async def _named_references(
        self,
        org_id: uuid.UUID,
        *,
        members: Collection[uuid.UUID] = (),
        agents: Collection[uuid.UUID] = (),
        devices: Collection[uuid.UUID] = (),
        service_accounts: Collection[uuid.UUID] = (),
    ) -> References:
        """Everything one answer names, one repository call per kind that is asked for. The agents are read first,
        with their persons and devices in the same statement (R46.5, R46.9); only the members and devices no agent
        names take a read of their own, and the agents' integrating systems come in the service account read."""
        read = await self._agents.get_many_with_members_and_devices(org_id, set(agents)) if agents else None
        found_agents = dict(read.agents) if read is not None else {}
        found_members = dict(read.members) if read is not None else {}
        found_devices = dict(read.devices) if read is not None else {}
        wanted_members = set(members) - {a.member_id for a in found_agents.values()}
        wanted_devices = set(devices) - {a.device_id for a in found_agents.values()}
        wanted_accounts = set(service_accounts) | {
            a.service_account_id for a in found_agents.values() if a.service_account_id is not None
        }
        if wanted_members:
            found_members.update(await self._members.get_many(org_id, wanted_members))
        if wanted_devices:
            found_devices.update(await self._devices.get_many(org_id, wanted_devices))
        return References(
            members=found_members,
            agents=found_agents,
            devices=found_devices,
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

    async def capacities_as_of(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, moment: AsOf
    ) -> dict[uuid.UUID, int]:
        """The capacity of each member among ``member_ids`` and of each of their agents, by member or agent id, as
        the history tables held them at ``moment``; who did not exist then is absent."""
        members = await self._members.get_many(org_id, set(member_ids), moment=moment) if member_ids else {}
        found = {member.id: member.capacity for member in members.values()}
        for member_id in sorted(members, key=str):
            page = PageRequest(limit=MAX_LIMIT)
            while True:
                agents = await self._agents.list(org_id, page, member_id=member_id, moment=moment)
                found.update({agent.id: agent.capacity for agent in agents.items})
                if agents.next_cursor is None:
                    break
                page = PageRequest.of(MAX_LIMIT, agents.next_cursor)
        return found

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

    async def deactivate_after_restore(
        self, org_id: uuid.UUID, member_id: uuid.UUID, successor_id: uuid.UUID | None
    ) -> uuid.UUID | None:
        """A deactivation a restore lost, applied again by the system in the caller's unit: see
        ``MemberService.deactivate_after_restore``. Answers the successor the member's work went to, or None."""
        if self._people is None:
            raise RuntimeError("identity was built without its member service")
        return await self._people.deactivate_after_restore(org_id, member_id, successor_id)

    async def active_admin_ids(self, org_id: uuid.UUID) -> Sequence[uuid.UUID]:
        """The organization's active admins."""
        return await self._members.active_admin_ids(org_id)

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

    async def cloud_principal(self, principal: Principal, *, host_kind: str) -> Principal:
        """The caller acting from its member's cloud device of ``host_kind`` with trust ``cloud_reported``: a cloud
        session's start (contracts/hooks.md "Cloud sessions"); the device is created at the first one."""
        return await self._cloud.principal(principal, host_kind=host_kind)

    async def device_active(self, org_id: uuid.UUID, device_id: uuid.UUID) -> bool:
        """Whether the device is active, its row held ``FOR SHARE`` until the unit ends: a revocation locks the row
        before it ends the device's sessions, so a session start that asks first commits before the revocation reads
        them, and one that asks later reads the device revoked."""
        device = await self._devices.lock(org_id, device_id, shared=True)
        return device is not None and device.active

    async def issue_session_token(
        self, principal: Principal, *, session_id: uuid.UUID, device_id: uuid.UUID, agent_id: uuid.UUID | None
    ) -> TokenSecret:
        return await self._tokens.issue_session_token(
            principal, session_id=session_id, device_id=device_id, agent_id=agent_id
        )

    async def end_session_tokens(self, org_id: uuid.UUID, session_id: uuid.UUID) -> int:
        return await self._tokens.revoke_for_session(org_id, session_id)
