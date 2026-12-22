"""Ports of the identity context (layout.md, "Ports per aggregate"). The Database engineer implements them as pyfly
``@repository`` classes that name the port as an explicit base, so the container injects them by the port's type.

Every method runs inside the open pyfly unit and uses its session. A read that takes ``moment`` answers the state
as of that resolved journal position (ADR 0036, through ``AsOfReader``) in the open ``REPEATABLE READ READ ONLY``
unit, and ``None`` for a record that did not exist then; without it, the present. ``save`` methods take the
version the change was based on and raise ``StaleVersion`` when the row moved. Lookups that run before the
organization is known (a presented token, a console cookie, a device code, an organization slug) go through the
security-definer resolvers of data-model.md. The runner exchange and its environments are the next release
(ADR 0041): no port here.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from baton_server.identity.domain.accounts import Delegation, ServiceAccount
from baton_server.identity.domain.availability import AwayPeriod
from baton_server.identity.domain.console import ConsoleSession, LoginAttempt, PendingSignIn
from baton_server.identity.domain.device_login import DeviceAuthorization
from baton_server.identity.domain.devices import Agent, Device
from baton_server.identity.domain.organization import Member, Organization
from baton_server.identity.domain.teams import Invitation, Team, TeamMembership
from baton_server.identity.domain.tokens import RevocationReason, Token, TokenKind
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.pagination import Page, PageRequest

__all__ = [
    "AgentRepository",
    "AwayPeriod",
    "AwayPeriodRepository",
    "ConnectorRevocationStore",
    "ConsoleSessionStore",
    "Delegation",
    "DelegationRepository",
    "DeviceAuthorizationStore",
    "DeviceRepository",
    "Invitation",
    "InvitationRepository",
    "LoginAttemptStore",
    "MemberNotices",
    "MemberRepository",
    "MergeCounts",
    "OrganizationRepository",
    "PendingSignInStore",
    "PlaceholderReferences",
    "ProjectDirectory",
    "ResolvedToken",
    "ServiceAccount",
    "ServiceAccountRepository",
    "SignInMembership",
    "Team",
    "TeamMembership",
    "TeamProject",
    "TeamRepository",
    "TokenRevocationNotifier",
    "TokenStore",
]


class OrganizationRepository(Protocol):
    async def get(self, org_id: uuid.UUID, *, moment: AsOf | None = None) -> Organization | None: ...
    async def get_by_slug(self, slug: str) -> Organization | None:
        """Through ``baton_organization_by_slug`` (the device page and bootstrap name an organization)."""
        ...

    async def count(self) -> int: ...
    async def next_pseudonym(self, org_id: uuid.UUID) -> int:
        """Increment ``organizations.pseudonym_counter`` and answer the new value (``UPDATE … RETURNING``), for the
        name an erased member keeps (``former member 7``)."""
        ...

    async def list_ids(self) -> Sequence[uuid.UUID]:
        """Through ``baton_organizations``: every organization of the deployment (the console callback signs in to the
        deployment's one organization)."""
        ...

    async def add(self, organization: Organization) -> None: ...
    async def save(self, organization: Organization, based_on: int) -> None: ...


class TeamRepository(Protocol):
    async def get(self, org_id: uuid.UUID, team_id: uuid.UUID, *, moment: AsOf | None = None) -> Team | None: ...
    async def add(self, team: Team) -> None: ...
    async def save(self, team: Team, based_on: int) -> None: ...
    async def list(self, org_id: uuid.UUID, page: PageRequest, *, moment: AsOf | None = None) -> Page[Team]: ...
    async def put_member(self, org_id: uuid.UUID, membership: TeamMembership) -> None: ...
    async def remove_member(self, org_id: uuid.UUID, team_id: uuid.UUID, member_id: uuid.UUID) -> bool: ...
    async def memberships_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[TeamMembership]: ...
    async def members_of_teams(
        self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[TeamMembership]]:
        """Each team's memberships by member id, in one read; unknown teams and teams without members are absent."""
        ...

    async def members(
        self, org_id: uuid.UUID, team_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[TeamMembership]: ...
    async def membership(
        self, org_id: uuid.UUID, team_id: uuid.UUID, member_id: uuid.UUID
    ) -> TeamMembership | None: ...
    async def lock(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Team | None:
        """The team, its row locked for the rest of the unit (``FOR UPDATE``): membership changes check that a lead
        remains under it, so two concurrent demotions cannot both pass (D143)."""
        ...


class MemberRepository(Protocol):
    async def get(self, org_id: uuid.UUID, member_id: uuid.UUID, *, moment: AsOf | None = None) -> Member | None: ...
    async def get_many(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, Member]:
        """One query; unknown ids are left out."""
        ...

    async def find_by_oidc(self, org_id: uuid.UUID, issuer: str, subject: str) -> Member | None: ...
    async def find_by_email(self, org_id: uuid.UUID, email: str) -> Member | None: ...
    async def find_by_email_sha256(self, org_id: uuid.UUID, digest: bytes) -> Member | None:
        """The active member whose verified email, trimmed and lowercased, has this SHA-256 (G-3); the digest is
        compared in the query and never stored or logged."""
        ...

    async def add(self, member: Member) -> None: ...
    async def save(self, member: Member, based_on: int) -> None: ...
    async def count_active_admins(self, org_id: uuid.UUID) -> int: ...
    async def count_active_people(self, org_id: uuid.UUID) -> int:
        """Members of kind person with status active (placeholders and service accounts are not members)."""
        ...

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        status: str | None = None,
        team_id: uuid.UUID | None = None,
        name_prefix: str | None = None,
        moment: AsOf | None = None,
    ) -> Page[Member]:
        """Sorted by display name, then id; ``name_prefix`` matches the display name's start, case-insensitively."""
        ...

    async def display_names(self, org_id: uuid.UUID, member_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]: ...
    async def lock(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Member | None:
        """The member, its row locked for the rest of the unit (``FOR UPDATE``): capabilities and away periods are
        counted under it (data-model.md)."""
        ...

    async def capabilities(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, tuple[str, ...]]:
        """``member_capabilities``, each tuple sorted, in one query; members with none are left out (D158)."""
        ...

    async def set_capabilities(self, org_id: uuid.UUID, member_id: uuid.UUID, capabilities: Collection[str]) -> None:
        """Replace the person's whole set."""
        ...

    async def erase_history(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """``baton_erase_member_history(member)`` in the open unit, after the erased member row is saved and their
        away periods are deleted; answers the rows it rewrote or removed (ADR 0036)."""
        ...


class InvitationRepository(Protocol):
    async def get(self, org_id: uuid.UUID, invitation_id: uuid.UUID) -> Invitation | None: ...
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
    async def delete_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID, email: str | None) -> int:
        """Erasure: the invitations the member accepted or that name their email (case-insensitively)."""
        ...


class AwayPeriodRepository(Protocol):
    """``member_away_periods`` (R59.7): dates here, the note in ``texts``."""

    async def add(self, period: AwayPeriod) -> None: ...
    async def get(self, org_id: uuid.UUID, period_id: uuid.UUID) -> AwayPeriod | None: ...
    async def delete(self, org_id: uuid.UUID, period_id: uuid.UUID) -> bool: ...
    async def list(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        page: PageRequest,
        *,
        ends_on_or_after: dt.date,
        moment: AsOf | None = None,
    ) -> Page[AwayPeriod]:
        """The person's periods that end on or after the day, by ``starts_on`` then id."""
        ...

    async def upcoming(
        self,
        org_id: uuid.UUID,
        member_ids: Collection[uuid.UUID],
        *,
        ends_on_or_after: dt.date,
        moment: AsOf | None = None,
    ) -> dict[uuid.UUID, list[AwayPeriod]]:
        """For each member with any, their periods that end on or after the day, by ``starts_on`` then id; one
        query (a person has at most 20 such periods)."""
        ...

    async def count_upcoming(self, org_id: uuid.UUID, member_id: uuid.UUID, *, ends_on_or_after: dt.date) -> int: ...
    async def delete_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """Erasure: the member's current periods, before ``MemberRepository.erase_history``."""
        ...


class AgentRepository(Protocol):
    async def get(self, org_id: uuid.UUID, agent_id: uuid.UUID) -> Agent | None: ...
    async def get_many(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Agent]: ...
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
    async def ids_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[uuid.UUID]]:
        """Each member's agent ids, by id, in one read; members with none are absent."""
        ...


class DeviceRepository(Protocol):
    async def get(self, org_id: uuid.UUID, device_id: uuid.UUID) -> Device | None: ...
    async def get_many(self, org_id: uuid.UUID, device_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Device]: ...
    async def find_by_install(
        self, org_id: uuid.UUID, member_id: uuid.UUID, install_id_hash: bytes
    ) -> Device | None: ...
    async def find_connector(self, org_id: uuid.UUID, member_id: uuid.UUID, client_id: str) -> Device | None: ...
    async def count_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int: ...
    async def add(self, device: Device) -> None: ...
    async def save(self, device: Device, based_on: int) -> None: ...
    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        member_id: uuid.UUID | None = None,
        status: str | None = None,
    ) -> Page[Device]: ...
    async def touch(self, org_id: uuid.UUID, device_id: uuid.UUID, at: dt.datetime) -> None: ...
    async def pseudonymize_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """Erasure: rename each of the member's devices ``former device <k>`` (k from 1 by created_at, then id)."""
        ...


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
        service_account_id: uuid.UUID | None = None,
        delegation_id: uuid.UUID | None = None,
    ) -> Sequence[Token]:
        """Revoke the live tokens matching every given filter (``service_account_id`` matches the subject or the
        actor); returns them."""
        ...

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        member_id: uuid.UUID | None = None,
        kind: TokenKind | None = None,
        device_id: uuid.UUID | None = None,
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


