"""Identity's command and query handlers on pyfly's buses.

Commands of an authenticated caller run in the unit the command gateway opened (READ COMMITTED, the idempotency key
in the same transaction, the retry around the whole unit); each handler's ``@transactional`` joins it. Queries run
read-only. The public device flow and the console sign-in have no caller yet: their handlers open their own units,
a resolver unit first (no organization set, only the definer lookups and the tables without row-level security
answer) and then one in the organization the lookup found, and the provider's code exchange runs between units,
never inside one.
"""

from __future__ import annotations

import datetime as dt
import functools
import uuid
from collections.abc import Callable, Coroutine, Mapping, Sequence
from typing import Any

from pyfly.container import service
from pyfly.cqrs import CommandHandler, QueryHandler, command_handler, query_handler
from pyfly.data import Isolation, transactional
from pyfly.data.transaction import TransactionTemplate

from baton_protocol.problems import ProblemType
from baton_server.identity.application.accounts import DelegationService, DelegationView, ServiceAccountService
from baton_server.identity.application.confirmations import ConfirmationView, PersonConfirmationService
from baton_server.identity.application.console_login import (
    ConsoleLoginService,
    SignedIn,
    deployment_refusal,
    sign_in_choices,
    validate_callback,
)
from baton_server.identity.application.device_login import (
    DeviceCode,
    DeviceLoginService,
    IssuedDeviceToken,
    oauth_error_for,
)
from baton_server.identity.application.devices import DeviceService
from baton_server.identity.application.messages import (
    AddAwayPeriod,
    AddTeamMember,
    ApproveDevice,
    ApprovePersonConfirmation,
    ChooseSignInOrganization,
    CompleteConsoleLogin,
    CreateConnectorToken,
    CreateDelegatedToken,
    CreateDelegation,
    CreateInvitation,
    CreateServiceAccount,
    CreateServiceAccountToken,
    CreateTeam,
    DeactivateMember,
    DeclinePersonConfirmation,
    DeleteInvitation,
    EndConsoleSession,
    FindMemberByEmail,
    GetDevice,
    GetDeviceApproval,
    GetMe,
    GetMember,
    GetOrganization,
    GetPersonConfirmation,
    GetTeam,
    ListAgents,
    ListAwayPeriods,
    ListDelegations,
    ListDevices,
    ListInvitations,
    ListMembers,
    ListServiceAccounts,
    ListSignInOrganizations,
    ListTeams,
    ListTokens,
    MergeMember,
    PollDeviceToken,
    PreviewMemberMerge,
    PreviewTeamMemberRemoval,
    ReactivateMember,
    ReissueToken,
    RemoveAwayPeriod,
    RemoveTeamMember,
    RequestDeviceCode,
    RevokeDelegation,
    RevokeDevice,
    RevokeToken,
    RotateToken,
    SetMemberWork,
    StartConsoleLogin,
    UpdateAgent,
    UpdateDevice,
    UpdateMe,
    UpdateMember,
    UpdateOrganization,
    UpdateServiceAccount,
    UpdateTeam,
)
from baton_server.identity.application.org_sign_in import ProviderSignIn, SignInRefused
from baton_server.identity.application.organization import OrganizationService
from baton_server.identity.application.outbound import (
    ConsoleSessionReader,
    ProviderStep,
    ProviderStepFailed,
    RateLimiter,
    RefusedBy,
)
from baton_server.identity.application.people import (
    InvitationService,
    MemberService,
    MergePreview,
    require_own_channel,
)
from baton_server.identity.application.ports import (
    AgentRepository,
    ConsoleSessionStore,
    DeviceRepository,
    IdentityMembership,
    MemberRepository,
    OrganizationRepository,
)
from baton_server.identity.application.provider_tests import ProviderTestCallbacks, provider_error_code
from baton_server.identity.application.teams import TeamService, TeamView
from baton_server.identity.application.tokens import TokenSecret, TokenService
from baton_server.identity.application.views import (
    ApprovalView,
    ChosenView,
    MeView,
    PendingSignInView,
    SignedInView,
    SignInChoicesView,
    TestedView,
)
from baton_server.identity.application.work_profiles import AwayPeriods, MemberProfile, WorkProfileService
from baton_server.identity.domain.accounts import Delegation, ServiceAccount
from baton_server.identity.domain.availability import AwayPeriod
from baton_server.identity.domain.console import (
    IdTokenClaims,
    LoginAttempt,
    LoginPurpose,
    LoginStart,
    pending_csrf_matches,
    secret_hash,
    secret_shaped,
)
from baton_server.identity.domain.device_login import PollAnswer, hash_device_code
from baton_server.identity.domain.devices import Agent, Device
from baton_server.identity.domain.joining import email_domain
from baton_server.identity.domain.organization import Member, Organization
from baton_server.identity.domain.providers import ProviderSettings, RefusalReason
from baton_server.identity.domain.teams import Invitation, TeamMembership
from baton_server.identity.domain.tokens import Token
from baton_server.journal.application.api import TextView
from baton_server.shared.kernel.errors import Forbidden, NotFound, RateLimited, Unauthorized, ValidationFailed
from baton_server.shared.kernel.pagination import Page
from baton_server.shared.kernel.principal import OrgRole, Principal
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings

_GONE_ATTEMPT = "The sign-in expired or was used already; start again."
EMAIL_LOOKUPS_PER_MINUTE = 30
"""``findMemberByEmail`` calls a member makes a minute, over all their console sessions and devices, before 429
(D254)."""
_MINUTE = dt.timedelta(minutes=1)


async def _in_unit[T](
    settings: TransactionSettings, work: Callable[[], Coroutine[Any, Any, T]], *, read_only: bool = False
) -> T:
    """One unit for ``settings``: a resolver unit (no organization yet) or one organization's."""
    with bind_transaction_settings(settings):
        return await TransactionTemplate(isolation=Isolation.READ_COMMITTED, read_only=read_only).execute(work)


async def _listable(
    logins: ConsoleLoginService, memberships: Sequence[IdentityMembership], request_id: str
) -> list[IdentityMembership]:
    """The memberships the chooser lists and the callback counts (ADR 0049 decision 4): those whose organization does
    not require its own provider. The policy is read only where the organization's provider is on, each in that
    organization's read-only unit, since the tenant policy hides it from the resolver unit."""
    listable: list[IdentityMembership] = []
    for membership in memberships:
        requires = functools.partial(logins.requires_provider, membership.org_id)
        unit = TransactionSettings.system(membership.org_id, request_id)
        if membership.provider_id is None or not await _in_unit(unit, requires, read_only=True):
            listable.append(membership)
    return listable


# -- the caller and the organization ---------------------------------------------------------------------------------


