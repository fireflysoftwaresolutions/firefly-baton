"""Ports of the identity context (layout.md, "Ports per aggregate"). The Database engineer implements them.

Every method runs inside the open unit of work (``shared.kernel.transactions.UnitOfWork``) and uses its ambient
transaction. ``save`` methods take the version the change was based on and raise ``StaleVersion`` when the row
moved. Lookups that run before the organization is known (a presented token, a console cookie, a device code, a
runner issuer, an organization slug) go through the security-definer resolvers of data-model.md.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from baton_server.identity.domain.console import ConsoleSession, LoginAttempt
from baton_server.identity.domain.device_login import DeviceAuthorization
from baton_server.identity.domain.devices import Agent, Device
from baton_server.identity.domain.organization import Member, Organization, TeamRole
from baton_server.identity.domain.runners import RunnerEnvironment
from baton_server.identity.domain.tokens import RevocationReason, Token, TokenKind
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Scope


class OrganizationRepository(Protocol):
    async def get(self, org_id: uuid.UUID) -> Organization | None: ...
    async def get_by_slug(self, slug: str) -> Organization | None:
        """Through ``baton_organization_by_slug`` (the device page and bootstrap name an organization)."""
        ...

    async def count(self) -> int: ...
    async def add(self, organization: Organization) -> None: ...
    async def save(self, organization: Organization, based_on: int) -> None: ...


@dataclass(frozen=True, slots=True)
class Team:
    org_id: uuid.UUID
    id: uuid.UUID
    name: str
    created_at: dt.datetime
    archived_at: dt.datetime | None = None
    version: int = 1


@dataclass(frozen=True, slots=True)
class TeamMembership:
    team_id: uuid.UUID
    member_id: uuid.UUID
    role: TeamRole


class TeamRepository(Protocol):
    async def get(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Team | None: ...
    async def add(self, team: Team) -> None: ...
    async def save(self, team: Team, based_on: int) -> None: ...
    async def list(self, org_id: uuid.UUID, page: PageRequest) -> Page[Team]: ...
    async def put_member(self, org_id: uuid.UUID, membership: TeamMembership) -> None: ...
    async def remove_member(self, org_id: uuid.UUID, team_id: uuid.UUID, member_id: uuid.UUID) -> bool: ...
    async def memberships_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[TeamMembership]: ...
    async def members(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[TeamMembership]: ...


class MemberRepository(Protocol):
    async def get(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Member | None: ...
    async def find_by_oidc(self, org_id: uuid.UUID, issuer: str, subject: str) -> Member | None: ...
    async def find_by_email(self, org_id: uuid.UUID, email: str) -> Member | None: ...
    async def find_by_runner_subject(self, org_id: uuid.UUID, environment_id: uuid.UUID, subject: str) -> Member | None:
        """The member an admin mapped to a runner token's ``sub`` (C-BE-10: an explicit per-member value)."""
        ...

    async def add(self, member: Member) -> None: ...
    async def save(self, member: Member, based_on: int) -> None: ...
    async def count_active_admins(self, org_id: uuid.UUID) -> int: ...
    async def list(self, org_id: uuid.UUID, page: PageRequest, *, status: str | None = None) -> Page[Member]: ...
    async def display_names(self, org_id: uuid.UUID, member_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]: ...


@dataclass(frozen=True, slots=True)
class Invitation:
    """An open invitation; a bootstrap invitation names the admin's OIDC issuer and subject instead of an email."""

    org_id: uuid.UUID
    id: uuid.UUID
    org_role: OrgRole
    invited_by: uuid.UUID | None
    expires_at: dt.datetime
    created_at: dt.datetime
    email: str | None = None
    oidc_issuer: str | None = None
    oidc_subject: str | None = None
    team_id: uuid.UUID | None = None
    team_role: TeamRole | None = None
    accepted_at: dt.datetime | None = None
    member_id: uuid.UUID | None = None


