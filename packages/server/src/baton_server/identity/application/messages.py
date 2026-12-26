"""Identity's commands and queries on pyfly's buses, shared by REST and MCP (R11.3).

Each carries the caller first (none for the public device flow and console sign-in); the controller builds it from
the request with ids already decoded from their TypeIDs. Versioned writes carry ``based_on``, the version of
``If-Match``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from pyfly.cqrs import Command, Query

from baton_server.identity.application.accounts import DelegationView
from baton_server.identity.application.confirmations import ConfirmationView
from baton_server.identity.application.device_login import DeviceCode, IssuedDeviceToken
from baton_server.identity.application.outbound import ClientNetwork
from baton_server.identity.application.people import MergePreview
from baton_server.identity.application.ports import MergeCounts
from baton_server.identity.application.teams import TeamView
from baton_server.identity.application.tokens import TokenSecret
from baton_server.identity.application.views import (
    ApprovalView,
    ChosenView,
    MeView,
    PendingSignInView,
    SignedInView,
    SignInChoicesView,
    TestedView,
)
from baton_server.identity.application.work_profiles import AwayPeriods, MemberProfile
from baton_server.identity.domain.accounts import Delegation, ServiceAccount
from baton_server.identity.domain.availability import AwayPeriod
from baton_server.identity.domain.console import LoginStart
from baton_server.identity.domain.devices import Agent, Device
from baton_server.identity.domain.organization import Member, Organization, SurfaceContact
from baton_server.identity.domain.teams import Invitation, TeamMembership, TeamRole
from baton_server.identity.domain.tokens import Token, TokenKind
from baton_server.journal.application.api import AsOf, TextView
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, Scope, Surface

__all__ = ["MergeCounts"]

# -- the caller and the organization ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class GetMe(Query[MeView]):
    principal: Principal
    csrf: str | None = None
    """The console's CSRF cookie as the request sent it; answered back only when it matches the session."""


@dataclass(frozen=True)
class GetOrganization(Query[Organization]):
    principal: Principal
    moment: AsOf | None = None


@dataclass(frozen=True)
class UpdateOrganization(Command[Organization]):
    principal: Principal
    based_on: int | None
    reason: str
    name: str | None = None
    retention_months: int | None = None
    stale_end_minutes: int | None = None
    idle_after_minutes: int | None = None
    member_auto_join_group: str | None = None
    member_auto_join_group_given: bool = False
    surfaces: Mapping[Surface, bool] = field(default_factory=dict[Surface, bool])
    legal_hold: bool | None = None
    legal_hold_reason: str | None = None
    privacy_notice: Mapping[str, str] | None = None
    surface_contact: tuple[SurfaceContact, str | None] | None = None
    """Whom a ``surface-disabled`` refusal names, and its text, as the admin sent them (R38.25)."""


# -- teams -----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ListTeams(Query[Page[TeamView]]):
    principal: Principal
    page: PageRequest
    moment: AsOf | None = None


@dataclass(frozen=True)
class PreviewTeamMemberRemoval(Query[Mapping[str, object]]):
    principal: Principal
    team_id: uuid.UUID
    member_id: uuid.UUID
    moment: AsOf | None = None


@dataclass(frozen=True)
class GetTeam(Query[TeamView]):
    principal: Principal
    team_id: uuid.UUID
    moment: AsOf | None = None


@dataclass(frozen=True)
class CreateTeam(Command[TeamView]):
    principal: Principal
    name: str
    leads: tuple[uuid.UUID, ...] | None = None


@dataclass(frozen=True)
class UpdateTeam(Command[TeamView]):
    principal: Principal
    team_id: uuid.UUID
    based_on: int | None
    name: str | None = None
    archived: bool | None = None


@dataclass(frozen=True)
class AddTeamMember(Command[TeamMembership]):
    principal: Principal
    team_id: uuid.UUID
    member_id: uuid.UUID
    role: TeamRole
    reason: str | None = None
    """Why a lead or member becomes a viewer, required when that moves open work (D200)."""
    work_to: uuid.UUID | None = None
    """Who takes the open work a change to viewer moves; the caller by default."""


@dataclass(frozen=True)
class RemoveTeamMember(Command[uuid.UUID]):
    """Answers the handoff that moves the member's open work (D146)."""

    principal: Principal
    team_id: uuid.UUID
    member_id: uuid.UUID
    reason: str | None = None
    work_to: uuid.UUID | None = None


# -- members and invitations -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ListMembers(Query[Page[MemberProfile]]):
    principal: Principal
    page: PageRequest
    status: str | None = None
    team_id: uuid.UUID | None = None
    name_prefix: str | None = None
    moment: AsOf | None = None


@dataclass(frozen=True)
class FindMemberByEmail(Query[Page[MemberProfile]]):
    """``findMemberByEmail`` (D254): the active member whose whole email is ``email``, as a page of at most one."""

    principal: Principal
    email: str