@query_handler
@service
class GetMeHandler(QueryHandler[GetMe, MeView]):
    def __init__(
        self,
        organizations: OrganizationRepository,
        members: MemberRepository,
        devices: DeviceRepository,
        agents: AgentRepository,
        console_sessions: ConsoleSessionStore,
        sign_in_sessions: ConsoleSessionReader,
    ) -> None:
        super().__init__()
        self._organizations = organizations
        self._members = members
        self._devices = devices
        self._agents = agents
        self._console_sessions = console_sessions
        self._sign_in_sessions = sign_in_sessions

    @transactional(read_only=True)
    async def do_handle(self, query: GetMe) -> MeView:
        return await self.view(query.principal, query.csrf)

    async def view(self, principal: Principal, csrf_cookie: str | None) -> MeView:
        """The caller as ``getMe`` and ``updateMe`` answer it, in the open unit."""
        query = GetMe(principal, csrf_cookie)
        organization = await self._organizations.get(principal.org_id)
        if organization is None:
            raise NotFound("organization")
        member = await self._members.get(principal.org_id, principal.member_id) if principal.member_id else None
        device = await self._devices.get(principal.org_id, principal.device_id) if principal.device_id else None
        agent = await self._agents.get(principal.org_id, principal.agent_id) if principal.agent_id else None
        console = None
        csrf = None
        session = None
        if principal.console_session_id is not None:
            console = await self._console_sessions.get(principal.org_id, principal.console_session_id)
            if console is not None and query.csrf is not None and console.csrf_matches(query.csrf):
                csrf = query.csrf
        if principal.session_id is not None:
            # The work session the console's sign-in opened (R17.8, D615), or the one a session token acts in.
            session = await self._sign_in_sessions.console_session_ref(principal.org_id, principal.session_id)
        admin_until = principal.step_up_until if principal.org_role is OrgRole.ADMIN else None
        return MeView(principal, member, organization, device, agent, console, csrf, admin_until, session)


@query_handler
@service
class GetOrganizationHandler(QueryHandler[GetOrganization, Organization]):
    def __init__(self, organizations: OrganizationService) -> None:
        super().__init__()
        self._organizations = organizations

    @transactional(read_only=True)
    async def do_handle(self, query: GetOrganization) -> Organization:
        return await self._organizations.get(query.principal, moment=query.moment)


@command_handler
@service
class UpdateOrganizationHandler(CommandHandler[UpdateOrganization, Organization]):
    def __init__(self, organizations: OrganizationService) -> None:
        super().__init__()
        self._organizations = organizations

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: UpdateOrganization) -> Organization:
        group: Any = command.member_auto_join_group if command.member_auto_join_group_given else ...
        return await self._organizations.update(
            command.principal,
            based_on=command.based_on,
            reason=command.reason,
            name=command.name,
            retention_months=command.retention_months,
            stale_end_minutes=command.stale_end_minutes,
            idle_after_minutes=command.idle_after_minutes,
            member_auto_join_group=group,
            surfaces=command.surfaces,
            legal_hold=command.legal_hold,
            legal_hold_reason=command.legal_hold_reason,
            privacy_notice=command.privacy_notice,
            surface_contact=command.surface_contact,
        )


# -- teams -----------------------------------------------------------------------------------------------------------


@query_handler
@service
class ListTeamsHandler(QueryHandler[ListTeams, Page[TeamView]]):
    def __init__(self, teams: TeamService) -> None:
        super().__init__()
        self._teams = teams

    @transactional(read_only=True)
    async def do_handle(self, query: ListTeams) -> Page[TeamView]:
        return await self._teams.list(query.principal, query.page, moment=query.moment)


@query_handler
@service
class GetTeamHandler(QueryHandler[GetTeam, TeamView]):
    def __init__(self, teams: TeamService) -> None:
        super().__init__()
        self._teams = teams

    @transactional(read_only=True)
    async def do_handle(self, query: GetTeam) -> TeamView:
        return await self._teams.get(query.principal, query.team_id, moment=query.moment)


@query_handler
@service
class PreviewTeamMemberRemovalHandler(QueryHandler[PreviewTeamMemberRemoval, Mapping[str, object]]):
    def __init__(self, teams: TeamService) -> None:
        super().__init__()
        self._teams = teams

    @transactional(read_only=True)
    async def do_handle(self, query: PreviewTeamMemberRemoval) -> Mapping[str, object]:
        if query.moment is not None:
            raise ValidationFailed(
                "A removal is previewed at the present; as_of is not kept for it.",
                errors=[("/query/as_of", "not kept for this read")],
            )
        return await self._teams.removal_preview(query.principal, query.team_id, query.member_id)


@command_handler
@service
class CreateTeamHandler(CommandHandler[CreateTeam, TeamView]):
    def __init__(self, teams: TeamService) -> None:
        super().__init__()
        self._teams = teams

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CreateTeam) -> TeamView:
        return await self._teams.create(command.principal, name=command.name, leads=command.leads)


@command_handler
@service
class UpdateTeamHandler(CommandHandler[UpdateTeam, TeamView]):
    def __init__(self, teams: TeamService) -> None:
        super().__init__()
        self._teams = teams

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: UpdateTeam) -> TeamView:
        return await self._teams.update(
            command.principal, command.team_id, based_on=command.based_on, name=command.name, archived=command.archived
        )


@command_handler
@service
class AddTeamMemberHandler(CommandHandler[AddTeamMember, TeamMembership]):
    def __init__(self, teams: TeamService) -> None:
        super().__init__()
        self._teams = teams

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: AddTeamMember) -> TeamMembership:
        return await self._teams.put_member(
            command.principal,
            command.team_id,
            command.member_id,
            command.role,
            reason=command.reason,
            work_to=command.work_to,
        )


@command_handler
@service
class RemoveTeamMemberHandler(CommandHandler[RemoveTeamMember, uuid.UUID]):
    def __init__(self, teams: TeamService) -> None:
        super().__init__()
        self._teams = teams

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RemoveTeamMember) -> uuid.UUID:
        return await self._teams.remove_member(
            command.principal, command.team_id, command.member_id, reason=command.reason, work_to=command.work_to
        )


# -- members and invitations -----------------------------------------------------------------------------------------


@query_handler
@service
class FindMemberByEmailHandler(QueryHandler[FindMemberByEmail, Page[MemberProfile]]):
    """``findMemberByEmail`` (D254): the person's own channels only, then the member's read limit, then the lookup,
    so a refused or limited call reads nothing and answers the same whether the address exists or not. The limit is
    the member's, never a console session's: a new sign-in must not open another 30 lookups a minute."""

    def __init__(self, members: MemberService, profiles: WorkProfileService, limiter: RateLimiter) -> None:
        super().__init__()
        self._members = members
        self._profiles = profiles
        self._limiter = limiter

    @transactional(read_only=True)
    async def do_handle(self, query: FindMemberByEmail) -> Page[MemberProfile]:
        principal = query.principal
        require_own_channel(principal)
        retry = await self._limiter.allow(
            f"member-by-email:{principal.org_id}:{principal.member_id}", limit=EMAIL_LOOKUPS_PER_MINUTE, per=_MINUTE
        )
        if retry is not None:
            raise RateLimited(retry)
        found = await self._members.find_by_email(principal, query.email)
        return Page(await self._profiles.profiles(principal, found), None)