class InvitationRepository(Protocol):
    async def find_open_for(
        self, org_id: uuid.UUID, *, email: str | None, issuer: str, subject: str
    ) -> Invitation | None:
        """The open, unexpired invitation for this email or this issuer and subject (bootstrap)."""
        ...

    async def add(self, invitation: Invitation) -> None: ...
    async def accept(self, org_id: uuid.UUID, invitation_id: uuid.UUID, member_id: uuid.UUID, at: dt.datetime) -> bool:
        """Mark it accepted once; False when another sign-in took it first (single use)."""
        ...

    async def list_open(self, org_id: uuid.UUID, page: PageRequest) -> Page[Invitation]: ...
    async def delete(self, org_id: uuid.UUID, invitation_id: uuid.UUID) -> bool: ...


class AgentRepository(Protocol):
    async def get(self, org_id: uuid.UUID, agent_id: uuid.UUID) -> Agent | None: ...
    async def find(
        self,
        org_id: uuid.UUID,
        *,
        member_id: uuid.UUID | None,
        service_account_id: uuid.UUID | None,
        host_kind: str,
        label: str,
    ) -> Agent | None: ...
    async def add(self, agent: Agent) -> None:
        """Insert; when a concurrent first session inserted the same identity, do nothing (unique index)."""
        ...

    async def save(self, agent: Agent, based_on: int) -> None: ...
    async def list(
        self, org_id: uuid.UUID, page: PageRequest, *, member_id: uuid.UUID | None = None
    ) -> Page[Agent]: ...


class DeviceRepository(Protocol):
    async def get(self, org_id: uuid.UUID, device_id: uuid.UUID) -> Device | None: ...
    async def find_by_install(
        self, org_id: uuid.UUID, member_id: uuid.UUID, install_id_hash: bytes
    ) -> Device | None: ...
    async def find_connector(self, org_id: uuid.UUID, member_id: uuid.UUID, client_id: str) -> Device | None: ...
    async def find_cloud(self, org_id: uuid.UUID, member_id: uuid.UUID, environment_id: uuid.UUID) -> Device | None: ...
    async def count_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int: ...
    async def add(self, device: Device) -> None: ...
    async def save(self, device: Device, based_on: int) -> None: ...
    async def list(
        self, org_id: uuid.UUID, page: PageRequest, *, member_id: uuid.UUID | None = None
    ) -> Page[Device]: ...
    async def touch(self, org_id: uuid.UUID, device_id: uuid.UUID, at: dt.datetime) -> None: ...


@dataclass(frozen=True, slots=True)
class ResolvedToken:
    """What ``baton_resolve_token`` returns before the organization is known."""

    org_id: uuid.UUID
    token_id: uuid.UUID
    kind: TokenKind


class TokenStore(Protocol):
    async def resolve(self, token_hash: bytes) -> ResolvedToken | None:
        """Through ``baton_resolve_token`` in a resolver transaction (no organization set)."""
        ...

    async def get(self, org_id: uuid.UUID, token_id: uuid.UUID) -> Token | None: ...
    async def add(self, token: Token) -> None: ...
    async def save(self, token: Token) -> None: ...
    async def revoke_family(
        self, org_id: uuid.UUID, family_id: uuid.UUID, at: dt.datetime, reason: RevocationReason
    ) -> Sequence[Token]:
        """Revoke every token of a rotation family that is not revoked yet; returns them (for the journal)."""
        ...

    async def revoke_where(
        self,
        org_id: uuid.UUID,
        at: dt.datetime,
        reason: RevocationReason,
        *,
        device_id: uuid.UUID | None = None,
        session_id: uuid.UUID | None = None,
        member_id: uuid.UUID | None = None,
    ) -> Sequence[Token]: ...
    async def list(
        self, org_id: uuid.UUID, page: PageRequest, *, member_id: uuid.UUID | None = None, kind: TokenKind | None = None
    ) -> Page[Token]: ...
    async def record_use(
        self, org_id: uuid.UUID, token_id: uuid.UUID, at: dt.datetime, expires_at: dt.datetime
    ) -> None:
        """Update ``last_used_at`` and a sliding expiry, at most once a minute per token."""
        ...


class TokenRevocationNotifier(Protocol):
    async def token_revoked(self, org_id: uuid.UUID, token_ids: Sequence[uuid.UUID]) -> None:
        """``NOTIFY baton_token_revoked`` in the same transaction; each replica evicts its cache on commit."""
        ...


