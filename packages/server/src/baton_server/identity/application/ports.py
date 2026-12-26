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
from enum import StrEnum
from typing import Any, Protocol

from baton_server.identity.domain.accounts import Delegation, ServiceAccount
from baton_server.identity.domain.availability import AwayPeriod
from baton_server.identity.domain.confirmations import Name, PersonConfirmation
from baton_server.identity.domain.console import ConsoleSession, LoginAttempt, PendingSignIn
from baton_server.identity.domain.device_login import DeviceAuthorization
from baton_server.identity.domain.devices import Agent, Device
from baton_server.identity.domain.group_sync import CurrentMembership, GroupMapping
from baton_server.identity.domain.organization import Member, Organization
from baton_server.identity.domain.providers import ProviderKind, ProviderSettings
from baton_server.identity.domain.sign_in_policy import IdentityProvider, ProviderIdentityTimes, SettingsUnderTest
from baton_server.identity.domain.teams import Invitation, Team, TeamMembership, TeamRole
from baton_server.identity.domain.tokens import RevocationReason, Token, TokenKind
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole

__all__ = [
    "AgentRepository",
    "AwayPeriod",
    "AwayPeriodRepository",
    "BrokerCode",
    "BrokerCodeStore",
    "ConnectorRevocationStore",
    "ConsoleSessionStore",
    "Delegation",
    "DelegationRepository",
    "DeviceAuthorizationStore",
    "DeviceRepository",
    "DomainStatus",
    "GroupMappingStore",
    "IdentityLink",
    "IdentityLinkRepository",
    "IdentityMembership",
    "IdentityProviderRepository",
    "Invitation",
    "InvitationRepository",
    "LinkState",
    "LinkedVia",
    "LoginAttemptStore",
    "MappedMemberships",
    "MemberIdentity",
    "MemberIdentityRepository",
    "MemberNotices",
    "MemberRepository",
    "MergeCounts",
    "OpenNotices",
    "OrganizationRepository",
    "PendingSignInStore",
    "PersonConfirmationRepository",
    "PlaceholderReferences",
    "ProjectDirectory",
    "ProviderTest",
    "ProviderTestState",
    "ProviderTestStore",
    "ResolvedToken",
    "ServiceAccount",
    "ServiceAccountRepository",
    "SignInPolicy",
    "SignInPolicyRepository",
    "SignInRoute",
    "StoredGroupMapping",
    "StoredProvider",
    "Team",
    "TeamHandover",
    "TeamMembership",
    "TeamProject",
    "TeamRepository",
    "TokenRevocationNotifier",
    "TokenStore",
    "UnlinkReason",
    "VerifiedDomain",
    "VerifiedDomainRepository",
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
        self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, list[TeamMembership]]:
        """Each team's memberships by member id, in one read, now or as of ``moment``; unknown teams and teams
        without members are absent."""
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


class MappedMemberships(Protocol):
    """``team_members`` as group mappings make them (``source``, ``mapping_id``; R61.7): ``SqlTeams`` writes them, as it
    writes every membership."""

    async def sourced_memberships_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[CurrentMembership]:
        """The member's memberships with their source (``manual`` or ``mapping``), by team id: what ``GroupSync``
        compares with a sign-in's groups."""
        ...

    async def put_mapped_member(self, org_id: uuid.UUID, membership: TeamMembership, mapping_id: uuid.UUID) -> bool:
        """A membership a group mapping makes (source ``mapping``): inserted, or its role and mapping changed when it
        is a mapping's already; a membership set by hand is never changed (False)."""
        ...

    async def lead_counts(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, int]:
        """Each team's number of leads, in one read; teams without a lead are absent."""
        ...


