"""Sign-in through an organization's own provider, and the record of every refused sign-in (ADR 0049 decisions 2 to
6, 11 and 12, ADR 0051 decision 1, ADR 0052 decision 3).

A login attempt bound to an organization's provider (``LoginAttempt.provider_id``) comes back to ``/auth/callback``
like every other. Its callback runs in three steps, so no network call happens inside a transaction:

1. in the organization's read-only unit, the provider's live settings and their secret, opened (the provider must
   still be on and its secret must not have ended);
2. outside any unit, the RFC 9207 ``iss`` check, the code exchange and the ID token's signature with that provider's
   own key set;
3. in the organization's unit, the checks of ``check_sign_in`` against database time, then the member: the one the
   identity is linked to, or a new one who joins by an invitation, a verified domain or a mapped group. An identity
   whose verified email an active or deactivated member holds joins nobody (``link-required``, D342, D353). The
   person's mapped teams follow the ID token's groups (decision 6), each team locked before its leads are counted,
   and the console session opens with the provider and the identity it came through.

A refusal rolls its unit back. ``record_refusal`` then journals ``sign_in.refused`` in a unit of its own, with
baton's fixed reason word and only what baton knows (the attempt id, the purpose, the provider, the member), at most
60 per organization per hour of database time; the rest of the hour is counted in ``sign_in_refusal_counts`` for
the hourly ``sign_in.refusals_counted`` (a slice without the counts store only logs them, with the attempt id).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from pyfly.container import service
from pyfly.logging import get_logger

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.configuration import BatonProperties
from baton_server.identity.application.outbound import (
    ConsoleSessionStarter,
    OrganizationProviderClient,
    ProviderStepFailed,
    RateLimiter,
    SecretSealer,
)
from baton_server.identity.application.ports import (
    ConsoleSessionStore,
    GroupMappingStore,
    IdentityLinkRepository,
    IdentityProviderRepository,
    InvitationRepository,
    LinkedVia,
    LoginAttemptStore,
    MappedMemberships,
    MemberIdentity,
    MemberIdentityRepository,
    MemberNotices,
    MemberRepository,
    OrganizationRepository,
    ProjectDirectory,
    SignInRoute,
    StoredGroupMapping,
    TeamRepository,
    VerifiedDomainRepository,
)
from baton_server.identity.application.teams import team_roles_changed
from baton_server.identity.domain.console import (
    STEP_UP_WINDOW,
    ConsoleSession,
    LoginAttempt,
    LoginPurpose,
    LoginStart,
    SessionPurpose,
)
from baton_server.identity.domain.events import TeamMemberRemoved
from baton_server.identity.domain.group_sync import GroupSync, SyncPlan, TeamChange
from baton_server.identity.domain.joining import Joining, JoinRoute, joining
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus
from baton_server.identity.domain.providers import (
    CheckedIdentity,
    GroupsState,
    ProviderKind,
    ProviderRefusal,
    ProviderSettings,
    RefusalReason,
    check_sign_in,
)
from baton_server.identity.domain.sign_in_policy import IdentityProvider, ProviderStatus, SecretUnreadable
from baton_server.identity.domain.teams import TeamMembership, TeamRole
from baton_server.journal.application.api import EntryQuery, Journal
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, Unauthorized, Unavailable
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.facts import FactPublisher
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole
from baton_server.shared.kernel.text import sanitize_inline

_log = get_logger(__name__)

REFUSALS_PER_HOUR = 60
_A_SECOND = dt.timedelta(seconds=1)
NOTICE_PER_DAY = dt.timedelta(days=1)
_NOTICE_NAME = {
    ProviderKind.ENTRA_ID: "An Entra ID",
    ProviderKind.GOOGLE_WORKSPACE: "A Google Workspace",
    ProviderKind.OIDC: "An OpenID Connect",
}
_GONE = "The sign-in expired or was used already; start again."


class SignInRefused(Forbidden):
    """A callback that opens no console session for a reason ``sign_in.refused`` journals: the console's problem
    slug and fixed words, the reason word, and the member baton itself knows the refusal concerns (the attempt's
    member, the member a checked identity links to, or with ``email_of_member`` the member who holds the email).
    ``organization`` is the slug the console's redirect names (openapi ``consoleCallback``): the organization the
    person chose, as sent, the deployment's only one, or the one that invited them; None when baton found it by
    searching the deployment or the sign-in was for none."""

    def __init__(
        self,
        message: str,
        *,
        slug: ProblemType,
        reason: RefusalReason,
        member_id: uuid.UUID | None = None,
        organization: str | None = None,
    ) -> None:
        super().__init__(message, slug=slug)
        self.reason = reason
        self.member_id = member_id
        self.organization = organization


def refused_by_provider(failure: ProviderStepFailed) -> SignInRefused:
    """A provider call that refused the sign-in: the console says only that the provider did not sign them in."""
    return SignInRefused(
        "The identity provider did not sign you in.", slug=ProblemType.ACCESS_DENIED, reason=failure.reason
    )


def refused_by_check(refusal: ProviderRefusal) -> SignInRefused:
    return SignInRefused(str(refusal), slug=ProblemType.ACCESS_DENIED, reason=refusal.reason)


@dataclass(frozen=True, slots=True)
class RefusalCount:
    """How many refusals of one hour, reason and provider went past the hour's first 60."""

    hour: dt.datetime
    reason: RefusalReason
    provider_id: uuid.UUID | None
    count: int