@dataclass(frozen=True, slots=True)
class Delegation:
    org_id: uuid.UUID
    id: uuid.UUID
    member_id: uuid.UUID
    service_account_id: uuid.UUID
    scopes: frozenset[Scope]
    project_ids: frozenset[uuid.UUID]
    expires_at: dt.datetime
    created_at: dt.datetime
    revoked_at: dt.datetime | None = None


class DelegationRepository(Protocol):
    async def get(self, org_id: uuid.UUID, delegation_id: uuid.UUID) -> Delegation | None: ...
    async def add(self, delegation: Delegation) -> None: ...
    async def revoke(self, org_id: uuid.UUID, delegation_id: uuid.UUID, at: dt.datetime) -> bool: ...
    async def revoke_for_member(
        self, org_id: uuid.UUID, member_id: uuid.UUID, at: dt.datetime
    ) -> Sequence[uuid.UUID]: ...
    async def list(
        self, org_id: uuid.UUID, page: PageRequest, *, member_id: uuid.UUID | None = None
    ) -> Page[Delegation]: ...


@dataclass(frozen=True, slots=True)
class ServiceAccount:
    org_id: uuid.UUID
    id: uuid.UUID
    name: str
    active: bool
    created_by: uuid.UUID
    created_at: dt.datetime
    version: int = 1


class ServiceAccountRepository(Protocol):
    async def get(self, org_id: uuid.UUID, service_account_id: uuid.UUID) -> ServiceAccount | None: ...
    async def add(self, account: ServiceAccount) -> None: ...
    async def save(self, account: ServiceAccount, based_on: int) -> None: ...
    async def list(self, org_id: uuid.UUID, page: PageRequest) -> Page[ServiceAccount]: ...


class RunnerEnvironmentRepository(Protocol):
    async def find_for_issuer(self, issuer: str) -> Sequence[RunnerEnvironment]:
        """Through a definer resolver: the enabled environments mapped for an issuer, in any organization."""
        ...

    async def get(self, org_id: uuid.UUID, environment_id: uuid.UUID) -> RunnerEnvironment | None: ...
    async def add(self, environment: RunnerEnvironment) -> None: ...
    async def save(self, environment: RunnerEnvironment, based_on: int) -> None: ...
    async def list(self, org_id: uuid.UUID, page: PageRequest) -> Page[RunnerEnvironment]: ...
    async def use_token_id(self, org_id: uuid.UUID, environment_id: uuid.UUID, jti: str, until: dt.datetime) -> bool:
        """Record a workload token id; False when it was used before (single use for its lifetime)."""
        ...


class DeviceAuthorizationStore(Protocol):
    """``device_authorizations`` (no row-level security: a request precedes the organization)."""

    async def add(self, authorization: DeviceAuthorization) -> None: ...
    async def by_device_code(self, device_code_hash: bytes) -> DeviceAuthorization | None: ...
    async def pending_by_user_code(self, user_code: str) -> DeviceAuthorization | None: ...
    async def save(self, authorization: DeviceAuthorization) -> None: ...
    async def count_pending(self, at: dt.datetime) -> int: ...


class ConsoleSessionStore(Protocol):
    async def resolve(self, session_hash: bytes) -> tuple[uuid.UUID, uuid.UUID] | None:
        """``baton_resolve_console_session`` in a resolver transaction: (org_id, console session id)."""
        ...

    async def get(self, org_id: uuid.UUID, session_id: uuid.UUID) -> ConsoleSession | None: ...
    async def add(self, session: ConsoleSession) -> None: ...
    async def save(self, session: ConsoleSession) -> None: ...
    async def end_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID, at: dt.datetime) -> Sequence[uuid.UUID]: ...


class LoginAttemptStore(Protocol):
    """Sign-ins in flight, shared by every replica (stateless servers)."""

    async def put(self, attempt: LoginAttempt) -> None: ...
    async def take(self, state: str) -> LoginAttempt | None:
        """Remove and return the attempt for ``state``; None when unknown or already used."""
        ...