class DelegationRepository(Protocol):
    async def get(self, org_id: uuid.UUID, delegation_id: uuid.UUID) -> Delegation | None: ...
    async def add(self, delegation: Delegation) -> None: ...
    async def revoke(self, org_id: uuid.UUID, delegation_id: uuid.UUID, at: dt.datetime) -> bool: ...
    async def revoke_for_member(
        self, org_id: uuid.UUID, member_id: uuid.UUID, at: dt.datetime
    ) -> Sequence[uuid.UUID]: ...
    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        member_id: uuid.UUID | None = None,
        service_account_id: uuid.UUID | None = None,
    ) -> Page[Delegation]: ...


class ServiceAccountRepository(Protocol):
    async def get(self, org_id: uuid.UUID, service_account_id: uuid.UUID) -> ServiceAccount | None: ...
    async def get_many(
        self, org_id: uuid.UUID, service_account_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, ServiceAccount]: ...
    async def add(self, account: ServiceAccount) -> None: ...
    async def save(self, account: ServiceAccount, based_on: int) -> None: ...
    async def list(self, org_id: uuid.UUID, page: PageRequest) -> Page[ServiceAccount]: ...


class DeviceAuthorizationStore(Protocol):
    """``device_authorizations`` (no row-level security: a request precedes the organization)."""

    async def add(self, authorization: DeviceAuthorization) -> None: ...
    async def by_device_code(self, device_code_hash: bytes) -> DeviceAuthorization | None:
        """The row, locked for the rest of the unit (``FOR UPDATE``): poll and issue change it."""
        ...

    async def pending_by_user_code(self, user_code: str) -> DeviceAuthorization | None: ...
    async def latest_by_user_code(self, user_code: str) -> DeviceAuthorization | None:
        """The newest authorization with this user code in any status that is not yet removed (the approval page
        says used, denied or locked, ADR 0046)."""
        ...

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