@query_handler
@service
class ListMembersHandler(QueryHandler[ListMembers, Page[MemberProfile]]):
    def __init__(self, members: MemberService, profiles: WorkProfileService) -> None:
        super().__init__()
        self._members = members
        self._profiles = profiles

    @transactional(read_only=True)
    async def do_handle(self, query: ListMembers) -> Page[MemberProfile]:
        page = await self._members.list(
            query.principal,
            query.page,
            status=query.status,
            team_id=query.team_id,
            name_prefix=query.name_prefix,
            moment=query.moment,
        )
        return Page(await self._profiles.profiles(query.principal, page.items, moment=query.moment), page.next_cursor)


@query_handler
@service
class GetMemberHandler(QueryHandler[GetMember, MemberProfile]):
    def __init__(self, members: MemberService, profiles: WorkProfileService) -> None:
        super().__init__()
        self._members = members
        self._profiles = profiles

    @transactional(read_only=True)
    async def do_handle(self, query: GetMember) -> MemberProfile:
        member = await self._members.get(query.principal, query.member_id, moment=query.moment)
        return await self._profiles.profile(query.principal, member, moment=query.moment)


@command_handler
@service
class SetMemberWorkHandler(CommandHandler[SetMemberWork, MemberProfile]):
    def __init__(self, profiles: WorkProfileService) -> None:
        super().__init__()
        self._profiles = profiles

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: SetMemberWork) -> MemberProfile:
        return await self._profiles.set_work(
            command.principal,
            command.member_id,
            based_on=command.based_on,
            capacity=command.capacity,
            capabilities=command.capabilities,
        )


@query_handler
@service
class ListAwayPeriodsHandler(QueryHandler[ListAwayPeriods, AwayPeriods]):
    def __init__(self, profiles: WorkProfileService) -> None:
        super().__init__()
        self._profiles = profiles

    @transactional(read_only=True)
    async def do_handle(self, query: ListAwayPeriods) -> AwayPeriods:
        return await self._profiles.list_away(
            query.principal, query.member_id, query.page, from_day=query.from_day, moment=query.moment
        )


@command_handler
@service
class AddAwayPeriodHandler(CommandHandler[AddAwayPeriod, tuple[AwayPeriod, TextView | None]]):
    def __init__(self, profiles: WorkProfileService) -> None:
        super().__init__()
        self._profiles = profiles

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: AddAwayPeriod) -> tuple[AwayPeriod, TextView | None]:
        return await self._profiles.add_away(
            command.principal,
            command.member_id,
            starts_on=command.starts_on,
            ends_on=command.ends_on,
            note=command.note,
        )


@command_handler
@service
class RemoveAwayPeriodHandler(CommandHandler[RemoveAwayPeriod, None]):
    def __init__(self, profiles: WorkProfileService) -> None:
        super().__init__()
        self._profiles = profiles

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RemoveAwayPeriod) -> None:
        await self._profiles.remove_away(command.principal, command.member_id, command.period_id)


@command_handler
@service
class UpdateMeHandler(CommandHandler[UpdateMe, MeView]):
    def __init__(self, members: MemberService, me: GetMeHandler) -> None:
        super().__init__()
        self._members = members
        self._me = me

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: UpdateMe) -> MeView:
        await self._members.update_me(
            command.principal,
            based_on=command.based_on,
            display_name=command.display_name,
            time_zone=command.time_zone,
        )
        # The answer is kept for idempotent replays, so it never carries the console's CSRF value.
        return await self._me.view(command.principal, None)


@command_handler
@service
class UpdateMemberHandler(CommandHandler[UpdateMember, Member]):
    def __init__(self, members: MemberService) -> None:
        super().__init__()
        self._members = members

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: UpdateMember) -> Member:
        return await self._members.update(
            command.principal,
            command.member_id,
            based_on=command.based_on,
            org_role=command.org_role,
            display_name=command.display_name,
            time_zone=command.time_zone,
        )


@command_handler
@service
class DeactivateMemberHandler(CommandHandler[DeactivateMember, Member]):
    def __init__(self, members: MemberService) -> None:
        super().__init__()
        self._members = members

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: DeactivateMember) -> Member:
        return await self._members.deactivate(
            command.principal, command.member_id, successor_id=command.successor_id, reason=command.reason
        )


@command_handler
@service
class ReactivateMemberHandler(CommandHandler[ReactivateMember, Member]):
    def __init__(self, members: MemberService) -> None:
        super().__init__()
        self._members = members

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: ReactivateMember) -> Member:
        return await self._members.reactivate(command.principal, command.member_id)


@query_handler
@service
class PreviewMemberMergeHandler(QueryHandler[PreviewMemberMerge, MergePreview]):
    def __init__(self, members: MemberService) -> None:
        super().__init__()
        self._members = members

    @transactional(read_only=True)
    async def do_handle(self, query: PreviewMemberMerge) -> MergePreview:
        return await self._members.preview_merge(query.principal, query.member_id, query.into_id)


@command_handler
@service
class MergeMemberHandler(CommandHandler[MergeMember, Member]):
    def __init__(self, members: MemberService) -> None:
        super().__init__()
        self._members = members

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: MergeMember) -> Member:
        return await self._members.merge(
            command.principal, command.member_id, into_id=command.into_id, reason=command.reason
        )


@query_handler
@service
class ListInvitationsHandler(QueryHandler[ListInvitations, Page[Invitation]]):
    def __init__(self, invitations: InvitationService) -> None:
        super().__init__()
        self._invitations = invitations

    @transactional(read_only=True)
    async def do_handle(self, query: ListInvitations) -> Page[Invitation]:
        return await self._invitations.list(query.principal, query.page)


@command_handler
@service
class CreateInvitationHandler(CommandHandler[CreateInvitation, Invitation]):
    def __init__(self, invitations: InvitationService) -> None:
        super().__init__()
        self._invitations = invitations

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CreateInvitation) -> Invitation:
        return await self._invitations.create(
            command.principal,
            email=command.email,
            org_role=command.org_role,
            team_id=command.team_id,
            team_role=command.team_role,
        )


@command_handler
@service
class DeleteInvitationHandler(CommandHandler[DeleteInvitation, None]):
    def __init__(self, invitations: InvitationService) -> None:
        super().__init__()
        self._invitations = invitations

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: DeleteInvitation) -> None:
        await self._invitations.delete(command.principal, command.invitation_id)