class SignInRefusalCounts(Protocol):
    """``sign_in_refusal_counts`` (D381): the refusals of an hour past its first 60, by reason and provider, kept
    until the hourly job journals them as ``sign_in.refusals_counted``."""

    async def count(
        self, org_id: uuid.UUID, *, hour: dt.datetime, reason: RefusalReason, provider_id: uuid.UUID | None
    ) -> None:
        """One more refusal of ``hour`` (the whole hour of database time), ``reason`` and ``provider_id``."""
        ...

    async def take(self, org_id: uuid.UUID, *, before: dt.datetime) -> Sequence[RefusalCount]:
        """Remove and answer the counts of the hours that start before ``before``, by hour, reason, then provider."""
        ...


class NoticeKind(StrEnum):
    """The admins' once-a-day sign-in notices (``sign_in_notices_sent.kind``)."""

    EMAIL_OF_MEMBER = "email_of_member"
    GROUPS_UNREAD = "groups_unread"


class SignInNoticeMarks(Protocol):
    """``sign_in_notices_sent`` (revision 0053, D460, AC-395): one mark per kind, member, provider and day of database
    time, inserted if absent in the unit that sends the notice, so a restart or a second replica sends none twice."""

    async def first_today(
        self, org_id: uuid.UUID, *, kind: NoticeKind, member_id: uuid.UUID, provider_id: uuid.UUID, day: dt.date
    ) -> bool:
        """Mark the day's notice; True only for the call whose insert added the mark."""
        ...

    async def forget_before(self, org_id: uuid.UUID, *, day: dt.date) -> int:
        """Remove the marks of the days before ``day``; how many went."""
        ...


@dataclass(frozen=True, slots=True)
class ProviderSignInUnderWay:
    """What a provider sign-in's callback needs between its units: the attempt, the provider's live settings and
    their opened secret (never logged: ``repr`` leaves it out)."""

    attempt: LoginAttempt
    provider: IdentityProvider
    settings: ProviderSettings
    client_secret: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class ProviderSignedIn:
    """A sign-in through the organization's provider that opened a console session."""

    session: ConsoleSession
    cookie: str = field(repr=False)
    csrf: str = field(repr=False)
    return_to: str
    joined: JoinRoute | None