@dataclass(frozen=True, slots=True)
class SignInMembership:
    """An organization where a signing-in identity is an active person (``baton_sign_in_memberships``)."""

    org_id: uuid.UUID
    slug: str
    name: str
    member_id: uuid.UUID


class PendingSignInStore(Protocol):
    """``console_pending_sign_ins`` and ``baton_sign_in_memberships`` (D160): a sign-in with its identity and no
    organization yet, outside any organization like the login attempts (no tenant policy). ``find`` and
    ``memberships`` run in resolver units; ``take`` runs in the unit of the organization the person chose, together
    with the console session it opens, so a choice is single use."""

    async def put(self, pending: PendingSignIn) -> None:
        """Insert the row as given (``id_hash``, issuer, subject, ``auth_time``, ``return_to``, ``email``,
        ``created_at``, ``expires_at``). The table's cap of 1,000 live rows raises ``Unavailable``."""
        ...

    async def find(self, id_hash: bytes) -> PendingSignIn | None:
        """The row of ``id_hash`` while its ``expires_at`` is after the database's ``now()``; None when unknown, used
        or expired."""
        ...

    async def take(self, id_hash: bytes) -> PendingSignIn | None:
        """``DELETE … WHERE id_hash = … AND expires_at > now() RETURNING …``: the row once, None when unknown, already
        taken (a concurrent choice waits for the first and then finds nothing) or expired."""
        ...

    async def memberships(self, issuer: str, subject: str) -> Sequence[SignInMembership]:
        """``baton.baton_sign_in_memberships(issuer, subject)``: the organizations where that identity is an active
        person, by slug then id."""
        ...