# -- service accounts and delegations --------------------------------------------------------------------------------


@query_handler
@service
class ListServiceAccountsHandler(QueryHandler[ListServiceAccounts, Page[ServiceAccount]]):
    def __init__(self, accounts: ServiceAccountService) -> None:
        super().__init__()
        self._accounts = accounts

    @transactional(read_only=True)
    async def do_handle(self, query: ListServiceAccounts) -> Page[ServiceAccount]:
        return await self._accounts.list(query.principal, query.page, moment=query.moment)


@command_handler
@service
class CreateServiceAccountHandler(CommandHandler[CreateServiceAccount, ServiceAccount]):
    def __init__(self, accounts: ServiceAccountService) -> None:
        super().__init__()
        self._accounts = accounts

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CreateServiceAccount) -> ServiceAccount:
        return await self._accounts.create(command.principal, name=command.name)


@command_handler
@service
class UpdateServiceAccountHandler(CommandHandler[UpdateServiceAccount, ServiceAccount]):
    def __init__(self, accounts: ServiceAccountService) -> None:
        super().__init__()
        self._accounts = accounts

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: UpdateServiceAccount) -> ServiceAccount:
        return await self._accounts.update(
            command.principal,
            command.service_account_id,
            based_on=command.based_on,
            active=command.active,
            reason=command.reason,
        )


@command_handler
@service
class CreateServiceAccountTokenHandler(CommandHandler[CreateServiceAccountToken, TokenSecret]):
    def __init__(self, tokens: TokenService) -> None:
        super().__init__()
        self._tokens = tokens

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CreateServiceAccountToken) -> TokenSecret:
        return await self._tokens.create_service_token(
            command.principal,
            command.service_account_id,
            scopes=command.scopes,
            project_ids=command.project_ids,
            expires_in_days=command.expires_in_days,
        )


@query_handler
@service
class ListDelegationsHandler(QueryHandler[ListDelegations, Page[Delegation]]):
    def __init__(self, delegations: DelegationService) -> None:
        super().__init__()
        self._delegations = delegations

    @transactional(read_only=True)
    async def do_handle(self, query: ListDelegations) -> Page[Delegation]:
        return await self._delegations.list(query.principal, query.page, moment=query.moment)


@command_handler
@service
class CreateDelegationHandler(CommandHandler[CreateDelegation, DelegationView]):
    def __init__(self, delegations: DelegationService) -> None:
        super().__init__()
        self._delegations = delegations

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CreateDelegation) -> DelegationView:
        return await self._delegations.create(
            command.principal,
            service_account_id=command.service_account_id,
            scopes=command.scopes,
            project_ids=command.project_ids,
            days=command.expires_in_days,
        )


@command_handler
@service
class RevokeDelegationHandler(CommandHandler[RevokeDelegation, DelegationView]):
    def __init__(self, delegations: DelegationService) -> None:
        super().__init__()
        self._delegations = delegations

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RevokeDelegation) -> DelegationView:
        return await self._delegations.revoke(command.principal, command.delegation_id)


@command_handler
@service
class CreateDelegatedTokenHandler(CommandHandler[CreateDelegatedToken, TokenSecret]):
    def __init__(self, tokens: TokenService) -> None:
        super().__init__()
        self._tokens = tokens

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CreateDelegatedToken) -> TokenSecret:
        return await self._tokens.create_delegated_token(command.principal, command.delegation_id)


# -- agents, devices and tokens --------------------------------------------------------------------------------------


@query_handler
@service
class ListAgentsHandler(QueryHandler[ListAgents, Page[Agent]]):
    def __init__(self, devices: DeviceService) -> None:
        super().__init__()
        self._devices = devices

    @transactional(read_only=True)
    async def do_handle(self, query: ListAgents) -> Page[Agent]:
        return await self._devices.list_agents(
            query.principal, query.page, member_id=query.member_id, moment=query.moment
        )


@command_handler
@service
class UpdateAgentHandler(CommandHandler[UpdateAgent, Agent]):
    def __init__(self, devices: DeviceService) -> None:
        super().__init__()
        self._devices = devices

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: UpdateAgent) -> Agent:
        return await self._devices.update_agent(
            command.principal,
            command.agent_id,
            based_on=command.based_on,
            label=command.label,
            capabilities=list(command.capabilities) if command.capabilities is not None else None,
            surfaces=list(command.surfaces) if command.surfaces is not None else None,
            capacity=command.capacity,
        )


@query_handler
@service
class ListDevicesHandler(QueryHandler[ListDevices, Page[Device]]):
    def __init__(self, devices: DeviceService) -> None:
        super().__init__()
        self._devices = devices

    @transactional(read_only=True)
    async def do_handle(self, query: ListDevices) -> Page[Device]:
        return await self._devices.list(
            query.principal, query.page, member_id=query.member_id, status=query.status, moment=query.moment
        )


@query_handler
@service
class GetDeviceHandler(QueryHandler[GetDevice, Device]):
    def __init__(self, devices: DeviceService) -> None:
        super().__init__()
        self._devices = devices

    @transactional(read_only=True)
    async def do_handle(self, query: GetDevice) -> Device:
        return await self._devices.get(query.principal, query.device_id, moment=query.moment)


@command_handler
@service
class UpdateDeviceHandler(CommandHandler[UpdateDevice, Device]):
    def __init__(self, devices: DeviceService) -> None:
        super().__init__()
        self._devices = devices

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: UpdateDevice) -> Device:
        return await self._devices.rename(
            command.principal, command.device_id, based_on=command.based_on, name=command.name
        )


@command_handler
@service
class RevokeDeviceHandler(CommandHandler[RevokeDevice, Device]):
    def __init__(self, devices: DeviceService) -> None:
        super().__init__()
        self._devices = devices

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RevokeDevice) -> Device:
        return await self._devices.revoke(
            command.principal, command.device_id, lost=command.lost, reason=command.reason
        )


@query_handler
@service
class ListTokensHandler(QueryHandler[ListTokens, Page[Token]]):
    def __init__(self, tokens: TokenService) -> None:
        super().__init__()
        self._tokens = tokens

    @transactional(read_only=True)
    async def do_handle(self, query: ListTokens) -> Page[Token]:
        return await self._tokens.list_tokens(
            query.principal, query.page, device_id=query.device_id, kind=query.kind, moment=query.moment
        )


@command_handler
@service
class RevokeTokenHandler(CommandHandler[RevokeToken, Token]):
    def __init__(self, tokens: TokenService) -> None:
        super().__init__()
        self._tokens = tokens

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RevokeToken) -> Token:
        return await self._tokens.revoke(
            command.principal,
            command.token_id,
            reason=command.reason,
            compromised=command.compromised,
            usable_from=command.usable_from,
        )


