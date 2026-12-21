"""The organization, its members and agents: settings and surface switches with step-up (C-BE-08), bootstrap
(C-BE-09), roles and the last admin, agent registration on a first session (R1.3), runner token exchange (C-BE-10)."""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from pyfly.container import service

from baton_server.identity.application.authentication import require_step_up
from baton_server.identity.application.outbound import WorkloadTokenVerifier
from baton_server.identity.application.ports import (
    AgentRepository,
    DeviceRepository,
    Invitation,
    InvitationRepository,
    MemberRepository,
    OrganizationRepository,
    RunnerEnvironmentRepository,
    Team,
    TeamRepository,
    TokenStore,
)
from baton_server.identity.domain.devices import Agent, Device
from baton_server.identity.domain.organization import (
    Member,
    MemberStatus,
    Organization,
    TeamRole,
    require_bootstrap_allowed,
)
from baton_server.identity.domain.runners import RunnerEnvironment, check_workload_claims
from baton_server.identity.domain.tokens import AGENT_SCOPES, TokenKind, generate_token, new_token
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, NotFound, Unauthorized, ValidationFailed
from baton_server.shared.kernel.events import ChainRef
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, Surface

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
    ) -> None:
        self._organizations = organizations
        self._members = members
        self._teams = teams
        self._invitations = invitations
        self._agents = agents
        self._journal = journal
        self._clock = clock

    async def get(self, principal: Principal) -> Organization:
        organization = await self._organizations.get(principal.org_id)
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
    ) -> Organization:
        """``updateOrganization``: admin with step-up; surface switches and settings each journaled."""
        require_step_up(principal, await self._clock.now())
        organization = await self.get(principal)
        from baton_server.shared.kernel.versions import require_version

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
        """``baton-server bootstrap``: the organization ``org_id``, its default team and a single-use admin binding.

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
        await self._journal.record(org_id, ChainRef.organization(org_id), events, Attribution.system(org_id))
        return organization, invitation

    async def members(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, MemberSummary]:
        found: dict[uuid.UUID, MemberSummary] = {}
        for member_id in dict.fromkeys(member_ids):
            member = await self._members.get(org_id, member_id)
            if member is not None:
                found[member_id] = MemberSummary(
                    member.id, member.display_name, handle_of(member.display_name), member.status
                )
        return found

    async def teams_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> dict[uuid.UUID, TeamRole]:
        return {
            membership.team_id: membership.role for membership in await self._teams.memberships_of(org_id, member_id)
        }

    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID) -> list[uuid.UUID]:
        return [membership.member_id for membership in await self._teams.members(org_id, team_id)]

    async def team_names(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
        names: dict[uuid.UUID, str] = {}
        for team_id in dict.fromkeys(team_ids):
            team = await self._teams.get(org_id, team_id)
            if team is not None:
                names[team_id] = team.name
        return names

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
        members: dict[uuid.UUID, uuid.UUID] = {}
        for agent_id in dict.fromkeys(agent_ids):
            agent = await self._agents.get(org_id, agent_id)
            if agent is not None and agent.member_id is not None:
                members[agent_id] = agent.member_id
        return members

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
        """The agent of a session: found by (member or service account, host kind, label), created on first use."""
        agent = await self._agents.find(
            principal.org_id,
            member_id=principal.member_id,
            service_account_id=None if principal.member_id else principal.service_account_id,
            host_kind=host_kind,
            label=label,
        )
        if agent is not None:
            return agent, False
        agent, events = Agent.register(
            org_id=principal.org_id,
            agent_id=uuid7(),
            host_kind=host_kind,
            label=label,
            now=await self._clock.now(),
            member_id=principal.member_id,
            service_account_id=None if principal.member_id else principal.service_account_id,
        )
        await self._agents.add(agent)
        await self._journal.record(
            principal.org_id, ChainRef.organization(principal.org_id), events, principal.attribution()
        )
        return agent, True


@dataclass(frozen=True, slots=True)
class RunnerToken:
    secret: str
    expires_in: int
    device: Device
    member: Member

    def __repr__(self) -> str:
        return f"RunnerToken(device={self.device.id})"


class RunnerExchangeService:
    """``exchangeToken`` (RFC 8693): a platform workload token from a mapped environment becomes a runner token."""

    def __init__(
        self,
        environments: RunnerEnvironmentRepository,
        members: MemberRepository,
        devices: DeviceRepository,
        tokens: TokenStore,
        verifier: WorkloadTokenVerifier,
        journal: Journal,
        clock: DatabaseClock,
    ) -> None:
        self._environments = environments
        self._members = members
        self._devices = devices
        self._tokens = tokens
        self._verifier = verifier
        self._journal = journal
        self._clock = clock

    async def candidates(self, subject_token: str) -> Sequence[RunnerEnvironment]:
        """Resolver transaction: the environments mapped for the token's issuer (nothing is trusted yet)."""
        issuer = self._verifier.unverified_issuer(subject_token)
        if issuer is None:
            raise Unauthorized("The workload token was not accepted.")
        return await self._environments.find_for_issuer(issuer)

    async def verify(
        self, subject_token: str, environments: Sequence[RunnerEnvironment]
    ) -> tuple[RunnerEnvironment, dt.datetime, str, str]:
        """Outside any transaction: the JWKS fetch is a network call. Returns the environment, expiry, jti, member."""
        now = await self._clock.now()
        for environment in environments:
            try:
                header, claims = await self._verifier.verify(subject_token, environment)
                identity = check_workload_claims(environment, header, claims, now=now)
            except ValueError:
                continue
            return environment, identity.expires_at, identity.jti, identity.member_value
        raise Unauthorized("The workload token was not accepted.")

    async def exchange(
        self, environment: RunnerEnvironment, *, expires_at: dt.datetime, jti: str, member_value: str
    ) -> RunnerToken:
        """In the environment's organization: single-use jti, the mapped member, the cloud device, the token."""
        org_id = environment.org_id
        if not await self._environments.use_token_id(org_id, environment.id, jti, expires_at):
            raise Unauthorized("The workload token was used already.")
        if environment.member_claim == "email":
            member = await self._members.find_by_email(org_id, member_value)
        else:
            member = await self._members.find_by_runner_subject(org_id, environment.id, member_value)
        if member is None or not member.active:
            raise Forbidden("The workload token names no active member.")
        now = await self._clock.now()
        events = []
        device = await self._devices.find_cloud(org_id, member.id, environment.id)
        if device is None:
            device, registered = Device.register_cloud(
                org_id=org_id,
                device_id=uuid7(),
                member_id=member.id,
                environment_id=environment.id,
                environment_name=environment.name,
                runner_platform=environment.platform,
                now=now,
            )
            await self._devices.add(device)
            events.extend(registered)
        secret = generate_token(TokenKind.RUNNER)
        token = new_token(
            org_id=org_id,
            token_id=uuid7(),
            secret=secret,
            scopes=AGENT_SCOPES,
            now=now,
            subject_member_id=member.id,
            device_id=device.id,
        )
        await self._tokens.add(token)
        events.append(token.issued_event())
        attribution = Attribution(
            org_id=org_id,
            trust=TrustLevel.CLOUD_RUNNER,
            member_id=member.id,
            device_id=device.id,
            device_label=DeviceLabel.RUNNER,
        )
        await self._journal.record(org_id, ChainRef.organization(org_id), events, attribution)
        return RunnerToken(secret.plaintext, int((token.expires_at - now).total_seconds()), device, member)