class ConnectorRevocationStore(Protocol):
    """``connector_revocations``: the watermark per member and OAuth client (C-SE-04)."""

    async def put(self, org_id: uuid.UUID, member_id: uuid.UUID, mcp_client_id: str, not_before: dt.datetime) -> None:
        """Insert or move the watermark forward (a later ``not_before`` wins; an earlier one changes nothing)."""
        ...

    async def not_before(self, org_id: uuid.UUID, member_id: uuid.UUID, mcp_client_id: str) -> dt.datetime | None: ...


@dataclass(frozen=True, slots=True)
class MergeCounts:
    """What merging a placeholder moves (openapi ``MemberMergePreview.counts``)."""

    imported_records: int = 0
    items: int = 0
    plans: int = 0
    lessons: int = 0
    comments: int = 0
    session_lines: int = 0


class PlaceholderReferences(Protocol):
    """The rows of several contexts that name an import placeholder (R32.3). Journal entries are never rewritten:
    readers resolve ``members.merged_into_member_id``."""

    async def count(self, org_id: uuid.UUID, placeholder_id: uuid.UUID) -> MergeCounts: ...
    async def move(self, org_id: uuid.UUID, placeholder_id: uuid.UUID, into_id: uuid.UUID) -> MergeCounts:
        """Re-point every reference but journal entries to ``into_id`` in the open unit; returns what moved."""
        ...


@dataclass(frozen=True, slots=True)
class TeamProject:
    """A project a team owns, as the portfolio answers it."""

    id: uuid.UUID
    key: str
    archived: bool


class ProjectDirectory(Protocol):
    """What identity asks the portfolio (bound in ``bindings``): a team's projects, and who holds a role on which
    project through its team or a grant (D152's "share a project")."""

    async def team_projects(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[TeamProject]: ...
    async def projects_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, frozenset[uuid.UUID]]: ...


class MemberNotices(Protocol):
    """Tell people of a change made to them (R59.2, R59.5), in their inbox, in the open unit."""

    async def tell(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, summary: str, ref_type: str, ref_id: str
    ) -> None: ...