@command_handler
@service
class RotateTokenHandler(CommandHandler[RotateToken, TokenSecret]):
    def __init__(self, tokens: TokenService) -> None:
        super().__init__()
        self._tokens = tokens

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RotateToken) -> TokenSecret:
        return await self._tokens.rotate_current(command.principal)


@command_handler
@service
class CreateConnectorTokenHandler(CommandHandler[CreateConnectorToken, TokenSecret]):
    def __init__(self, tokens: TokenService) -> None:
        super().__init__()
        self._tokens = tokens

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CreateConnectorToken) -> TokenSecret:
        return await self._tokens.create_connector_token(
            command.principal, name=command.name, scopes=command.scopes, project_ids=command.project_ids
        )


@command_handler
@service
class ReissueTokenHandler(CommandHandler[ReissueToken, TokenSecret]):
    def __init__(self, tokens: TokenService) -> None:
        super().__init__()
        self._tokens = tokens

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: ReissueToken) -> TokenSecret:
        return await self._tokens.reissue(command.principal, command.token_id)


# -- the device flow (RFC 8628) --------------------------------------------------------------------------------------


@command_handler
@service
class RequestDeviceCodeHandler(CommandHandler[RequestDeviceCode, DeviceCode]):
    def __init__(self, logins: DeviceLoginService) -> None:
        super().__init__()
        self._logins = logins

    async def do_handle(self, command: RequestDeviceCode) -> DeviceCode:
        async def work() -> DeviceCode:
            return await self._logins.request_code(
                device_name=command.device_name,
                platform=command.platform,
                install_id_hash_hex=command.install_id_hash,
                network=command.network,
                os_version=command.os_version,
                organization=command.organization,
                purpose=command.purpose,
            )

        return await _in_unit(TransactionSettings.resolver(command.request_id), work)


@command_handler
@service
class PollDeviceTokenHandler(CommandHandler[PollDeviceToken, IssuedDeviceToken]):
    """The poll's state (slow down, expiry) commits in the resolver unit before any error answer; the token is
    issued in a unit of the approving organization."""

    def __init__(self, logins: DeviceLoginService) -> None:
        super().__init__()
        self._logins = logins

    async def do_handle(self, command: PollDeviceToken) -> IssuedDeviceToken:
        authorization, answer = await _in_unit(
            TransactionSettings.resolver(command.request_id), lambda: self._logins.poll(command.device_code)
        )
        if answer is not PollAnswer.ISSUE or authorization.approved_org_id is None:
            raise oauth_error_for(answer if answer is not PollAnswer.ISSUE else PollAnswer.AUTHORIZATION_PENDING)
        code_hash = hash_device_code(command.device_code)
        return await _in_unit(
            TransactionSettings(authorization.approved_org_id, authorization.approved_member_id, command.request_id),
            lambda: self._logins.issue(code_hash),
        )


@query_handler
@service
class GetDeviceApprovalHandler(QueryHandler[GetDeviceApproval, ApprovalView]):
    def __init__(self, logins: DeviceLoginService) -> None:
        super().__init__()
        self._logins = logins

    @transactional(read_only=True)
    async def do_handle(self, query: GetDeviceApproval) -> ApprovalView:
        return await self._logins.approval_view(query.principal, query.user_code)


@command_handler
@service
class ApproveDeviceHandler(CommandHandler[ApproveDevice, None]):
    def __init__(self, logins: DeviceLoginService, console_sessions: ConsoleSessionStore) -> None:
        super().__init__()
        self._logins = logins
        self._console_sessions = console_sessions

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: ApproveDevice) -> None:
        principal = command.principal
        if principal.console_session_id is None:
            raise Forbidden("Device logins are approved in the console.")
        session = await self._console_sessions.get(principal.org_id, principal.console_session_id)
        if session is None:
            raise Unauthorized("The console session ended; sign in again.")
        await self._logins.decide(
            principal,
            entered=command.user_code,
            approve=command.approve,
            device_name=command.device_name,
            signed_in_at=session.auth_time,
        )


# -- the console sign-in through the backend for frontend ------------------------------------------------------------


@command_handler
@service
class StartConsoleLoginHandler(CommandHandler[StartConsoleLogin, LoginStart]):
    """``consoleLogin`` chooses the provider (ADR 0049 decision 4): a step-up goes to the provider its session came
    through; ``provider=deployment`` to the deployment provider; ``organization`` to that organization's provider
    while it is on (an unknown slug behaves as none); ``login_hint`` to the provider of the organization that
    verified its domain, while that provider is on; anything else to the deployment provider. Each read runs in the
    unit it needs (a resolver unit before the organization is known, then the organization's read-only unit), and the
    provider's discovery and key set are read outside any unit."""

    def __init__(self, logins: ConsoleLoginService, provider_sign_in: ProviderSignIn | None = None) -> None:
        super().__init__()
        self._logins = logins
        self._provider_sign_in = provider_sign_in

    async def do_handle(self, command: StartConsoleLogin) -> LoginStart:
        resolver = TransactionSettings.resolver(command.request_id)
        org_id, provider = await self._route(command)
        signs = self._provider_sign_in
        if provider is not None and signs is not None and org_id is not None:
            provider_id, settings = provider
            await signs.prepare(provider_id, settings)
            bound = org_id
            return await _in_unit(
                resolver,
                lambda: signs.start(
                    org_id=bound,
                    provider_id=provider_id,
                    settings=settings,
                    return_to=command.return_to,
                    step_up=command.step_up,
                    login_hint=command.login_hint,
                ),
            )
        # The slug is kept as sent, known or not: the callback answers an unknown one as an organization that has not
        # invited the person, so a slug cannot be probed (openapi consoleCallback).
        return await _in_unit(
            resolver,
            lambda: self._logins.start(
                command.return_to,
                step_up=command.step_up,
                organization=command.organization,
                org_id=org_id,
                login_hint=command.login_hint,
            ),
        )

    async def _route(
        self, command: StartConsoleLogin
    ) -> tuple[uuid.UUID | None, tuple[uuid.UUID, ProviderSettings] | None]:
        """The organization the attempt is bound to (None when none is known yet) and its provider when the
        sign-in goes there."""
        signs = self._provider_sign_in
        resolver = TransactionSettings.resolver(command.request_id)
        if signs is None:
            return None, None

        def org_unit(org_id: uuid.UUID) -> TransactionSettings:
            return TransactionSettings.system(org_id, command.request_id)

        if command.step_up and command.session_cookie and secret_shaped(command.session_cookie):
            cookie_hash = secret_hash(command.session_cookie)
            found = await _in_unit(resolver, lambda: self._logins.resolve_session(cookie_hash), read_only=True)
            if found is not None:
                org_id, session_id = found
                provider_id = await _in_unit(
                    org_unit(org_id), lambda: signs.session_provider(org_id, session_id), read_only=True
                )
                on = await _in_unit(org_unit(org_id), lambda: signs.provider_on(org_id), read_only=True)
                if provider_id is not None and on is not None and on[0] == provider_id:
                    return org_id, on
                return org_id, None
        slug = command.organization
        org_id: uuid.UUID | None = None
        if slug is not None:
            named = await _in_unit(resolver, lambda: self._organizations_by_slug(slug), read_only=True)
            org_id = named
        if command.deployment:
            return org_id, None
        if org_id is not None:
            bound = org_id
            return org_id, await _in_unit(org_unit(bound), lambda: signs.provider_on(bound), read_only=True)
        domain = email_domain(command.login_hint)
        if domain is not None:
            route = await _in_unit(resolver, lambda: signs.route_of(domain), read_only=True)
            if route is not None:
                routed = route.org_id
                on = await _in_unit(org_unit(routed), lambda: signs.provider_on(routed), read_only=True)
                if on is not None and on[0] == route.provider_id:
                    return routed, on
        return None, None

    async def _organizations_by_slug(self, slug: str) -> uuid.UUID | None:
        organization = await self._logins.organization_by_slug(slug)
        return organization.id if organization is not None else None


