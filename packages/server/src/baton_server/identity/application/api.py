"""The identity context's published interface (layout.md rule 3: other contexts import only this and
``identity.domain.events``)."""

from __future__ import annotations

import uuid
from collections.abc import Collection

from baton_server.identity.application.authentication import Authenticator, PrincipalCache, require_step_up
from baton_server.identity.application.commands import BootstrapOrganization, OrganizationBootstrapped
from baton_server.identity.application.organization import MemberSummary, OrganizationService, handle_of
from baton_server.identity.application.ports import DeviceRepository, OrganizationRepository
from baton_server.identity.application.tokens import TokenSecret, TokenService
from baton_server.identity.domain.devices import Agent, Device, DeviceKind
from baton_server.identity.domain.organization import MemberStatus, Organization, TeamRole
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.principal import Principal, Surface

__all__ = [
    "Agent",
    "BootstrapOrganization",
    "Device",
    "DeviceKind",
    "IdentityApi",
    "MemberStatus",
    "MemberSummary",
    "Organization",
    "OrganizationBootstrapped",
    "PrincipalCache",
    "TeamRole",
    "TokenSecret",
    "handle_of",
    "require_step_up",
]


class IdentityApi:
    """What other contexts may ask of identity: who people are, their teams, agents, devices and tokens."""

    def __init__(
        self,
        authenticator: Authenticator,
        organizations: OrganizationService,
        tokens: TokenService,
        organization_repository: OrganizationRepository,
        devices: DeviceRepository,
    ) -> None:
        self.authenticator = authenticator
        self._organizations = organizations
        self._tokens = tokens
        self._organization_repository = organization_repository
        self._devices = devices

    async def organization(self, org_id: uuid.UUID) -> Organization:
        organization = await self._organization_repository.get(org_id)
        if organization is None:
            raise NotFound("organization")
        return organization

    async def require_surface(self, org_id: uuid.UUID, surface: Surface) -> None:
        (await self.organization(org_id)).require_surface(surface)

    async def members(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, MemberSummary]:
        return await self._organizations.members(org_id, member_ids)

    async def teams_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> dict[uuid.UUID, TeamRole]:
        return await self._organizations.teams_of(org_id, member_id)

    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID) -> list[uuid.UUID]:
        return await self._organizations.team_members(org_id, team_id)

    async def agent_members(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
        """Each agent's member (agents of service accounts are left out)."""
        return await self._organizations.agent_members(org_id, agent_ids)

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