@dataclass(frozen=True)
class GetMember(Query[MemberProfile]):
    principal: Principal
    member_id: uuid.UUID
    moment: AsOf | None = None


@dataclass(frozen=True)
class SetMemberWork(Command[MemberProfile]):
    principal: Principal
    member_id: uuid.UUID
    based_on: int | None
    capacity: int | None = None
    capabilities: Sequence[str] | None = None


@dataclass(frozen=True)
class ListAwayPeriods(Query[AwayPeriods]):
    principal: Principal
    member_id: uuid.UUID
    page: PageRequest
    from_day: dt.date | None = None
    moment: AsOf | None = None


@dataclass(frozen=True)
class AddAwayPeriod(Command[tuple[AwayPeriod, TextView | None]]):
    principal: Principal
    member_id: uuid.UUID
    starts_on: dt.date
    ends_on: dt.date
    note: str | None = None


@dataclass(frozen=True)
class RemoveAwayPeriod(Command[None]):
    principal: Principal
    member_id: uuid.UUID
    period_id: uuid.UUID


@dataclass(frozen=True)
class UpdateMember(Command[Member]):
    principal: Principal
    member_id: uuid.UUID
    based_on: int | None
    org_role: OrgRole | None = None
    display_name: str | None = None
    time_zone: str | None = None


@dataclass(frozen=True)
class UpdateMe(Command[MeView]):
    """updateMe: the caller's own name and time zone, from the console (ADR 0042)."""

    principal: Principal
    based_on: int | None
    display_name: str | None = None
    time_zone: str | None = None


@dataclass(frozen=True)
class DeactivateMember(Command[Member]):
    principal: Principal
    member_id: uuid.UUID
    reason: str
    successor_id: uuid.UUID | None = None


@dataclass(frozen=True)
class ReactivateMember(Command[Member]):
    principal: Principal
    member_id: uuid.UUID


@dataclass(frozen=True)
class PreviewMemberMerge(Query[MergePreview]):
    principal: Principal
    member_id: uuid.UUID
    into_id: uuid.UUID


@dataclass(frozen=True)
class MergeMember(Command[Member]):
    principal: Principal
    member_id: uuid.UUID
    into_id: uuid.UUID
    reason: str


@dataclass(frozen=True)
class ListInvitations(Query[Page[Invitation]]):
    principal: Principal
    page: PageRequest


@dataclass(frozen=True)
class CreateInvitation(Command[Invitation]):
    principal: Principal
    email: str
    org_role: OrgRole = OrgRole.MEMBER
    team_id: uuid.UUID | None = None
    team_role: TeamRole | None = None


@dataclass(frozen=True)
class DeleteInvitation(Command[None]):
    principal: Principal
    invitation_id: uuid.UUID


# -- service accounts and delegations --------------------------------------------------------------------------------


@dataclass(frozen=True)
class ListServiceAccounts(Query[Page[ServiceAccount]]):
    principal: Principal
    page: PageRequest
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class CreateServiceAccount(Command[ServiceAccount]):
    principal: Principal
    name: str


@dataclass(frozen=True)
class UpdateServiceAccount(Command[ServiceAccount]):
    principal: Principal
    service_account_id: uuid.UUID
    based_on: int | None
    active: bool
    reason: str


@dataclass(frozen=True)
class CreateServiceAccountToken(Command[TokenSecret]):
    principal: Principal
    service_account_id: uuid.UUID
    scopes: frozenset[Scope]
    expires_in_days: int
    project_ids: frozenset[uuid.UUID] | None = None


@dataclass(frozen=True)
class ListDelegations(Query[Page[Delegation]]):
    principal: Principal
    page: PageRequest
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class CreateDelegation(Command[DelegationView]):
    principal: Principal
    service_account_id: uuid.UUID
    scopes: frozenset[Scope]
    project_ids: frozenset[uuid.UUID]
    expires_in_days: int


@dataclass(frozen=True)
class RevokeDelegation(Command[DelegationView]):
    principal: Principal
    delegation_id: uuid.UUID


@dataclass(frozen=True)
class CreateDelegatedToken(Command[TokenSecret]):
    principal: Principal
    delegation_id: uuid.UUID


# -- agents, devices and tokens --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ListAgents(Query[Page[Agent]]):
    principal: Principal
    page: PageRequest
    member_id: uuid.UUID | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class UpdateAgent(Command[Agent]):
    principal: Principal
    agent_id: uuid.UUID
    based_on: int | None
    label: str | None = None
    capabilities: tuple[str, ...] | None = None
    surfaces: tuple[str, ...] | None = None
    capacity: int | None = None