def _signed_in_view(signed: SignedIn) -> SignedInView:
    return SignedInView(signed.cookie, signed.csrf, signed.return_to, signed.session.expires_at)


@command_handler
@service
class CompleteConsoleLoginHandler(CommandHandler[CompleteConsoleLogin, SignedInView | PendingSignInView | TestedView]):
    """The attempt is taken (single use) in a resolver unit that commits before the attempt is checked, so it is used
    up even when the callback is refused or the sign-in fails later; the provider's code exchange runs outside any
    unit, and its ID token is checked against the database clock in a read-only resolver unit; the member and session
    are written in the organization's. A person who is an active member of several organizations, with none named,
    gets a pending sign-in, written in a resolver unit (D160)."""

    def __init__(
        self,
        logins: ConsoleLoginService,
        organizations: OrganizationRepository,
        console_sessions: ConsoleSessionStore,
        provider_tests: ProviderTestCallbacks | None = None,
        provider_sign_in: ProviderSignIn | None = None,
    ) -> None:
        """``provider_tests`` and ``provider_sign_in`` are the application's (always registered); a slice without
        them refuses a test's or an organization provider's callback instead of signing anyone in."""
        super().__init__()
        self._logins = logins
        self._organizations = organizations
        self._console_sessions = console_sessions
        self._provider_tests = provider_tests
        self._provider_sign_in = provider_sign_in

    async def do_handle(self, command: CompleteConsoleLogin) -> SignedInView | PendingSignInView | TestedView:
        resolver = TransactionSettings.resolver(command.request_id)
        if command.error is not None:
            # The provider refused: the attempt is used up; only a test records it (its sign-in step failed). Only the
            # browser that started the attempt may end it so: without its login cookie nothing is taken.
            if not secret_shaped(command.browser):
                raise Unauthorized(_GONE_ATTEMPT)
            attempt = await self._taken(command.request_id, command.state, command.browser)
            if attempt.purpose is LoginPurpose.TEST:
                failure = ProviderStepFailed(
                    ProviderStep.SIGN_IN,
                    "The identity provider refused the sign-in.",
                    refused_by=RefusedBy.PROVIDER_ERROR,
                    provider_code=provider_error_code(command.error),
                )
                return await self._tested(attempt, None, None, failure, command)
            refused = SignInRefused(
                "The identity provider refused the sign-in.",
                slug=ProblemType.ACCESS_DENIED,
                reason=RefusalReason.PROVIDER_ERROR,
                organization=await self._chosen(attempt, command.request_id),
            )
            await self._refused(attempt, refused, command.request_id)
            raise refused
        code, state = validate_callback(command.code, command.state, None)
        attempt = await self._taken(command.request_id, state, command.browser)
        if attempt.purpose is LoginPurpose.TEST:
            return await self._tested(attempt, code, command.iss, None, command)
        if attempt.provider_id is not None:
            return await self._through_provider(attempt, code, command)
        try:
            exchanged = await self._logins.exchange(attempt, code)
            claims = await _in_unit(resolver, lambda: self._logins.verify(attempt, exchanged), read_only=True)
        except (Unauthorized, ValidationFailed) as failed:
            # A deployment provider sign-in bound to an organization (its slug named) is journaled there too.
            await self._refused(attempt, deployment_refusal(failed), command.request_id)
            raise
        replaced = None
        if command.replaces_cookie and command.replaces_cookie.isascii() and 20 <= len(command.replaces_cookie) <= 200:
            cookie_hash = secret_hash(command.replaces_cookie)
            replaced = await _in_unit(resolver, lambda: self._console_sessions.resolve(cookie_hash), read_only=True)
        org_id, nameable = await self._organization_for(attempt, claims, replaced, command.request_id)
        if org_id is None:
            return await _in_unit(resolver, lambda: self._logins.hold(attempt, claims))
        replaces = replaced[1] if replaced is not None and replaced[0] == org_id else None

        async def sign_in() -> SignedInView:
            return _signed_in_view(await self._logins.sign_in(org_id, attempt, claims, replaces=replaces))

        try:
            return await _in_unit(TransactionSettings.system(org_id, command.request_id), sign_in)
        except SignInRefused as refused:
            # A deployment provider refusal goes to the organization whose rule refused it (ADR 0051 decision 1).
            await self._refused(attempt, refused, command.request_id, org_id=org_id)
            if nameable:
                refused.organization = await self._slug_of(org_id, command.request_id)
            raise

    async def _taken(self, request_id: str, state: str, browser: str | None) -> LoginAttempt:
        """The attempt ``state`` names, taken in a resolver unit that commits before it is checked, so a refused
        callback (no or another login cookie, an expired attempt, a broker handle) uses the attempt up: a refusal inside
        the taking unit would roll the removal back."""
        resolver = TransactionSettings.resolver(request_id)
        taken = await _in_unit(resolver, lambda: self._logins.take_attempt(state))
        return await _in_unit(resolver, lambda: self._logins.accept_attempt(taken, browser), read_only=True)

    async def _through_provider(self, attempt: LoginAttempt, code: str, command: CompleteConsoleLogin) -> SignedInView:
        """A sign-in, step-up or link through the organization's provider: settings read in the organization's unit, the
        exchange outside any unit, the member and session written in the organization's unit; a refusal is journaled
        in a unit of its own after the rollback (ADR 0051 decision 1)."""
        signs = self._provider_sign_in
        if (
            signs is None
            or attempt.org_id is None
            or attempt.purpose not in (LoginPurpose.SIGN_IN, LoginPurpose.STEP_UP, LoginPurpose.LINK)
        ):
            raise Unauthorized("The sign-in expired or was used already; start again.")
        unit = TransactionSettings.system(attempt.org_id, command.request_id)
        replaces = await self._replaced_session(attempt.org_id, command)
        if attempt.purpose is LoginPurpose.LINK:
            # A link records the identity on its member: only that member's own console session (link-only or full)
            # completes it, so a provider URL sent to someone else links nobody (identity-link CSRF).
            await self._require_attempt_member(attempt, replaces, command.request_id)
        complete = signs.complete_link if attempt.purpose is LoginPurpose.LINK else signs.complete
        try:
            under_way = await _in_unit(unit, lambda: signs.under_way(attempt), read_only=True)
            claims = await signs.exchange(under_way, code, command.iss)
            signed = await _in_unit(unit, lambda: complete(under_way, claims, replaces=replaces))
        except SignInRefused as refused:
            await self._refused(attempt, refused, command.request_id)
            refused.organization = await self._chosen(attempt, command.request_id)
            raise
        return SignedInView(signed.cookie, signed.csrf, signed.return_to, signed.session.expires_at)

    async def _require_attempt_member(
        self, attempt: LoginAttempt, session_id: uuid.UUID | None, request_id: str
    ) -> None:
        """The browser's live console session in the attempt's organization belongs to the attempt's member (a link's
        member, a test's admin); ``Unauthorized`` otherwise, before any code is exchanged."""
        org_id, member_id = attempt.org_id, attempt.member_id
        if org_id is None or member_id is None or session_id is None:
            raise Unauthorized(_GONE_ATTEMPT)
        found = session_id
        unit = TransactionSettings.system(org_id, request_id)
        member = await _in_unit(unit, lambda: self._logins.browser_member(org_id, found), read_only=True)
        if member != member_id:
            raise Unauthorized(_GONE_ATTEMPT)

    async def _chosen(self, attempt: LoginAttempt, request_id: str) -> str | None:
        """The organization the person chose for this sign-in, as a refusal names it: the slug consoleLogin named, as
        sent, or the organization the attempt is bound to (its own provider, reached by its slug or the email's
        domain, or the session a step-up renews); None when they chose none."""
        if attempt.organization is not None:
            return attempt.organization
        return await self._slug_of(attempt.org_id, request_id) if attempt.org_id is not None else None

    async def _slug_of(self, org_id: uuid.UUID, request_id: str) -> str | None:
        """``org_id``'s slug, read in its own read-only unit (the refused unit rolled back)."""
        unit = TransactionSettings.system(org_id, request_id)
        organization = await _in_unit(unit, lambda: self._organizations.get(org_id), read_only=True)
        return organization.slug if organization is not None else None

    async def _replaced_session(self, org_id: uuid.UUID, command: CompleteConsoleLogin) -> uuid.UUID | None:
        """The live console session of the browser, in ``org_id``, that a step-up renews."""
        cookie = command.replaces_cookie
        if not (cookie and cookie.isascii() and 20 <= len(cookie) <= 200):
            return None
        cookie_hash = secret_hash(cookie)
        resolver = TransactionSettings.resolver(command.request_id)
        found = await _in_unit(resolver, lambda: self._console_sessions.resolve(cookie_hash), read_only=True)
        return found[1] if found is not None and found[0] == org_id else None

    async def _refused(
        self, attempt: LoginAttempt, refused: SignInRefused, request_id: str, *, org_id: uuid.UUID | None = None
    ) -> None:
        """``sign_in.refused`` in the organization the refusal concerns (the attempt's, or the one whose rule refused a
        deployment provider sign-in), in a unit of its own; a slice without the service, or a refusal bound to no
        organization, journals nothing but the log line."""
        signs = self._provider_sign_in
        target = org_id if org_id is not None else attempt.org_id
        if signs is None:
            return
        if target is None:
            await signs.record_refusal(attempt, refused, None)
            return
        await _in_unit(
            TransactionSettings.system(target, request_id), lambda: signs.record_refusal(attempt, refused, target)
        )

    async def _tested(
        self,
        attempt: LoginAttempt,
        code: str | None,
        iss: str | None,
        failure: ProviderStepFailed | None,
        command: CompleteConsoleLogin,
    ) -> TestedView:
        """A test's callback: the settings under test read in the organization's unit, the exchange outside any
        unit, the result recorded in the organization's unit; nobody is signed in (D320, D346). Only the admin who
        started the test, in their own console session, completes it: the claims it keeps are that person's."""
        if attempt.org_id is None or self._provider_tests is None:
            raise Unauthorized("The sign-in expired or was used already; start again.")
        request_id = command.request_id
        await self._require_attempt_member(attempt, await self._replaced_session(attempt.org_id, command), request_id)
        tests = self._provider_tests
        unit = TransactionSettings.system(attempt.org_id, request_id)
        under_way = await _in_unit(unit, lambda: tests.under_way(attempt), read_only=True)
        if under_way is None:
            return TestedView(None, ProblemType.EXPIRED_TOKEN.value)
        claims = None
        if failure is None and code is not None:
            try:
                claims = await tests.exchange(under_way, code, iss)
            except ProviderStepFailed as failed:
                failure = failed
        found_claims, found_failure = claims, failure
        test_id = await _in_unit(unit, lambda: tests.record(under_way, found_claims, found_failure))
        return TestedView(test_id)

    async def _organization_for(
        self,
        attempt: LoginAttempt,
        claims: IdTokenClaims,
        replaced: tuple[uuid.UUID, uuid.UUID] | None,
        request_id: str,
    ) -> tuple[uuid.UUID | None, bool]:
        """The organization to sign in to (D160), or None for the chooser, and whether a refusal there may name it
        (openapi ``consoleCallback``): the one the login named; a deployment's only one. Otherwise the listable active
        memberships count, those whose organization does not require its provider (ADR 0049 decision 4): one, there;
        several, the chooser, or for a step-up the organization of the session it renews when it is one of them; none
        listable, the person's one membership, where its requirement decides with the ID token, or among several
        ``provider-required``. Without any membership, the one organization that admits the person through an open
        invitation or its auto-join group, each asked in a read-only unit bound to it. A refusal names the
        organization the person chose, the only one and the admitting one, never one found among their memberships.
        A slug no organization has, and a sign-in no organization admits, ask for an invitation."""
        resolver = TransactionSettings.resolver(request_id)
        if attempt.org_id is not None:
            return attempt.org_id, True
        slug = attempt.organization
        if slug is not None:
            named = await _in_unit(resolver, lambda: self._organizations.get_by_slug(slug), read_only=True)
            if named is None:
                raise SignInRefused(
                    "You have no invitation to this organization; ask an admin.",
                    slug=ProblemType.INVITATION_REQUIRED,
                    reason=RefusalReason.NOT_A_MEMBER,
                    organization=slug,
                )
            return named.id, True
        organizations = await _in_unit(resolver, self._organizations.list_ids, read_only=True)
        if len(organizations) == 1:
            return organizations[0], True
        memberships = await _in_unit(resolver, lambda: self._logins.memberships(claims), read_only=True)
        held = {membership.org_id for membership in memberships}
        listable = {membership.org_id for membership in await _listable(self._logins, memberships, request_id)}
        if len(listable) == 1:
            return next(iter(listable)), False
        if listable:
            stepping_up = attempt.max_age_seconds is not None and replaced is not None
            return (replaced[0] if stepping_up and replaced is not None and replaced[0] in listable else None), False
        if len(held) == 1:
            # Its requirement decides there, with the ID token in hand: a break-glass admin's second factor is read.
            return next(iter(held)), False
        if held:
            raise SignInRefused(
                "Each of your organizations signs in through its own provider; sign in with the organization named.",
                slug=ProblemType.PROVIDER_REQUIRED,
                reason=RefusalReason.PROVIDER_REQUIRED,
            )
        admitting: list[uuid.UUID] = []
        for org_id in organizations:

            async def admits(org_id: uuid.UUID = org_id) -> bool:
                return await self._logins.admits(org_id, claims)

            if await _in_unit(TransactionSettings.system(org_id, request_id), admits, read_only=True):
                admitting.append(org_id)
        if len(admitting) == 1:
            return admitting[0], True
        if admitting:
            raise Forbidden(
                "Several organizations here have invited you; sign in with the organization named.",
                slug=ProblemType.ACCESS_DENIED,
            )
        raise SignInRefused(
            "No organization here has invited you; ask an admin.",
            slug=ProblemType.INVITATION_REQUIRED,
            reason=RefusalReason.NOT_A_MEMBER,
        )