class MemberRepository(Protocol):
    async def get(self, org_id: uuid.UUID, member_id: uuid.UUID, *, moment: AsOf | None = None) -> Member | None: ...
    async def get_many(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, Member]:
        """One query; unknown ids are left out."""
        ...

    async def find_by_email(self, org_id: uuid.UUID, email: str) -> Member | None: ...
    async def holding_email(self, org_id: uuid.UUID, email: str) -> Sequence[Member]:
        """The active and deactivated members whose email equals ``email`` as ``joining.email_key`` compares them
        (trimmed, NFC, case-folded; D342, D353), by id. Erased members hold no email."""
        ...

    async def find_by_email_sha256(self, org_id: uuid.UUID, digest: bytes) -> Member | None:
        """The active member whose verified email, trimmed and lowercased, has this SHA-256 (G-3); the digest is
        compared in the query and never stored or logged."""
        ...

    async def add(self, member: Member) -> None: ...
    async def save(self, member: Member, based_on: int) -> None: ...
    async def count_active_admins(self, org_id: uuid.UUID) -> int: ...
    async def active_admin_ids(self, org_id: uuid.UUID) -> Sequence[uuid.UUID]:
        """The active admins of the organization, by id (the people a sign-in notice goes to)."""
        ...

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

    async def lock_merged_into(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[Member]:
        """The import placeholders merged into the member (R32.3), oldest first, their rows locked for the rest of
        the unit (``FOR UPDATE``)."""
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

    async def unaccepted_for(self, org_id: uuid.UUID, email: str) -> Invitation | None:
        """The unaccepted invitation whose email has ``email``'s ``joining.email_key``, expired or not; an open one
        before an expired one (D437)."""
        ...

    async def add(self, invitation: Invitation) -> None:
        """Insert it; ``Conflict`` (``invitation-open``, naming the invitation that holds the email) when another
        unaccepted invitation of that email was stored first (``invitations_open_uq``)."""
        ...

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


@dataclass(frozen=True, slots=True)
class AgentsWithMembersAndDevices:
    """Agents read by id with the member each works for and the device each runs on. A member or device an agent
    names that is not found is absent, as from ``MemberRepository.get_many`` and ``DeviceRepository.get_many``."""

    agents: Mapping[uuid.UUID, Agent]
    members: Mapping[uuid.UUID, Member]
    devices: Mapping[uuid.UUID, Device]


class AgentRepository(Protocol):
    async def get(self, org_id: uuid.UUID, agent_id: uuid.UUID) -> Agent | None: ...
    async def get_many(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Agent]: ...
    async def get_many_with_members_and_devices(
        self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]
    ) -> AgentsWithMembersAndDevices:
        """Agents by id, each with its capabilities, its member and its device: what an answer names for a holder
        or an actor (``IdentityApi.references``)."""
        ...

    async def find(
        self,
        org_id: uuid.UUID,
        *,
        member_id: uuid.UUID | None,
        service_account_id: uuid.UUID | None,
        host_kind: str,
        device_id: uuid.UUID | None,
    ) -> Agent | None:
        """The agent of one member (or service account), host kind and device or connector, None for no device
        (R46.9); never found by its label."""
        ...

    async def add(self, agent: Agent) -> Agent:
        """Insert and answer the stored agent: ``agent``, or the one a concurrent first session stored for the same
        owner, host kind and device (``agents_owner_device_uq``, D559), whatever its label."""
        ...

    async def save(self, agent: Agent, based_on: int) -> None: ...
    async def list(
        self, org_id: uuid.UUID, page: PageRequest, *, member_id: uuid.UUID | None = None, moment: AsOf | None = None
    ) -> Page[Agent]:
        """The organization's agents, or one member's, oldest first; never a person's direct record (host kind
        ``direct``), which is the person herself (D726), so its pages and cursors skip it."""
        ...

    async def ids_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[uuid.UUID]]:
        """Each member's agent ids, by id, in one read, never the member's direct record; members with none are
        absent."""
        ...


class DeviceRepository(Protocol):
    async def get(self, org_id: uuid.UUID, device_id: uuid.UUID, *, moment: AsOf | None = None) -> Device | None: ...
    async def lock(self, org_id: uuid.UUID, device_id: uuid.UUID, *, shared: bool = False) -> Device | None:
        """The device, its row locked until the unit ends: ``FOR UPDATE``, or ``FOR SHARE`` when ``shared``. A
        revocation locks it first; a session start reads it shared, so the two run one after the other."""
        ...

    async def get_many(self, org_id: uuid.UUID, device_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Device]: ...
    async def find_by_install(
        self, org_id: uuid.UUID, member_id: uuid.UUID, install_id_hash: bytes
    ) -> Device | None: ...
    async def find_connector(self, org_id: uuid.UUID, member_id: uuid.UUID, client_id: str) -> Device | None: ...
    async def find_cloud(self, org_id: uuid.UUID, member_id: uuid.UUID, runner_platform: str) -> Device | None:
        """The member's active cloud device of one runner platform, the oldest when there are several."""
        ...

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
        moment: AsOf | None = None,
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

    async def lock_work_session(self, org_id: uuid.UUID, session_id: uuid.UUID, *, shared: bool) -> bool:
        """Lock the work session a session token belongs to until the unit ends (``FOR SHARE`` for a replay,
        ``FOR NO KEY UPDATE`` for the session's end) and answer whether it is still live. A replay that reissues a
        session token and the session's end then run one after the other, in either order: the end comes before
        the session's tokens in both, as the delegation does for a delegated token."""
        ...

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        member_id: uuid.UUID | None = None,
        kind: TokenKind | None = None,
        device_id: uuid.UUID | None = None,
        moment: AsOf | None = None,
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
    async def lock_shared(self, org_id: uuid.UUID, delegation_id: uuid.UUID) -> Delegation | None:
        """The delegation with its row ``FOR SHARE`` until the unit ends: a replay that reissues its token and its
        revocation (which updates the row first) then run one after the other, in either order."""
        ...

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
        moment: AsOf | None = None,
    ) -> Page[Delegation]: ...