@dataclass(frozen=True)
class ListDevices(Query[Page[Device]]):
    principal: Principal
    page: PageRequest
    member_id: uuid.UUID | None = None
    status: str | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class GetDevice(Query[Device]):
    principal: Principal
    device_id: uuid.UUID
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class UpdateDevice(Command[Device]):
    principal: Principal
    device_id: uuid.UUID
    based_on: int | None
    name: str


@dataclass(frozen=True)
class RevokeDevice(Command[Device]):
    principal: Principal
    device_id: uuid.UUID
    reason: str
    lost: bool = False


@dataclass(frozen=True)
class ListTokens(Query[Page[Token]]):
    principal: Principal
    page: PageRequest
    device_id: uuid.UUID | None = None
    kind: TokenKind | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class RevokeToken(Command[Token]):
    principal: Principal
    token_id: uuid.UUID
    reason: str
    compromised: bool = False
    usable_from: dt.datetime | None = None


@dataclass(frozen=True)
class RotateToken(Command[TokenSecret]):
    principal: Principal


@dataclass(frozen=True)
class CreateConnectorToken(Command[TokenSecret]):
    principal: Principal
    name: str
    scopes: frozenset[Scope]
    project_ids: frozenset[uuid.UUID] | None = None


@dataclass(frozen=True)
class ReissueToken(Command[TokenSecret]):
    """A replay of a token-issuing call under the same key (D54): revoke the token issued then, issue a successor."""

    principal: Principal
    token_id: uuid.UUID


# -- the device flow (RFC 8628) --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RequestDeviceCode(Command[DeviceCode]):
    request_id: str
    device_name: str
    platform: str
    install_id_hash: str
    network: ClientNetwork
    os_version: str | None = None
    organization: str | None = None
    purpose: str = "device"


@dataclass(frozen=True)
class PollDeviceToken(Command[IssuedDeviceToken]):
    request_id: str
    device_code: str


@dataclass(frozen=True)
class GetDeviceApproval(Query[ApprovalView]):
    principal: Principal
    user_code: str


@dataclass(frozen=True)
class ApproveDevice(Command[None]):
    principal: Principal
    user_code: str
    approve: bool
    device_name: str | None = None


# -- the console sign-in through the backend for frontend ------------------------------------------------------------


@dataclass(frozen=True)
class StartConsoleLogin(Command[LoginStart]):
    """Answers the provider URL to redirect to and the browser secret the login cookie keeps until the callback."""

    request_id: str
    return_to: str | None = None
    step_up: bool = False
    organization: str | None = None
    """The slug of the organization to sign in to, which skips the chooser (D160)."""
    login_hint: str | None = field(default=None, repr=False)
    """The email the person typed: routes by its verified domain and is passed on (personal data)."""
    deployment: bool = False
    """``provider=deployment``: the deployment provider, whatever the routing would pick."""
    session_cookie: str | None = field(default=None, repr=False)
    """The browser's console cookie: a step-up goes to the provider its session came through."""


@dataclass(frozen=True)
class CompleteConsoleLogin(Command[SignedInView | PendingSignInView | TestedView]):
    """A console session, or a pending sign-in when the person is an active member of several organizations and the
    login named none (D160), or a provider test's result (D346)."""

    request_id: str
    code: str
    state: str
    replaces_cookie: str | None = field(default=None, repr=False)
    """The browser's console cookie: the session a step-up sign-in replaces, and the session a link's or a provider
    test's callback must belong to the attempt's member."""
    browser: str | None = field(default=None, repr=False)
    """The login cookie: the browser secret of the attempt, without which the callback goes on in no browser."""
    error: str | None = None
    """The provider's ``error`` parameter: it refuses the sign-in; a test records it as its failed sign-in step."""
    iss: str | None = None
    """RFC 9207's ``iss`` of the authorization response."""


@dataclass(frozen=True)
class ListSignInOrganizations(Query[SignInChoicesView]):
    request_id: str
    pending_cookie: str | None = field(repr=False)


@dataclass(frozen=True)
class ChooseSignInOrganization(Command[ChosenView]):
    request_id: str
    pending_cookie: str | None = field(repr=False)
    csrf: str | None = field(repr=False)
    slug: str


@dataclass(frozen=True)
class EndConsoleSession(Command[None]):
    principal: Principal


# -- person confirmations of the device CLI (ADR 0047) ---------------------------------------------------------------


@dataclass(frozen=True)
class GetPersonConfirmation(Query[ConfirmationView]):
    principal: Principal
    confirmation_id: uuid.UUID


@dataclass(frozen=True)
class ApprovePersonConfirmation(Command[ConfirmationView]):
    principal: Principal
    confirmation_id: uuid.UUID


@dataclass(frozen=True)
class DeclinePersonConfirmation(Command[ConfirmationView]):
    principal: Principal
    confirmation_id: uuid.UUID