@query_handler
@service
class ListSignInOrganizationsHandler(QueryHandler[ListSignInOrganizations, SignInChoicesView]):
    def __init__(self, logins: ConsoleLoginService) -> None:
        super().__init__()
        self._logins = logins

    async def do_handle(self, query: ListSignInOrganizations) -> SignInChoicesView:
        """The pending sign-in's memberships, read in a resolver unit, less those whose organization requires its
        provider, a break-glass admin's included (ADR 0049 decision 4)."""
        memberships, email = await _in_unit(
            TransactionSettings.resolver(query.request_id),
            lambda: self._logins.pending_memberships(query.pending_cookie),
            read_only=True,
        )
        return sign_in_choices(await _listable(self._logins, memberships, query.request_id), email)


@command_handler
@service
class ChooseSignInOrganizationHandler(CommandHandler[ChooseSignInOrganization, ChosenView]):
    """``chooseSignInOrganization`` (D160, D180): the pending cookie (401 without a live one), the CSRF token derived
    from it (403), the chosen membership read in a resolver unit, then the pending sign-in taken and the console
    session opened in the organization's unit. When the pending sign-in is gone, a retry of the same choice answers
    the session it opened; anything else answers 401."""

    def __init__(self, logins: ConsoleLoginService) -> None:
        super().__init__()
        self._logins = logins

    async def do_handle(self, command: ChooseSignInOrganization) -> ChosenView:
        cookie = command.pending_cookie
        if cookie is None or not secret_shaped(cookie):
            raise Unauthorized("Sign in first; the choice needs the pending sign-in.")
        if not pending_csrf_matches(cookie, command.csrf):
            raise Forbidden("The X-Baton-CSRF header is missing or wrong.")
        resolver = TransactionSettings.resolver(command.request_id)
        choice = await _in_unit(resolver, lambda: self._logins.choice(cookie, command.slug), read_only=True)
        if choice is not None:
            chosen = choice
            signed = await _in_unit(
                TransactionSettings.system(chosen.org_id, command.request_id),
                lambda: self._logins.open_chosen(cookie, chosen),
            )
            if signed is not None:
                return ChosenView(_signed_in_view(signed), chosen.organization)
        retried = await _in_unit(resolver, lambda: self._logins.retried_choice(cookie, command.slug), read_only=True)
        if retried is not None:
            again = retried
            signed = await _in_unit(
                TransactionSettings.system(again.org_id, command.request_id),
                lambda: self._logins.answer_retried(cookie, again),
                read_only=True,
            )
            if signed is not None:
                return ChosenView(_signed_in_view(signed), again.organization)
        raise Unauthorized("The sign-in waited more than 5 minutes for a choice or was used already; sign in again.")