@service
class ProviderSignIn:
    def __init__(
        self,
        providers: IdentityProviderRepository,
        sealer: SecretSealer,
        client: OrganizationProviderClient,
        organizations: OrganizationRepository,
        members: MemberRepository,
        identities: MemberIdentityRepository,
        invitations: InvitationRepository,
        domains: VerifiedDomainRepository,
        mappings: GroupMappingStore,
        teams: TeamRepository,
        mapped: MappedMemberships,
        projects: ProjectDirectory,
        sessions: ConsoleSessionStore,
        attempts: LoginAttemptStore,
        sessions_starter: ConsoleSessionStarter,
        notices: MemberNotices,
        limiter: RateLimiter,
        journal: Journal,
        facts: FactPublisher,
        clock: DatabaseClock,
        properties: BatonProperties,
        refusal_counts: SignInRefusalCounts | None = None,
        links: IdentityLinkRepository | None = None,
        notice_marks: SignInNoticeMarks | None = None,
    ) -> None:
        """``links`` is the application's (always registered); a slice without it refuses a link's callback.
        ``notice_marks`` is the application's too; a slice without it keeps the once-a-day notices in this process's
        rate limiter."""
        self._providers = providers
        self._sealer = sealer
        self._client = client
        self._organizations = organizations
        self._members = members
        self._identities = identities
        self._invitations = invitations
        self._domains = domains
        self._mappings = mappings
        self._teams = teams
        self._mapped = mapped
        self._projects = projects
        self._sessions = sessions
        self._attempts = attempts
        self._sessions_starter = sessions_starter
        self._notices = notices
        self._limiter = limiter
        self._journal = journal
        self._facts = facts
        self._clock = clock
        self._redirect_uri = properties.callback_uri
        self._refusal_counts = refusal_counts
        self._links = links
        self._notice_marks = notice_marks

    # -- routing at consoleLogin (decision 4) ---------------------------------------------------------------------

    async def provider_on(self, org_id: uuid.UUID) -> tuple[uuid.UUID, ProviderSettings] | None:
        """In the organization's read-only unit: its provider and live settings while the provider is on."""
        stored = await self._providers.current(org_id)
        provider = stored.provider if stored is not None else None
        if provider is None or provider.status is not ProviderStatus.ON or provider.live is None:
            return None
        return provider.id, provider.live.settings

    async def route_of(self, domain: str) -> SignInRoute | None:
        """In a resolver unit: the organization that verified ``domain`` while its provider is on."""
        return await self._domains.route(domain)

    async def session_provider(self, org_id: uuid.UUID, session_id: uuid.UUID) -> uuid.UUID | None:
        """In the organization's read-only unit: the provider a live console session came through, for its
        step-up (decision 11); None for the deployment provider."""
        session = await self._sessions.get(org_id, session_id)
        if session is None or not session.live(await self._clock.now()):
            return None
        return session.provider_id

    async def prepare(self, provider_id: uuid.UUID, settings: ProviderSettings) -> None:
        """Outside any unit: the provider's discovery document and key set, so the authorization URL needs no
        network call; a provider that cannot be read answers 503."""
        try:
            await self._client.prepare(provider_id, settings)
        except ProviderStepFailed:
            raise Unavailable(
                "The organization's identity provider cannot be reached; try again in a minute.",
                retry_after_seconds=60,
            ) from None

    async def start(
        self,
        *,
        org_id: uuid.UUID,
        provider_id: uuid.UUID,
        settings: ProviderSettings,
        return_to: str | None,
        step_up: bool,
        login_hint: str | None,
    ) -> LoginStart:
        """In a resolver unit: the login attempt bound to the organization and its provider, and the provider's
        authorization URL (``login_hint`` passed on; a step-up asks for a new sign-in) with the browser secret for the
        login cookie."""
        attempt = LoginAttempt.start(
            return_to=return_to,
            now=await self._clock.now(),
            max_age_seconds=0 if step_up else None,
            purpose=LoginPurpose.STEP_UP if step_up else LoginPurpose.SIGN_IN,
            org_id=org_id,
            provider_id=provider_id,
            login_hint=login_hint,
        )
        url = self._client.authorization_url(
            provider_id,
            settings,
            redirect_uri=self._redirect_uri,
            state=attempt.state,
            nonce=attempt.nonce,
            code_challenge=attempt.code_challenge,
            login_hint=attempt.login_hint,
            fresh=step_up,
        )
        if url is None:
            raise Unavailable(
                "The organization's identity provider cannot be reached; try again in a minute.",
                retry_after_seconds=60,
            )
        await self._attempts.put(attempt)
        return attempt.started(url)

    # -- the callback --------------------------------------------------------------------------------------------

    async def under_way(self, attempt: LoginAttempt) -> ProviderSignInUnderWay:
        """In the organization's read-only unit: the provider is still on and its secret opens and has not ended."""
        if attempt.org_id is None or attempt.provider_id is None:
            raise ValueError("not an organization provider's attempt")
        stored = await self._providers.get(attempt.org_id, attempt.provider_id)
        provider = stored.provider if stored is not None else None
        if provider is None or provider.status is not ProviderStatus.ON or provider.live is None:
            raise Unauthorized(_GONE)
        secret = provider.live.secret
        now = await self._clock.now()
        if secret.ends_on is not None and secret.ends_on < now.date():
            raise SignInRefused(
                "The organization's sign-in settings need a new client secret; ask an admin.",
                slug=ProblemType.ACCESS_DENIED,
                reason=RefusalReason.SECRET_ENDED,
                member_id=attempt.member_id,
            )
        try:
            opened = self._sealer.open(secret, org_id=provider.org_id, provider_id=provider.id)
        except SecretUnreadable:
            raise SignInRefused(
                "The organization's sign-in settings need a new client secret; ask an admin.",
                slug=ProblemType.ACCESS_DENIED,
                reason=RefusalReason.TOKEN_REQUEST,
                member_id=attempt.member_id,
            ) from None
        return ProviderSignInUnderWay(attempt, provider, provider.live.settings, opened)

    async def exchange(self, under_way: ProviderSignInUnderWay, code: str, iss: str | None) -> dict[str, Any]:
        """Outside any unit: ``iss``, the code exchange and the ID token's signature with the provider's key set."""
        try:
            return dict(
                await self._client.sign_in(
                    under_way.provider.id,
                    under_way.settings,
                    client_secret=under_way.client_secret,
                    code=code,
                    code_verifier=under_way.attempt.code_verifier,
                    redirect_uri=self._redirect_uri,
                    iss=iss,
                )
            )
        except ProviderStepFailed as failed:
            raise refused_by_provider(failed) from None

    async def complete(
        self, under_way: ProviderSignInUnderWay, claims: dict[str, Any], *, replaces: uuid.UUID | None
    ) -> ProviderSignedIn:
        """In the organization's unit: check the ID token, find or join the member, sync their mapped teams and open
        the console session (a step-up ends the session it renews)."""
        attempt = under_way.attempt
        org_id = under_way.provider.org_id
        provider = under_way.provider
        now = await self._clock.now()
        try:
            identity = check_sign_in(
                claims, settings=under_way.settings, nonce=attempt.nonce, now=now, fresh=attempt.fresh
            )
        except ProviderRefusal as refusal:
            raise refused_by_check(refusal) from None
        member, linked, joined = await self._member_for(org_id, provider, identity, now)
        await self._identities.record_sign_in(org_id, linked.id)
        if replaces is not None:
            previous = await self._sessions.get(org_id, replaces)
            if previous is not None and previous.member_id == member.id and previous.ended_at is None:
                previous.end(now)
                await self._sessions.save(previous)
                await self._sessions_starter.end_console_session(org_id, previous.baton_session_id, replaced=True)
        baton_session_id = await self._sessions_starter.start_console_session(org_id, member.id)
        session, cookie, csrf = ConsoleSession.open(
            org_id=org_id,
            session_id=uuid7(),
            member_id=member.id,
            baton_session_id=baton_session_id,
            now=now,
            # A provider that names no sign-in time proves no recent one: the session needs a step-up for privileged
            # work, as for the deployment provider (D308).
            auth_time=identity.auth_time if identity.auth_time is not None else now - STEP_UP_WINDOW - _A_SECOND,
            provider_id=provider.id,
            purpose=SessionPurpose.FULL,
            identity_id=linked.id,
        )
        await self._sessions.add(session)
        await self._sync_teams(org_id, provider, member, identity, session)
        return ProviderSignedIn(session, cookie, csrf, attempt.return_to, joined)

    async def complete_link(
        self, under_way: ProviderSignInUnderWay, claims: dict[str, Any], *, replaces: uuid.UUID | None
    ) -> ProviderSignedIn:
        """A link's callback (``startMyIdentityLink``, D296), in the organization's unit: check the ID token, record
        the identity on the link's member (or find it there already), mark the link used, and open a console session
        through the provider that ends the browser's link-only session. An identity linked to another member of the
        organization is refused (``transition-not-allowed``, journaled ``identity_linked_elsewhere``) and changes
        nothing; a link used, revoked or expired meanwhile signs nobody in."""
        attempt = under_way.attempt
        provider = under_way.provider
        org_id = provider.org_id
        links = self._links
        if links is None or attempt.member_id is None or attempt.target_id is None:
            raise Unauthorized(_GONE)
        now = await self._clock.now()
        try:
            identity = check_sign_in(
                claims, settings=under_way.settings, nonce=attempt.nonce, now=now, fresh=attempt.fresh
            )
        except ProviderRefusal as refusal:
            raise refused_by_check(refusal) from None
        member = await self._members.get(org_id, attempt.member_id)
        if member is None or not member.active or member.kind is not MemberKind.PERSON:
            raise SignInRefused(
                "Your membership of this organization is not active.",
                slug=ProblemType.MEMBERSHIP_INACTIVE,
                reason=RefusalReason.MEMBER_INACTIVE,
                member_id=attempt.member_id,
            )
        found = await self._identities.find(org_id, provider.id, identity.issuer, identity.subject)
        if found is not None and found.member_id != member.id:
            raise SignInRefused(
                "That identity belongs to another member of this organization; nothing changed.",
                slug=ProblemType.TRANSITION_NOT_ALLOWED,
                reason=RefusalReason.IDENTITY_LINKED_ELSEWHERE,
                member_id=member.id,
            )
        events: list[EntryDraft] = []
        linked = found
        if linked is None:
            linked = MemberIdentity(
                org_id=org_id,
                id=uuid7(),
                member_id=member.id,
                provider_id=provider.id,
                issuer=identity.issuer,
                subject=identity.subject,
                subject_hash=identity.identity_key,
                linked_via=LinkedVia.LINK,
                pairwise_sub=identity.pairwise_sub,
            )
            if not await self._identities.add(linked):
                raise Unauthorized(_GONE)
            events.append(
                EntryDraft(
                    "member.identity_linked",
                    "member",
                    member.id,
                    {"identity": str(linked.id), "provider": str(provider.id), "via": LinkedVia.LINK.value},
                )
            )
        used = await links.use(org_id, attempt.target_id, linked.id)
        if used is None:
            raise Unauthorized("The link expired or was used already; ask an admin for a new one.")
        events.append(
            EntryDraft(
                "identity_link.used",
                "identity_link",
                used.id,
                {"member": str(member.id), "provider": str(provider.id)},
            )
        )
        await self._record(org_id, member.id, events)
        await self._identities.record_sign_in(org_id, linked.id)
        if replaces is not None:
            previous = await self._sessions.get(org_id, replaces)
            if previous is not None and previous.member_id == member.id and previous.ended_at is None:
                previous.end(now)
                await self._sessions.save(previous)
                await self._sessions_starter.end_console_session(org_id, previous.baton_session_id, replaced=True)
        baton_session_id = await self._sessions_starter.start_console_session(org_id, member.id)
        session, cookie, csrf = ConsoleSession.open(
            org_id=org_id,
            session_id=uuid7(),
            member_id=member.id,
            baton_session_id=baton_session_id,
            now=now,
            auth_time=identity.auth_time if identity.auth_time is not None else now - STEP_UP_WINDOW - _A_SECOND,
            provider_id=provider.id,
            purpose=SessionPurpose.FULL,
            identity_id=linked.id,
        )
        await self._sessions.add(session)
        await self._sync_teams(org_id, provider, member, identity, session)
        return ProviderSignedIn(session, cookie, csrf, attempt.return_to, None)

    async def _member_for(
        self, org_id: uuid.UUID, provider: IdentityProvider, identity: CheckedIdentity, now: dt.datetime
    ) -> tuple[Member, MemberIdentity, JoinRoute | None]:
        """The member the identity is linked to, or the one who joins now (ADR 0049 decision 5): never by email."""
        found = await self._identities.find(org_id, provider.id, identity.issuer, identity.subject)
        if found is not None:
            member = await self._members.get(org_id, found.member_id)
            if member is None or not member.active:
                raise SignInRefused(
                    "Your membership of this organization is not active.",
                    slug=ProblemType.MEMBERSHIP_INACTIVE,
                    reason=RefusalReason.MEMBER_INACTIVE,
                    member_id=found.member_id,
                )
            return member, found, None
        verified = identity.verified_email
        invitation = (
            await self._invitations.find_open_for(
                org_id, email=verified, issuer=identity.issuer, subject=identity.subject
            )
            if verified is not None
            else None
        )
        mappings = await self._mappings.list(org_id, provider.id)
        route = joining(
            identity,
            linked_member_id=None,
            invitation_id=invitation.id if invitation is not None and invitation.email is not None else None,
            provider_accepted=True,
            joinable_domains=await self._domains.joinable(org_id),
            mapped_groups={mapping.group_value for mapping in mappings},
            organizations_own_provider=True,
        )
        if route.route is JoinRoute.NOBODY:
            raise SignInRefused(
                "Ask an admin of this organization for an invitation.",
                slug=ProblemType.INVITATION_REQUIRED,
                reason=RefusalReason.NOT_A_MEMBER,
            )
        # D342, D353: a member's verified email never makes a second member, by any route but a link.
        holders = await self._members.holding_email(org_id, verified) if verified is not None else ()
        if holders:
            raise SignInRefused(
                "Ask an admin of this organization for a link.",
                slug=ProblemType.LINK_REQUIRED,
                reason=RefusalReason.EMAIL_OF_MEMBER,
                member_id=holders[0].id,
            )
        member, joined_team = await self._join(org_id, provider, identity, route, invitation, now)
        identity_row = MemberIdentity(
            org_id=org_id,
            id=uuid7(),
            member_id=member.id,
            provider_id=provider.id,
            issuer=identity.issuer,
            subject=identity.subject,
            subject_hash=identity.identity_key,
            linked_via=_LINKED_VIA[route.route],
            pairwise_sub=identity.pairwise_sub,
        )
        if not await self._identities.add(identity_row):
            # A concurrent first sign-in of the same identity linked it first: this one starts again.
            raise Unauthorized(_GONE)
        await self._record(
            org_id,
            member.id,
            [
                EntryDraft(
                    "member.joined", "member", member.id, {"via": route.route.value, "provider": str(provider.id)}
                ),
                EntryDraft(
                    "member.identity_linked",
                    "member",
                    member.id,
                    {"identity": str(identity_row.id), "provider": str(provider.id), "via": route.route.value},
                ),
            ],
        )
        if joined_team is not None:
            await team_roles_changed(self._facts, org_id, await self._team_projects(org_id, joined_team))
        return member, identity_row, route.route

    async def _join(
        self,
        org_id: uuid.UUID,
        provider: IdentityProvider,
        identity: CheckedIdentity,
        route: Joining,
        invitation: Any,
        now: dt.datetime,
    ) -> tuple[Member, uuid.UUID | None]:
        """The new member, and the team they joined: an invitation's, or the default team through a verified domain;
        None when they joined none."""
        organization = await self._organizations.get(org_id)
        if organization is None:
            raise Unauthorized(_GONE)
        role = invitation.org_role if route.route is JoinRoute.INVITATION and invitation is not None else OrgRole.MEMBER
        member = Member(
            org_id=org_id,
            id=uuid7(),
            kind=MemberKind.PERSON,
            status=MemberStatus.ACTIVE,
            org_role=role,
            display_name=_display_name(identity),
            created_at=now,
            email=identity.verified_email,
        )
        await self._members.add(member)
        if route.route is JoinRoute.INVITATION and invitation is not None:
            if not await self._invitations.accept(org_id, invitation.id, member.id, now):
                raise Unauthorized(_GONE)
            if invitation.team_id is not None:
                team_role = invitation.team_role or TeamRole.MEMBER
                await self._teams.put_member(org_id, TeamMembership(invitation.team_id, member.id, team_role))
                return member, invitation.team_id
        elif route.route is JoinRoute.DOMAIN:
            await self._teams.put_member(
                org_id, TeamMembership(organization.default_team_id, member.id, TeamRole.MEMBER)
            )
            return member, organization.default_team_id
        return member, None

    # -- group mappings at sign-in (decision 6, D291) ----------------------------------------------------------------

    async def _sync_teams(
        self,
        org_id: uuid.UUID,
        provider: IdentityProvider,
        member: Member,
        identity: CheckedIdentity,
        session: ConsoleSession,
    ) -> None:
        """Every team the sign-in could change is locked, in id order, before its memberships are read and its leads
        counted, so two sign-ins that each take out one of a team's two leads cannot both pass (the last lead
        stays)."""
        if identity.groups_state is GroupsState.NOT_SENT:
            return
        stored = await self._mappings.list(org_id, provider.id)
        if identity.groups_state is not GroupsState.PRESENT:
            await self._groups_unread(org_id, provider, member)
            return
        before = await self._mapped.sourced_memberships_of(org_id, member.id)
        present = set(identity.groups or ())
        touched = {mapping.team_id for mapping in stored if mapping.group_value in present}
        touched |= {membership.team_id for membership in before}
        if not touched:
            return
        for team_id in sorted(touched, key=str):
            await self._teams.lock(org_id, team_id)
        current = await self._mapped.sourced_memberships_of(org_id, member.id)
        plan = GroupSync.plan(
            current,
            groups=identity.groups,
            groups_state=identity.groups_state,
            mappings=[mapping.mapping for mapping in stored],
            lead_counts=await self._mapped.lead_counts(org_id, sorted(touched, key=str)),
        )
        await self._apply(org_id, provider, member, session, plan, stored, present)

    async def _apply(
        self,
        org_id: uuid.UUID,
        provider: IdentityProvider,
        member: Member,
        session: ConsoleSession,
        plan: SyncPlan,
        stored: Sequence[StoredGroupMapping],
        present: set[str],
    ) -> None:
        via = {"via": "mapping", "provider": str(provider.id), "console_session": str(session.id)}
        events: list[EntryDraft] = []
        kept = list(plan.kept_last_lead)
        changed: list[uuid.UUID] = []
        for change in plan.changes:
            if change.role is not None:
                mapping = _mapping_for(stored, change, present)
                if mapping is None or not await self._mapped.put_mapped_member(
                    org_id, TeamMembership(change.team_id, member.id, change.role), mapping.id
                ):
                    continue
                kind = "team.member_added" if change.before is None else "team.role_changed"
                events.append(
                    EntryDraft(
                        kind, "team", change.team_id, {"member": str(member.id), "role": change.role.value, **via}
                    )
                )
                changed.append(change.team_id)
                continue
            receiver = await self._receiver(org_id, change.team_id, member.id)
            if receiver is None:
                kept.append(change.team_id)
                continue
            handoff_id = uuid7()
            await self._teams.remove_member(org_id, change.team_id, member.id)
            projects = await self._team_projects(org_id, change.team_id)
            await self._facts.publish(
                TeamMemberRemoved(
                    org_id=org_id,
                    team_id=change.team_id,
                    member_id=member.id,
                    work_to=receiver,
                    handoff_id=handoff_id,
                    project_ids=projects,
                )
            )
            events.append(
                EntryDraft(
                    "team.member_removed",
                    "team",
                    change.team_id,
                    {"member": str(member.id), "handoff": str(handoff_id), **via},
                )
            )
            changed.append(change.team_id)
        for team_id in kept:
            events.append(
                EntryDraft(
                    "team.mapping_kept_lead", "team", team_id, {"member": str(member.id), "provider": str(provider.id)}
                )
            )
        if events:
            await self._record(org_id, member.id, events)
        for team_id in changed:
            await team_roles_changed(self._facts, org_id, await self._team_projects(org_id, team_id))
        for team_id in kept:
            leads = [
                one.member_id
                for one in await self._teams.members(org_id, team_id)
                if one.role is TeamRole.LEAD and one.member_id != member.id
            ]
            team = await self._teams.get(org_id, team_id)
            name = sanitize_inline(team.name) if team is not None else "a team"
            await self._notices.tell(
                org_id,
                sorted({*leads, *await self._members.active_admin_ids(org_id)} - {member.id}, key=str),
                summary=(
                    f"A group mapping would have taken {sanitize_inline(member.display_name)} out of {name}, its "
                    "last lead; they stay until another lead is named."
                ),
                ref_type="team",
                ref_id=encode("team", team_id),
            )

    async def _receiver(self, org_id: uuid.UUID, team_id: uuid.UUID, member_id: uuid.UUID) -> uuid.UUID | None:
        """Who takes the open work of a member a mapping takes out: the team's first other active lead, by when they
        joined; None when the team has none (the member then stays, as for the last lead)."""
        leads = sorted(
            (one for one in await self._teams.members(org_id, team_id) if one.role is TeamRole.LEAD),
            key=lambda one: (one.added_at or dt.datetime.min.replace(tzinfo=dt.UTC), str(one.member_id)),
        )
        for lead in leads:
            if lead.member_id == member_id:
                continue
            found = await self._members.get(org_id, lead.member_id)
            if found is not None and found.active and found.kind is MemberKind.PERSON:
                return found.id
        return None

    async def _team_projects(self, org_id: uuid.UUID, team_id: uuid.UUID) -> tuple[uuid.UUID, ...]:
        return tuple(project.id for project in await self._projects.team_projects(org_id, team_id))

    async def _groups_unread(self, org_id: uuid.UUID, provider: IdentityProvider, member: Member) -> None:
        """An overage or no groups claim from a kind that sends one changes no team; the admins get one notice per
        person per day (decision 6)."""
        now = await self._clock.now()
        if not await self._first_today(NoticeKind.GROUPS_UNREAD, org_id, member.id, provider.id, now):
            return
        # The settings page's groups_overage notice reads this entry (events.md, operation.reported).
        await self._journal.record(
            org_id,
            ChainRef.organization(org_id),
            [
                EntryDraft(
                    "operation.reported",
                    "org",
                    org_id,
                    {"kind": "provider_groups_overage", "target": str(member.id)},
                )
            ],
            Attribution.system(org_id),
        )
        await self._notices.tell(
            org_id,
            await self._members.active_admin_ids(org_id),
            summary=(
                f"{sanitize_inline(member.display_name)} signed in without a usable groups claim, so their mapped "
                "teams did not change."
            ),
            ref_type="identity_provider",
            ref_id=encode("idp", provider.id),
        )

    # -- refusals (ADR 0051 decision 1) --------------------------------------------------------------------------

    async def record_refusal(self, attempt: LoginAttempt, refused: SignInRefused, org_id: uuid.UUID | None) -> None:
        """In ``org_id``'s own unit, after the refusal rolled its unit back: ``sign_in.refused``, at most 60 per
        organization per hour; with ``email_of_member``, the admins' notice once per member, provider and day. A
        refusal bound to no organization is only logged, with the attempt id."""
        _log.info(
            "sign-in refused",
            attempt=str(attempt.record_id),
            reason=refused.reason.value,
            purpose=attempt.purpose.value,
        )
        if org_id is None:
            return
        now = await self._clock.now()
        hour = now.replace(minute=0, second=0, microsecond=0)
        earlier = await self._journal.entries(
            org_id,
            EntryQuery(type_prefixes=("sign_in.refused",), since=hour),
            PageRequest(limit=REFUSALS_PER_HOUR),
        )
        if len(earlier.items) >= REFUSALS_PER_HOUR:
            if self._refusal_counts is not None:
                await self._refusal_counts.count(
                    org_id, hour=hour, reason=refused.reason, provider_id=attempt.provider_id
                )
            return
        payload: dict[str, Any] = {
            "attempt": str(attempt.record_id),
            "purpose": attempt.purpose.value,
            "provider": str(attempt.provider_id) if attempt.provider_id is not None else None,
            "reason": refused.reason.value,
            "member": str(refused.member_id) if refused.member_id is not None else None,
        }
        subject = ("identity_provider", attempt.provider_id) if attempt.provider_id is not None else ("org", org_id)
        await self._journal.record(
            org_id,
            ChainRef.organization(org_id),
            [EntryDraft("sign_in.refused", subject[0], subject[1], payload)],
            Attribution.system(org_id),
        )
        if refused.reason is RefusalReason.EMAIL_OF_MEMBER and refused.member_id is not None:
            await self._email_of_member_notice(org_id, attempt, refused.member_id, now)

    async def _email_of_member_notice(
        self, org_id: uuid.UUID, attempt: LoginAttempt, member_id: uuid.UUID, now: dt.datetime
    ) -> None:
        """One notice per member, provider and day to every admin; it names the member and the provider's kind,
        never the identity (ADR 0052 decision 3, D357). The member, organization and provider are read before the
        day's mark: the mark's foreign keys name the member and the provider, so marking one that is gone would fail
        the unit and take the ``sign_in.refused`` entry with it."""
        if attempt.provider_id is None:
            return
        member = await self._members.get(org_id, member_id)
        organization = await self._organizations.get(org_id)
        stored = await self._providers.get(org_id, attempt.provider_id)
        if member is None or organization is None or stored is None:
            return
        if not await self._first_today(NoticeKind.EMAIL_OF_MEMBER, org_id, member_id, attempt.provider_id, now):
            return
        who = sanitize_inline(member.display_name)
        where = sanitize_inline(organization.name)
        kind = _NOTICE_NAME[stored.kind]
        if member.status is MemberStatus.DEACTIVATED:
            summary = (
                f"{kind} identity with {who}'s email tried to join {where}. {who} is deactivated: if it is theirs, "
                "reactivate them in People, then send them a link from Organization > Sign-in."
            )
        else:
            summary = (
                f"{kind} identity with {who}'s email tried to join {where}. If it is theirs, send them a link from "
                "Organization > Sign-in."
            )
        await self._notices.tell(
            org_id,
            await self._members.active_admin_ids(org_id),
            summary=summary,
            ref_type="member",
            ref_id=encode("mbr", member_id),
        )

    async def _first_today(
        self, kind: NoticeKind, org_id: uuid.UUID, member_id: uuid.UUID, provider_id: uuid.UUID, now: dt.datetime
    ) -> bool:
        """Whether this is the day's first notice of ``kind`` for the member and provider (the UTC day of database
        time): marked in PostgreSQL in the open unit, so it holds across restarts and replicas."""
        day = now.astimezone(dt.UTC).date()
        if self._notice_marks is not None:
            return await self._notice_marks.first_today(
                org_id, kind=kind, member_id=member_id, provider_id=provider_id, day=day
            )
        key = f"sign-in-{kind.value}:{org_id}:{member_id}:{provider_id}:{day.isoformat()}"
        return await self._limiter.allow(key, limit=1, per=NOTICE_PER_DAY) is None

    async def _record(self, org_id: uuid.UUID, member_id: uuid.UUID, events: Sequence[EntryDraft]) -> None:
        attribution = Attribution(
            org_id=org_id, trust=TrustLevel.CONSOLE, member_id=member_id, device_label=DeviceLabel.WEB_CONSOLE
        )
        await self._journal.record(org_id, ChainRef.organization(org_id), events, attribution)


_LINKED_VIA = {
    JoinRoute.INVITATION: LinkedVia.INVITATION,
    JoinRoute.DOMAIN: LinkedVia.DOMAIN,
    JoinRoute.GROUP: LinkedVia.GROUP,
}


def _mapping_for(
    stored: Sequence[StoredGroupMapping], change: TeamChange, present: set[str]
) -> StoredGroupMapping | None:
    """The mapping that makes ``change``: of a present group, to its team, with its role, the first by group."""
    for mapping in stored:
        if mapping.team_id == change.team_id and mapping.role is change.role and mapping.group_value in present:
            return mapping
    return None


def _display_name(identity: CheckedIdentity) -> str:
    local = (identity.verified_email or "").split("@")[0]
    return " ".join((identity.name or local or "member").split())[:120] or "member"