class ServiceAccountRepository(Protocol):
    async def get(self, org_id: uuid.UUID, service_account_id: uuid.UUID) -> ServiceAccount | None: ...
    async def get_many(
        self, org_id: uuid.UUID, service_account_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, ServiceAccount]: ...
    async def add(self, account: ServiceAccount) -> None: ...
    async def save(self, account: ServiceAccount, based_on: int) -> None: ...
    async def list(
        self, org_id: uuid.UUID, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[ServiceAccount]: ...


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


class PendingSignInStore(Protocol):
    """``console_pending_sign_ins`` (D160): a sign-in with its identity and no organization yet, outside any
    organization like the login attempts (no tenant policy). ``find`` runs in resolver units; ``take`` runs in the
    unit of the organization the person chose, together with the console session it opens, so a choice is single use.
    The organizations to choose from are the identity's (``MemberIdentityRepository.memberships_for_identity``)."""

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


class ConnectorRevocationStore(Protocol):
    """``connector_revocations``: the watermark per member and OAuth client (C-SE-04)."""

    async def put(self, org_id: uuid.UUID, member_id: uuid.UUID, mcp_client_id: str, not_before: dt.datetime) -> None:
        """Insert or move the watermark forward (a later ``not_before`` wins; an earlier one changes nothing)."""
        ...

    async def not_before(self, org_id: uuid.UUID, member_id: uuid.UUID, mcp_client_id: str) -> dt.datetime | None: ...

    async def delete_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """Erasure: the member's watermarks go (an erased member signs in nowhere, so none has a use left); answers
        how many."""
        ...


class RunnerSubjectStore(Protocol):
    """``runner_member_subjects``: the subject a cloud runner's workload token carries for a member (C-BE-10)."""

    async def delete_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """Erasure: every subject that names the member goes, as their sign-in identities lose theirs; answers how
        many."""
        ...


@dataclass(frozen=True, slots=True)
class MergeCounts:
    """What merging a placeholder moves (openapi ``MemberMergePreview.counts``)."""

    imported_records: int = 0
    items: int = 0
    plans: int = 0
    lessons: int = 0
    lessons_unconfirmed: int = 0
    """Of ``lessons``, those no person has confirmed yet (not shared): the merge confirms none of them."""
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


class SummaryNames(Protocol):
    """The names a person confirmation's summary reads its ids by (ADR 0047): for every id of a kind in
    ``NAMED_KINDS``, its record's name, the part a person or an agent chose apart from baton's own words
    (``Name``), only where ``principal`` may read that record by the rule its own reads follow; an id it may not
    read, or that names nothing in the organization, is left out and stays the id."""

    async def of(self, principal: Principal, ids: Collection[str]) -> Mapping[str, Name]: ...


class RecordNames(Protocol):
    """What a person confirmation's summary asks the other contexts (bound in ``bindings``): the names of their
    records of one kind (a TypeID prefix: ``prj``, ``mst``, ``ini``, ``run``, ``stp``, ``ses``, ``lan``, ``res``,
    ``chk``) that ``principal`` may read, by id, each with the part a person or an agent chose apart from baton's
    own words (``Name``); the others are left out."""

    kinds: frozenset[str]

    async def names(self, principal: Principal, kind: str, ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Name]: ...


class TeamHandover(Protocol):
    """What a team removal's preview asks the portfolio (bound in ``bindings``): the projects where a member keeps
    the right to work through a grant of their own, and the contract's ``WorkToHandOver`` of members in projects."""

    async def projects_kept_by_grant(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> frozenset[uuid.UUID]: ...
    async def work_to_hand_over(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], project_ids: Collection[uuid.UUID]
    ) -> Mapping[str, object]: ...


class AccessRestored(StrEnum):
    """What applying again a grant or a team change a restore lost did (``baton-server revocations reapply``)."""

    APPLIED = "applied"
    NO_RECEIVER = "no receiver"
    """Applied; the member lost the right to work, and nobody in the restored database could take their work."""
    ALREADY = "already"
    ABSENT = "absent"
    LAST_LEAD = "last lead"
    """Left as it is: the member is the team's only lead in the restored database."""


class RestoredGrants(Protocol):
    """What applying again the grant and team changes a restore lost asks the portfolio (bound in ``bindings``): the
    grant lowered or removed as the system (never added or raised), and where a member may work."""

    async def lower_after_restore(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        member_id: uuid.UUID,
        role: ProjectRole | None,
        receiver_id: uuid.UUID | None,
    ) -> AccessRestored: ...
    async def works_in(self, org_id: uuid.UUID, member_id: uuid.UUID) -> frozenset[uuid.UUID]: ...


class MemberNotices(Protocol):
    """Tell people of a change made to them (R59.2, R59.5), in their inbox, in the open unit."""

    async def tell(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, summary: str, ref_type: str, ref_id: str
    ) -> None: ...


class OpenNotices(Protocol):
    """Who still holds an open inbox notice of ``MemberNotices``, read in the open unit."""

    async def holders(self, org_id: uuid.UUID, *, summary: str, ref_type: str, ref_id: str) -> frozenset[uuid.UUID]:
        """The members with an open notice saying ``summary`` about the record; another notice about it, or one
        marked done, does not count."""
        ...


class PersonConfirmationRepository(Protocol):
    """``person_confirmations`` (ADR 0047): written once, decided once, used once; every change conditional."""

    async def add(self, confirmation: PersonConfirmation) -> None: ...
    async def get(self, org_id: uuid.UUID, confirmation_id: uuid.UUID) -> PersonConfirmation | None: ...
    async def lock(self, org_id: uuid.UUID, confirmation_id: uuid.UUID) -> PersonConfirmation | None:
        """The confirmation with its row ``FOR UPDATE`` until the unit ends."""
        ...

    async def count_pending(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """The member's pending, unexpired confirmations, counted under the member row's lock."""
        ...

    async def pending_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[PersonConfirmation]: ...
    async def decide(
        self, org_id: uuid.UUID, confirmation_id: uuid.UUID, *, approved: bool
    ) -> PersonConfirmation | None:
        """Approve or decline a pending, unexpired one; None when it was decided, expired or unknown."""
        ...

    async def use(self, org_id: uuid.UUID, confirmation_id: uuid.UUID) -> bool:
        """Mark an approved, unexpired one used; False for any other."""
        ...


# -- organization sign-in (ADR 0049, R61; data-model.md "Organization sign-in") -------------------------------------
# The stored rows of an organization's provider, its tests and group mappings, its verified domains, the identities
# that link members to sign-ins, identity links, the sign-in policy with its break-glass admins, and the broker's
# codes. Lookups that run before the organization is known go through baton_sign_in_route and
# baton_memberships_for_identity in resolver units; broker codes have no row-level security.


@dataclass(frozen=True, slots=True)
class StoredProvider:
    """An organization's provider as stored: the aggregate, and what only the row keeps."""

    provider: IdentityProvider
    created_by_member_id: uuid.UUID
    created_at: dt.datetime
    mappings_version: int
    """``putGroupMappings``'s version, apart from the provider's own ``version``."""
    settings: ProviderSettings | None = None
    """The row's settings, which a removed provider keeps (its ``live`` is None once its secret is wiped)."""

    @property
    def kind(self) -> ProviderKind:
        live = self.provider.live
        if live is not None:
            return live.settings.kind
        if self.settings is None:
            raise ValueError("a stored provider names its kind")
        return self.settings.kind


class IdentityProviderRepository(Protocol):
    """``identity_providers`` (tracked in history): at most one provider that is not removed per organization.

    Secrets are written as given: resealing a staged secret under the live field when staged settings become live
    (``IdentityProvider.reseal_staged_secret``) is the secret store's, before ``save``. A removed provider keeps its
    last settings in the row (they are not null) and loses both secrets; it reads with ``live`` None."""

    async def get(
        self, org_id: uuid.UUID, provider_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> StoredProvider | None: ...
    async def current(self, org_id: uuid.UUID) -> StoredProvider | None:
        """The organization's provider that is not removed (``identity_providers_one_uq``), or None."""
        ...

    async def lock(self, org_id: uuid.UUID, provider_id: uuid.UUID) -> StoredProvider | None:
        """The provider, its row ``FOR UPDATE`` until the unit ends (a test's result applies staged settings)."""
        ...

    async def list(
        self, org_id: uuid.UUID, page: PageRequest, *, include_removed: bool = False, moment: AsOf | None = None
    ) -> Page[StoredProvider]:
        """By ``created_at``, then id (``listIdentityProviders``)."""
        ...

    async def add(self, provider: IdentityProvider, *, created_by_member_id: uuid.UUID) -> None:
        """Insert; ``Conflict`` (``transition-not-allowed``) when the organization has a provider that is not
        removed. The insert runs in a savepoint, so the unit stays usable after the refusal."""
        ...

    async def save(self, provider: IdentityProvider, based_on: int) -> None:
        """Every column the aggregate holds, guarded by ``version``: ``StaleVersion`` when the row moved."""
        ...


class ProviderTestState(StrEnum):
    WAITING_FOR_SIGN_IN = "waiting_for_sign_in"
    PASSED = "passed"
    FAILED = "failed"
    EXPIRED = "expired"


@dataclass(frozen=True, slots=True)
class ProviderTest:
    """A test sign-in of a provider's live or staged settings (``identity_provider_tests``, not tracked, deleted 24
    hours after it ended, or after it started when its sign-in never came back). ``steps``, ``arrived`` and ``would``
    are the contract's ``IdentityProviderTest`` members as JSON values; ``arrived`` holds the admin's claims (personal
    data)."""

    org_id: uuid.UUID
    id: uuid.UUID
    provider_id: uuid.UUID
    of: SettingsUnderTest
    provider_version: int
    started_by_member_id: uuid.UUID
    state: ProviderTestState = ProviderTestState.WAITING_FOR_SIGN_IN
    steps: tuple[Mapping[str, Any], ...] = ()
    arrived: Mapping[str, Any] | None = None
    would: Mapping[str, Any] | None = None
    applied: bool = False
    started_at: dt.datetime | None = None
    """None on ``add``: the database's ``now()``."""
    ended_at: dt.datetime | None = None


class ProviderTestStore(Protocol):
    async def add(self, test: ProviderTest) -> None: ...
    async def delete_started_by(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """Erasure: the tests an admin started, which hold their own sign-in claims; answers how many went."""
        ...

    async def get(self, org_id: uuid.UUID, test_id: uuid.UUID) -> ProviderTest | None: ...
    async def latest(self, org_id: uuid.UUID, provider_id: uuid.UUID) -> ProviderTest | None:
        """The provider's newest test (``IdentityProvider.last_test``), by ``started_at`` then id."""
        ...

    async def waiting_since(self, org_id: uuid.UUID, before: dt.datetime, limit: int) -> list[ProviderTest]:
        """The tests still waiting for their sign-in that started at or before ``before``, oldest first, at most
        ``limit``: the hourly sign-in job expires them."""
        ...

    async def finish(
        self,
        org_id: uuid.UUID,
        test_id: uuid.UUID,
        *,
        state: ProviderTestState,
        steps: Sequence[Mapping[str, Any]],
        arrived: Mapping[str, Any] | None = None,
        would: Mapping[str, Any] | None = None,
        applied: bool = False,
    ) -> ProviderTest | None:
        """End a waiting test once, at the database's ``now()``; None when it ended already or is unknown (a replayed
        callback). ``state`` is passed, failed or expired."""
        ...


@dataclass(frozen=True, slots=True)
class StoredGroupMapping:
    """A provider group mapped to a team (``identity_group_mappings``); ``id`` names it in ``team_members``."""

    id: uuid.UUID
    provider_id: uuid.UUID
    group_value: str
    team_id: uuid.UUID
    role: TeamRole
    group_name: str | None = None
    created_at: dt.datetime | None = None

    @property
    def mapping(self) -> GroupMapping:
        return GroupMapping(self.group_value, self.team_id, self.role)


class GroupMappingStore(Protocol):
    async def list(
        self, org_id: uuid.UUID, provider_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[StoredGroupMapping]:
        """The provider's mappings by group, then team id, then id; the answer's order by team name is the caller's
        (it reads the team names to answer them)."""
        ...

    async def replace(
        self, org_id: uuid.UUID, provider_id: uuid.UUID, mappings: Sequence[StoredGroupMapping], *, based_on: int
    ) -> int:
        """Make ``mappings`` the provider's whole set and answer the new ``mappings_version``: guarded by
        ``identity_providers.mappings_version`` (``StaleVersion``); a mapping whose group and team stay keeps its id
        (its memberships keep their ``mapping_id``) and takes the new role and name; one that goes is deleted (its
        memberships keep source ``mapping`` with ``mapping_id`` null). At most 200, and a group once per team
        (``ValidationFailed``)."""
        ...


class DomainStatus(StrEnum):
    PENDING = "pending"
    VERIFIED = "verified"
    FAILING = "failing"
    LAPSED = "lapsed"


@dataclass(frozen=True, slots=True)
class VerifiedDomain:
    """An email domain an organization claims (``verified_domains``, tracked except ``last_checked_at``). ``domain``
    is kept lowercase, in the form ``joining.email_domain`` answers; ``challenge`` is the TXT record's token."""

    org_id: uuid.UUID
    id: uuid.UUID
    domain: str
    challenge: str
    status: DomainStatus = DomainStatus.PENDING
    join: bool = False
    verified_at: dt.datetime | None = None
    last_checked_at: dt.datetime | None = None
    failing_since: dt.datetime | None = None
    removed_at: dt.datetime | None = None
    created_at: dt.datetime | None = None
    version: int = 1


@dataclass(frozen=True, slots=True)
class SignInRoute:
    """Where ``baton_sign_in_route`` routes an email's domain: the organization and its provider, which is on."""

    org_id: uuid.UUID
    slug: str
    provider_id: uuid.UUID


class VerifiedDomainRepository(Protocol):
    async def get(
        self, org_id: uuid.UUID, domain_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> VerifiedDomain | None: ...
    async def list(self, org_id: uuid.UUID, page: PageRequest, *, moment: AsOf | None = None) -> Page[VerifiedDomain]:
        """The domains that are not removed, by domain, then id (``listVerifiedDomains``)."""
        ...

    async def add(self, domain: VerifiedDomain) -> None:
        """Insert; ``Conflict`` (``transition-not-allowed``) when the organization claims the domain already."""
        ...

    async def save(self, domain: VerifiedDomain, based_on: int) -> None:
        """Guarded by ``version`` (``StaleVersion``); ``Conflict`` (``domain-taken``, naming no organization) when
        another organization of the deployment verified the domain."""
        ...

    async def record_check(self, org_id: uuid.UUID, domain_id: uuid.UUID) -> None:
        """``last_checked_at`` at the database's ``now()``: no version, no journal entry (the daily check)."""
        ...

    async def due(self, org_id: uuid.UUID, checked_before: dt.datetime) -> Sequence[VerifiedDomain]:
        """The domains that are not removed and were not looked up since ``checked_before``, never-checked first."""
        ...

    async def joinable(self, org_id: uuid.UUID) -> frozenset[str]:
        """The verified (or failing) domains with join on, for ``joining``."""
        ...

    async def route(self, domain: str) -> SignInRoute | None:
        """``baton_sign_in_route`` in a resolver unit; ``domain`` already lowercase, as ``email_domain`` answers."""
        ...


class LinkedVia(StrEnum):
    SIGN_IN = "sign_in"
    INVITATION = "invitation"
    DOMAIN = "domain"
    GROUP = "group"
    LINK = "link"
    BOOTSTRAP = "bootstrap"
    BACKFILL = "backfill"


class UnlinkReason(StrEnum):
    ADMIN = "admin"
    PROVIDER_REMOVED = "provider_removed"
    ERASED = "erased"


@dataclass(frozen=True, slots=True)
class MemberIdentity:
    """A provider identity linked to a member (``member_identities``, tracked except ``last_sign_in_at``):
    ``provider_id`` None is the deployment provider; issuer, subject and pairwise subject are null once erased,
    the subject hash stays (``providers.identity_key``)."""

    org_id: uuid.UUID
    id: uuid.UUID
    member_id: uuid.UUID
    provider_id: uuid.UUID | None
    issuer: str | None
    subject: str | None
    subject_hash: bytes
    linked_via: LinkedVia
    pairwise_sub: str | None = None
    linked_at: dt.datetime | None = None
    """None on ``add``: the database's ``now()``."""
    last_sign_in_at: dt.datetime | None = None
    unlinked_at: dt.datetime | None = None
    unlinked_reason: UnlinkReason | None = None

    @property
    def linked(self) -> bool:
        return self.unlinked_at is None


@dataclass(frozen=True, slots=True)
class IdentityMembership:
    """An active person membership of a deployment provider identity (``baton_memberships_for_identity``), with the
    organization's provider while it is on (None otherwise)."""

    org_id: uuid.UUID
    member_id: uuid.UUID
    slug: str
    name: str
    provider_id: uuid.UUID | None


class MemberIdentityRepository(Protocol):
    async def find(
        self, org_id: uuid.UUID, provider_id: uuid.UUID | None, issuer: str, subject: str
    ) -> MemberIdentity | None:
        """The linked identity of this provider (None: the deployment provider), issuer and subject
        (``member_identities_uq``), or None."""
        ...

    async def get(self, org_id: uuid.UUID, identity_id: uuid.UUID) -> MemberIdentity | None: ...
    async def of_member(
        self, org_id: uuid.UUID, member_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[MemberIdentity]:
        """The member's linked identities by ``linked_at``, then id (``listMemberIdentities``)."""
        ...

    async def of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[MemberIdentity]]:
        """Each member's linked identities, in one read, as ``of_member`` orders them; members with none are absent."""
        ...

    async def add(self, identity: MemberIdentity) -> bool:
        """Link it; False when this provider, issuer and subject are linked already (a concurrent first sign-in won),
        in a savepoint, so the unit stays usable."""
        ...

    async def unlink(self, org_id: uuid.UUID, identity_id: uuid.UUID, reason: UnlinkReason) -> MemberIdentity | None:
        """Unlink a linked identity at the database's ``now()`` and answer it; ``erased`` clears its issuer, subject
        and pairwise subject too. None when it was not linked."""
        ...

    async def unlink_for_provider(
        self, org_id: uuid.UUID, provider_id: uuid.UUID, reason: UnlinkReason = UnlinkReason.PROVIDER_REMOVED
    ) -> Sequence[MemberIdentity]:
        """Unlink every linked identity of the provider (a removed provider); answers them."""
        ...

    async def erase_for_member(
        self, org_id: uuid.UUID, member_id: uuid.UUID
    ) -> Sequence[tuple[uuid.UUID, uuid.UUID | None]]:
        """Erasure: every identity of the member, linked or not, loses its issuer, subject and pairwise subject, is
        unlinked as ``erased``, and its subject hash becomes 32 random bytes, so nothing recomputes it from an issuer
        and a subject (D382); answers each identity's id and provider, by id. Run before
        ``MemberRepository.erase_history``, which refuses while an identity still names the member."""
        ...

    async def provider_times(
        self, org_id: uuid.UUID, provider_id: uuid.UUID, *, member_ids: Collection[uuid.UUID] | None = None
    ) -> Mapping[uuid.UUID, ProviderIdentityTimes]:
        """What the suspension window reads (D303, D328), for each member with a linked identity at the provider (of
        ``member_ids`` when given): the latest ``last_sign_in_at`` and ``linked_at`` of their identities there, and
        the latest ``last_sign_in_at`` of their deployment provider identity."""
        ...

    async def record_sign_in(self, org_id: uuid.UUID, identity_id: uuid.UUID) -> None:
        """``last_sign_in_at`` at the database's ``now()`` (D308): no version, no journal entry."""
        ...

    async def memberships_for_identity(self, issuer: str, subject: str) -> Sequence[IdentityMembership]:
        """``baton_memberships_for_identity`` in a resolver unit: by organization name, slug, then id."""
        ...


class LinkState(StrEnum):
    OPEN = "open"
    USED = "used"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass(frozen=True, slots=True)
class IdentityLink:
    """A link an admin sent a member to move them to the organization's provider (``identity_links``, tracked; 7 days
    at most). Every change is conditional on the link being open."""

    org_id: uuid.UUID
    id: uuid.UUID
    member_id: uuid.UUID
    provider_id: uuid.UUID
    created_by_member_id: uuid.UUID
    reason_text_id: uuid.UUID
    expires_at: dt.datetime
    state: LinkState = LinkState.OPEN
    created_at: dt.datetime | None = None
    """None on ``add``: the database's ``now()``."""
    used_at: dt.datetime | None = None
    identity_id: uuid.UUID | None = None


class IdentityLinkRepository(Protocol):
    async def add(self, link: IdentityLink) -> bool:
        """Insert an open link; False when the member has an open link to this provider (``identity_links_open_uq``),
        in a savepoint, so the unit stays usable."""
        ...

    async def get(
        self, org_id: uuid.UUID, link_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> IdentityLink | None: ...
    async def list(
        self, org_id: uuid.UUID, page: PageRequest, *, state: LinkState | None = None, moment: AsOf | None = None
    ) -> Page[IdentityLink]:
        """By ``created_at`` newest first, then id (``listIdentityLinks``)."""
        ...

    async def use(self, org_id: uuid.UUID, link_id: uuid.UUID, identity_id: uuid.UUID) -> IdentityLink | None:
        """Mark an open link that has not expired by the database's ``now()`` used, with the identity it recorded,
        which must be linked to the link's member at the link's provider; answers it, or None for any other (single
        use)."""
        ...

    async def revoke(self, org_id: uuid.UUID, link_id: uuid.UUID) -> bool: ...
    async def revoke_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[uuid.UUID]: ...
    async def revoke_for_provider(self, org_id: uuid.UUID, provider_id: uuid.UUID) -> Sequence[uuid.UUID]: ...
    async def expire_due(self, org_id: uuid.UUID) -> Sequence[uuid.UUID]:
        """The open links whose ``expires_at`` passed by the database's ``now()`` become expired; answers them."""
        ...

    async def erase_reasons_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """Erasure: the reason of every link that moves the member, which names the person it moves, loses its body
        and salt (``erased_at`` set, the commitment kept), as the retention erases the reason of a link it deletes. A
        reason one request gave several people's links goes for all of them (D706). The links stay, holding ids only;
        answers how many texts were erased."""
        ...


@dataclass(frozen=True, slots=True)
class SignInPolicy:
    """An organization's sign-in policy (``organizations.sign_in_*``) and its break-glass admins
    (``break_glass_admins``), by the time they were named, then member id."""

    required: bool
    suspend_after_days: int
    version: int
    required_since: dt.datetime | None
    break_glass_admins: tuple[uuid.UUID, ...] = ()


class SignInPolicyRepository(Protocol):
    async def get(self, org_id: uuid.UUID, *, moment: AsOf | None = None) -> SignInPolicy | None: ...
    async def forget_break_glass_admin(self, org_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        """Erasure: the member is no break-glass admin any more (no version: the policy's own writes keep theirs);
        True when they were one."""
        ...

    async def save(self, org_id: uuid.UUID, policy: SignInPolicy, based_on: int) -> None:
        """Write the policy with ``policy.version``, guarded by ``sign_in_policy_version`` (``StaleVersion``), and
        make ``policy.break_glass_admins`` the whole set (an admin who stays keeps when they were named). The
        organization's own ``version`` does not change."""
        ...


@dataclass(frozen=True, slots=True)
class BrokerCode:
    """A code the sign-in broker issued for an MCP sign-in (``broker_codes``): ids, a nonce, the PKCE challenge, the
    redirect address and ``auth_time``, never an email or a name; at most 60 seconds, ``auth_time`` at most
    ``created_at``."""

    code_hash: bytes
    org_id: uuid.UUID
    member_id: uuid.UUID
    nonce: str
    code_challenge: str
    redirect_uri: str
    auth_time: dt.datetime
    created_at: dt.datetime
    expires_at: dt.datetime


class BrokerCodeStore(Protocol):
    """``broker_codes`` (no row-level security: the code is redeemed before the organization is known)."""

    async def put(self, code: BrokerCode) -> None:
        """Insert the row as given; the cap of 1,000 live codes raises ``Unavailable``."""
        ...

    async def redeem(self, code_hash: bytes) -> BrokerCode | None:
        """``DELETE … WHERE code_hash = … AND expires_at > now() RETURNING …``: the code once, None when unknown,
        redeemed already or expired."""
        ...