@command_handler
@service
class EndConsoleSessionHandler(CommandHandler[EndConsoleSession, None]):
    def __init__(self, logins: ConsoleLoginService, console_sessions: ConsoleSessionStore) -> None:
        super().__init__()
        self._logins = logins
        self._console_sessions = console_sessions

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: EndConsoleSession) -> None:
        principal = command.principal
        if principal.console_session_id is None:
            raise Forbidden("Only a console session signs out here.")
        session = await self._console_sessions.get(principal.org_id, principal.console_session_id)
        if session is not None:
            await self._logins.logout(session)


# -- person confirmations of the device CLI (ADR 0047) ---------------------------------------------------------------


@query_handler
@service
class GetPersonConfirmationHandler(QueryHandler[GetPersonConfirmation, ConfirmationView]):
    def __init__(self, confirmations: PersonConfirmationService) -> None:
        super().__init__()
        self._confirmations = confirmations

    @transactional(read_only=True)
    async def do_handle(self, query: GetPersonConfirmation) -> ConfirmationView:
        return await self._confirmations.view(query.principal, query.confirmation_id)


@command_handler
@service
class ApprovePersonConfirmationHandler(CommandHandler[ApprovePersonConfirmation, ConfirmationView]):
    def __init__(self, confirmations: PersonConfirmationService, console_sessions: ConsoleSessionStore) -> None:
        super().__init__()
        self._confirmations = confirmations
        self._console_sessions = console_sessions

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: ApprovePersonConfirmation) -> ConfirmationView:
        principal = command.principal
        if principal.console_session_id is None:
            raise Forbidden("A person confirmation is approved in the console.")
        if await self._console_sessions.get(principal.org_id, principal.console_session_id) is None:
            raise Unauthorized("The console session ended; sign in again.")
        return await self._confirmations.approve(principal, command.confirmation_id)


@command_handler
@service
class DeclinePersonConfirmationHandler(CommandHandler[DeclinePersonConfirmation, ConfirmationView]):
    def __init__(self, confirmations: PersonConfirmationService) -> None:
        super().__init__()
        self._confirmations = confirmations

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: DeclinePersonConfirmation) -> ConfirmationView:
        return await self._confirmations.decline(command.principal, command.confirmation_id)
