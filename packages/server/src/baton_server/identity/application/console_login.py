"""Console sign-in through the backend for frontend: ``/auth/login``, ``/auth/callback``, ``/auth/logout``
(ADR 0009, C-BE-03, C-BE-04, AB-19), and the choice of an organization for a person who belongs to several
(``/auth/organizations``, D160, D180, D181).

A choice is single use: the pending sign-in is taken in the chosen organization's unit together with the console
session it opens. A retried choice (its answer was lost) finds the pending sign-in gone and answers the same session
again, because that session's secrets derive from the pending secret and the organization; it does so only while
the session is live and no older than the pending sign-in could have been, so a pending cookie is worth no more
after the choice than before it.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from pyfly.container import service

from baton_protocol.ids import InvalidTypeIdError, decode, encode
from baton_protocol.problems import ProblemType
from baton_server.configuration import BatonProperties
from baton_server.identity.application.org_sign_in import SignInRefused
from baton_server.identity.application.outbound import ConsoleSessionStarter, OidcProvider
from baton_server.identity.application.ports import (
    ConsoleSessionStore,
    IdentityLinkRepository,
    IdentityMembership,
    IdentityProviderRepository,
    InvitationRepository,
    LinkedVia,
    LinkState,
    LoginAttemptStore,
    MemberIdentity,
    MemberIdentityRepository,
    MemberNotices,
    MemberRepository,
    OrganizationRepository,
    PendingSignInStore,
    ProjectDirectory,
    SignInPolicy,
    SignInPolicyRepository,
    TeamRepository,
)
from baton_server.identity.application.teams import team_roles_changed
from baton_server.identity.application.views import PendingSignInView, SignInChoicesView, SignInOrganization
from baton_server.identity.domain.console import (
    DEFAULT_RETURN,
    NO_SUBJECT,
    ConsoleSession,
    IdTokenClaims,
    LoginAttempt,
    LoginPurpose,
    LoginStart,
    PendingSignIn,
    SessionPurpose,
    check_id_token,
    chosen_session_secrets,
    second_factor_of,
    secret_hash,
    secret_shaped,
    signed_in_at,
)
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus, Organization
from baton_server.identity.domain.providers import RefusalReason, identity_key
from baton_server.identity.domain.sign_in_policy import ProviderStatus
from baton_server.identity.domain.teams import Invitation, TeamMembership, TeamRole
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, Unauthorized, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.facts import FactPublisher
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import OrgRole
from baton_server.shared.kernel.text import sanitize_inline


@dataclass(frozen=True, slots=True)
class SignedIn:
    session: ConsoleSession
    cookie: str
    csrf: str
    return_to: str
    joined: bool


@dataclass(frozen=True, slots=True)
class Choice:
    """The membership a pending sign-in chose, with the identity it was read for."""

    org_id: uuid.UUID
    member_id: uuid.UUID
    organization: SignInOrganization
    issuer: str
    subject: str


@dataclass(frozen=True, slots=True)
class RetriedChoice:
    org_id: uuid.UUID
    session_id: uuid.UUID
    organization: SignInOrganization


_PENDING_GONE = "The sign-in waited more than 5 minutes for a choice or was used already; sign in again."
_GONE_ATTEMPT = "The sign-in expired or was used already; start again."


def invitation_is_not_bootstrap(invitation: Invitation | None) -> bool:
    """A bootstrap invitation names the admin's issuer and subject, never an email: no member can hold it yet."""
    return invitation is None or invitation.oidc_subject is None


_INACTIVE = "Your membership of this organization is not active."


@service
class ConsoleLoginService:
    def __init__(
        self,
        provider: OidcProvider,
        attempts: LoginAttemptStore,
        pending: PendingSignInStore,
        organizations: OrganizationRepository,
        members: MemberRepository,
        invitations: InvitationRepository,
        teams: TeamRepository,
        sessions: ConsoleSessionStore,
        journal: Journal,
        clock: DatabaseClock,
        sessions_starter: ConsoleSessionStarter,
        properties: BatonProperties,
        projects: ProjectDirectory,
        facts: FactPublisher,
        identities: MemberIdentityRepository,
        policies: SignInPolicyRepository | None = None,
        providers: IdentityProviderRepository | None = None,
        notices: MemberNotices | None = None,
        links: IdentityLinkRepository | None = None,
    ) -> None:
        """``identities`` (``member_identities``) is the only link from a deployment provider identity to a member
        (ADR 0049 decision 3), so it is required. ``policies``, ``providers``, ``notices`` and ``links`` are the
        application's (always registered): a slice without them signs in as before organization providers, with no
        requirement of the organization's own provider, no break-glass and no link-only session. ``projects`` and
        ``facts`` tell the contexts that a person who joined a team holds a role in its projects, so they are
        required: without them a join would skip that re-check unseen."""
        self._provider = provider
        self._attempts = attempts
        self._pending = pending
        self._organizations = organizations
        self._members = members
        self._invitations = invitations
        self._teams = teams
        self._sessions = sessions
        self._journal = journal
        self._clock = clock
        self._sessions_starter = sessions_starter
        self._redirect_uri = properties.callback_uri
        self._policies = policies
        self._providers = providers
        self._identities = identities
        self._notices = notices
        self._links = links
        self._projects = projects
        self._facts = facts
        factor = properties.oidc.second_factor
        self._second_factor = (factor.amr, factor.acr)

    async def start(
        self,
        return_to: str | None,
        *,
        step_up: bool = False,
        organization: str | None = None,
        org_id: uuid.UUID | None = None,
        login_hint: str | None = None,
    ) -> LoginStart:
        """Keep ``state``, ``nonce``, the PKCE verifier, the organization named (and its id once known, so a refusal
        is journaled there), the typed email and the browser secret's hash server side; answer the deployment
        provider's URL to redirect to, with the browser secret for the login cookie."""
        attempt = LoginAttempt.start(
            return_to=return_to,
            now=await self._clock.now(),
            max_age_seconds=0 if step_up else None,
            organization=organization,
            org_id=org_id,
            login_hint=login_hint,
        )
        await self._attempts.put(attempt)
        return attempt.started(await self._provider.authorization_url(attempt, redirect_uri=self._redirect_uri))

    async def organization_by_slug(self, slug: str) -> Organization | None:
        """In a resolver unit: the organization a ``consoleLogin`` slug names, or None (an unknown slug behaves as
        none, so a slug cannot be probed)."""
        return await self._organizations.get_by_slug(slug)

    async def resolve_session(self, cookie_hash: bytes) -> tuple[uuid.UUID, uuid.UUID] | None:
        """In a resolver unit: the organization and console session a browser's cookie names."""
        return await self._sessions.resolve(cookie_hash)

    async def take_attempt(self, state: str) -> LoginAttempt | None:
        """In a resolver unit of its own, which commits: remove and return the attempt ``state`` names, or None when it
        is unknown or used already (single use, C-BE-03). It refuses nothing: ``accept_attempt`` decides after this
        unit commits, because a refusal raised inside it would roll the removal back and leave a refused attempt
        usable."""
        return await self._attempts.take(state) if state else None

    async def accept_attempt(self, attempt: LoginAttempt | None, browser: str | None) -> LoginAttempt:
        """In a read-only unit, after the unit that took ``attempt`` committed: the attempt goes on only while it is
        live and in the browser that started it. ``browser`` is the login cookie the callback brought; a missing or
        different one answers as an expired sign-in, so a callback URL opened in another browser signs nobody in there
        (login CSRF), and the attempt is used up already. A broker attempt's handle was never sent to a provider, so a
        callback that names it is refused the same way."""
        if (
            attempt is None
            or attempt.expired(await self._clock.now())
            or attempt.purpose is LoginPurpose.BROKER
            or not attempt.started_in(browser)
        ):
            raise Unauthorized(_GONE_ATTEMPT)
        return attempt

    async def browser_member(self, org_id: uuid.UUID, session_id: uuid.UUID) -> uuid.UUID | None:
        """In ``org_id``'s read-only unit: the member of the browser's console session while it is live, or None."""
        session = await self._sessions.get(org_id, session_id)
        if session is None or not session.live(await self._clock.now()):
            return None
        return session.member_id

    async def exchange(self, attempt: LoginAttempt, code: str) -> IdTokenClaims:
        """Outside any transaction: the code exchange is a network call. The claims are not trusted until
        ``verify`` accepts them."""
        return await self._provider.exchange(code, code_verifier=attempt.code_verifier, redirect_uri=self._redirect_uri)

    async def verify(self, attempt: LoginAttempt, claims: IdTokenClaims) -> IdTokenClaims:
        """Inside a unit: the ID token's issuer, audience, nonce and times against the database clock."""
        check_id_token(
            claims,
            issuer=self._provider.issuer,
            client_id=self._provider.client_id,
            nonce=attempt.nonce,
            now=await self._clock.now(),
            max_age_seconds=attempt.max_age_seconds,
        )
        return claims

    async def admits(self, org_id: uuid.UUID, claims: IdTokenClaims) -> bool:
        """Read only, in a unit bound to ``org_id``: whether the person may sign in there (D160): an active member, an
        open invitation or admin binding for them, or the organization's auto-join group."""
        existing, _ = await self._existing(org_id, claims)
        if existing is not None:
            return existing.active
        email = claims.email if claims.email_verified else None
        if await self._invitations.find_open_for(org_id, email=email, issuer=claims.issuer, subject=claims.subject):
            return True
        organization = await self._organizations.get(org_id)
        group = organization.member_auto_join_group if organization is not None else None
        return group is not None and claims.email_verified and group in claims.groups

    async def sign_in(
        self,
        org_id: uuid.UUID,
        attempt: LoginAttempt,
        claims: IdTokenClaims,
        *,
        replaces: uuid.UUID | None = None,
    ) -> SignedIn:
        """Find or join the member, then open a new console session (a fresh id after every login, C-BE-03). A
        step-up sign-in from a live session ends that session (``replaces``) so one browser keeps one session.

        While the organization requires its own provider (R61.8), the deployment provider signs in none of its
        members (``provider-required``) but its break-glass admins, and those only with a second factor in the ID
        token (``second-factor-required``): their console session lasts 1 hour and reaches only the sign-in
        settings, the members and the organization's reads, and every admin is told."""
        now = await self._clock.now()
        existing, linked = await self._existing(org_id, claims)
        purpose, factor = await self._deployment_gate(org_id, existing, claims, return_to=attempt.return_to)
        if existing is not None:
            member, joined_via, joined_team = existing, None, None
        else:
            member, joined_via, joined_team = await self._member_for(org_id, claims)
        if not member.active:
            raise SignInRefused(
                "The membership is not active.",
                slug=ProblemType.MEMBERSHIP_INACTIVE,
                reason=RefusalReason.MEMBER_INACTIVE,
                member_id=member.id,
            )
        identity_id = await self._deployment_identity(org_id, member, claims, linked, joined_via)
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
            auth_time=signed_in_at(claims, now),
            purpose=purpose,
            identity_id=identity_id,
        )
        await self._sessions.add(session)
        if factor is not None:
            await self._break_glass(org_id, member, session, factor)
        if joined_via is not None:
            attribution = Attribution(
                org_id=org_id, trust=TrustLevel.CONSOLE, member_id=member.id, device_label=DeviceLabel.WEB_CONSOLE
            )
            await self._journal.record(
                org_id,
                ChainRef.organization(org_id),
                [EntryDraft("member.joined", "member", member.id, {"via": joined_via})],
                attribution,
            )
        if joined_team is not None:
            projects = await self._projects.team_projects(org_id, joined_team)
            await team_roles_changed(self._facts, org_id, (project.id for project in projects))
        return SignedIn(session, cookie, csrf, attempt.return_to, joined_via is not None)

    async def _existing(self, org_id: uuid.UUID, claims: IdTokenClaims) -> tuple[Member | None, MemberIdentity | None]:
        """The member a deployment provider identity links to, with that link: a linked row of ``member_identities``
        (provider null) only, so an identity an admin unlinked links nobody (ADR 0049 decision 3)."""
        linked = await self._identities.find(org_id, None, claims.issuer, claims.subject)
        if linked is None:
            return None, None
        member = await self._members.get(org_id, linked.member_id)
        return (member, linked) if member is not None else (None, None)

    async def _deployment_gate(
        self, org_id: uuid.UUID, member: Member | None, claims: IdTokenClaims | None, *, return_to: str | None
    ) -> tuple[SessionPurpose, str | None]:
        """The session a deployment provider sign-in may open in the organization, and the second factor of a
        break-glass one; ``SignInRefused`` while the organization requires its provider and this is no break-glass
        admin with a second factor. A chooser's choice (``claims`` None) keeps no second factor, so it is refused
        ``provider-required`` before the break-glass check, a break-glass admin's too, who names the organization
        instead (ADR 0049 decision 4). A member who follows their own open identity link (``consoleLogin?link=``,
        which returns to ``/link/<id>``) gets a link-only session instead (ADR 0049 decision 3)."""
        policy = await self._requirement(org_id)
        if policy is None:
            return SessionPurpose.FULL, None
        member_id = member.id if member is not None else None
        if member is not None and await self._follows_link(org_id, member, return_to):
            return SessionPurpose.LINK_ONLY, None
        if claims is None or member is None or not member.active or member.id not in policy.break_glass_admins:
            raise SignInRefused(
                "This organization signs in through its own provider.",
                slug=ProblemType.PROVIDER_REQUIRED,
                reason=RefusalReason.PROVIDER_REQUIRED,
                member_id=member_id,
            )
        amr, acr = self._second_factor
        factor = second_factor_of(claims, amr_values=amr, acr_values=acr)
        if factor is None or member.org_role is not OrgRole.ADMIN:
            raise SignInRefused(
                "A break-glass sign-in needs a second factor; sign in again and finish its second step.",
                slug=ProblemType.SECOND_FACTOR_REQUIRED,
                reason=RefusalReason.SECOND_FACTOR_REQUIRED,
                member_id=member_id,
            )
        return SessionPurpose.BREAK_GLASS, factor

    async def requires_provider(self, org_id: uuid.UUID) -> bool:
        """In ``org_id``'s read-only unit: whether the organization requires its own provider, so the deployment
        provider signs in only its break-glass admins with a second factor (R61.8), and the chooser neither lists nor
        counts it (ADR 0049 decision 4)."""
        return await self._requirement(org_id) is not None

    async def _requirement(self, org_id: uuid.UUID) -> SignInPolicy | None:
        """The sign-in policy while it requires the organization's provider and that provider is on, else None; a
        slice without policies or providers requires nothing."""
        if self._policies is None or self._providers is None:
            return None
        policy = await self._policies.get(org_id)
        if policy is None or not policy.required:
            return None
        stored = await self._providers.current(org_id)
        return policy if stored is not None and stored.provider.status is ProviderStatus.ON else None

    async def _follows_link(self, org_id: uuid.UUID, member: Member, return_to: str | None) -> bool:
        """Whether ``return_to`` is the console page of this active person's own open identity link."""
        link_id = link_of(return_to)
        if link_id is None or self._links is None or not member.active or member.kind is not MemberKind.PERSON:
            return False
        link = await self._links.get(org_id, link_id)
        return (
            link is not None
            and link.member_id == member.id
            and link.state is LinkState.OPEN
            and link.expires_at > await self._clock.now()
        )

    async def _deployment_identity(
        self,
        org_id: uuid.UUID,
        member: Member,
        claims: IdTokenClaims,
        linked: MemberIdentity | None,
        joined_via: str | None,
    ) -> uuid.UUID | None:
        """The member's deployment provider identity, recorded as signed in now (D308): linked already, or linked now
        for a member who just joined (``member.identity_linked``)."""
        if linked is None:
            via = {"invitation": LinkedVia.INVITATION, "group": LinkedVia.GROUP, "bootstrap": LinkedVia.BOOTSTRAP}
            linked = MemberIdentity(
                org_id=org_id,
                id=uuid7(),
                member_id=member.id,
                provider_id=None,
                issuer=claims.issuer,
                subject=claims.subject,
                subject_hash=identity_key(claims.issuer, claims.subject),
                linked_via=via.get(joined_via or "", LinkedVia.SIGN_IN),
            )
            if not await self._identities.add(linked):
                raise Unauthorized(_GONE_ATTEMPT)
            attribution = Attribution(
                org_id=org_id, trust=TrustLevel.CONSOLE, member_id=member.id, device_label=DeviceLabel.WEB_CONSOLE
            )
            await self._journal.record(
                org_id,
                ChainRef.organization(org_id),
                [
                    EntryDraft(
                        "member.identity_linked",
                        "member",
                        member.id,
                        {"identity": str(linked.id), "provider": None, "via": linked.linked_via.value},
                    )
                ],
                attribution,
            )
        await self._identities.record_sign_in(org_id, linked.id)
        return linked.id

    async def _break_glass(self, org_id: uuid.UUID, member: Member, session: ConsoleSession, factor: str) -> None:
        """``member.break_glass_signed_in`` and a notice to every admin (R61.8)."""
        attribution = Attribution(
            org_id=org_id, trust=TrustLevel.CONSOLE, member_id=member.id, device_label=DeviceLabel.WEB_CONSOLE
        )
        await self._journal.record(
            org_id,
            ChainRef.organization(org_id),
            [
                EntryDraft(
                    "member.break_glass_signed_in",
                    "member",
                    member.id,
                    {"console_session": str(session.id), "second_factor": factor},
                )
            ],
            attribution,
        )
        if self._notices is not None:
            await self._notices.tell(
                org_id,
                await self._members.active_admin_ids(org_id),
                summary=(
                    f"{sanitize_inline(member.display_name)} signed in with break-glass, through the deployment's "
                    "provider, for up to 1 hour."
                ),
                ref_type="member",
                ref_id=encode("mbr", member.id),
            )

    async def _member_for(self, org_id: uuid.UUID, claims: IdTokenClaims) -> tuple[Member, str, uuid.UUID | None]:
        """The member a deployment provider identity no member holds joins as, how they joined, and the team they
        joined: an invitation's, the default team for the bootstrap admin or the provider's group; None when they
        joined none."""
        email = claims.email if claims.email_verified else None
        invitation = await self._invitations.find_open_for(
            org_id, email=email, issuer=claims.issuer, subject=claims.subject
        )
        organization = await self._organizations.get(org_id)
        if organization is None:
            raise Unauthorized("Unknown organization.")
        now = await self._clock.now()
        group = organization.member_auto_join_group
        would_join = invitation is not None or (group is not None and group in claims.groups and claims.email_verified)
        if would_join and email is not None and invitation_is_not_bootstrap(invitation):
            # D342, D353: a member's verified email never makes a second member, by any route but a link.
            holders = await self._members.holding_email(org_id, email)
            if holders:
                raise SignInRefused(
                    "Ask an admin of this organization for a link.",
                    slug=ProblemType.LINK_REQUIRED,
                    reason=RefusalReason.EMAIL_OF_MEMBER,
                    member_id=holders[0].id,
                )
        if invitation is not None:
            if invitation.email is not None and (not claims.email_verified or email is None):
                raise Forbidden("Verify your email address with the identity provider, then sign in again.")
            if invitation.oidc_issuer is not None and invitation.oidc_issuer != claims.issuer:
                raise Forbidden("This invitation is for another identity provider.")
            via = "bootstrap" if invitation.oidc_subject is not None else "invitation"
            member = self._new_member(org_id, claims, invitation.org_role, now)
            await self._members.add(member)
            if not await self._invitations.accept(org_id, invitation.id, member.id, now):
                raise Forbidden("This invitation was used already.")
            team_id = invitation.team_id or (organization.default_team_id if via == "bootstrap" else None)
            if team_id is not None:
                role = invitation.team_role or (TeamRole.LEAD if via == "bootstrap" else TeamRole.MEMBER)
                await self._teams.put_member(org_id, TeamMembership(team_id, member.id, role))
            return member, via, team_id
        if group is not None and group in claims.groups and claims.email_verified:
            member = self._new_member(org_id, claims, OrgRole.MEMBER, now)
            await self._members.add(member)
            await self._teams.put_member(
                org_id, TeamMembership(organization.default_team_id, member.id, TeamRole.MEMBER)
            )
            return member, "group", organization.default_team_id
        raise SignInRefused(
            "You have no invitation to this organization; ask an admin.",
            slug=ProblemType.INVITATION_REQUIRED,
            reason=RefusalReason.NOT_A_MEMBER,
        )

    @staticmethod
    def _new_member(org_id: uuid.UUID, claims: IdTokenClaims, role: OrgRole, now: dt.datetime) -> Member:
        """The person who joins; ``_deployment_identity`` links their identity in ``member_identities``."""
        name = " ".join((claims.name or (claims.email or "").split("@")[0] or "member").split())[:120] or "member"
        return Member(
            org_id=org_id,
            id=uuid7(),
            kind=MemberKind.PERSON,
            status=MemberStatus.ACTIVE,
            org_role=role,
            display_name=name,
            created_at=now,
            email=claims.email if claims.email_verified else None,
        )

    # -- choosing an organization (D160) ------------------------------------------------------------------------

    async def memberships(self, claims: IdTokenClaims) -> Sequence[IdentityMembership]:
        """In a resolver unit: the organizations where the verified identity is a linked deployment provider identity
        of an active person (ADR 0049 decision 3)."""
        return await self._memberships(claims.issuer, claims.subject)

    async def _memberships(self, issuer: str, subject: str) -> Sequence[IdentityMembership]:
        """``member_identities`` decides: an identity an admin unlinked reaches no organization."""
        return await self._identities.memberships_for_identity(issuer, subject)

    async def hold(self, attempt: LoginAttempt, claims: IdTokenClaims) -> PendingSignInView:
        """In a resolver unit: keep the verified identity for 5 minutes, without an organization, until the person
        chooses one; answers the cookie and CSRF secrets, shown once."""
        pending, cookie, csrf = PendingSignIn.open(claims, return_to=attempt.return_to, now=await self._clock.now())
        await self._pending.put(pending)
        return PendingSignInView(cookie, csrf, pending.return_to, pending.expires_at)

    async def pending_memberships(self, cookie: str | None) -> tuple[Sequence[IdentityMembership], str | None]:
        """In a read-only resolver unit: the pending sign-in's memberships and its verified email; 401 once it is
        gone. The chooser lists only the listable ones (``requires_provider``, read in each organization's unit)."""
        pending = (
            await self._pending.find(secret_hash(cookie)) if cookie is not None and secret_shaped(cookie) else None
        )
        if pending is None:
            raise Unauthorized(_PENDING_GONE)
        return await self._memberships(pending.issuer, pending.subject), pending.email

    async def choice(self, cookie: str, slug: str) -> Choice | None:
        """In a read-only resolver unit: the active membership ``slug`` names for the pending sign-in; None when the
        pending sign-in is gone (used or expired), else 403 ``membership-inactive`` alike for an unknown organization
        and one where the person is not an active member, so a slug cannot be probed (D235). A refusal leaves the
        pending sign-in for another choice."""
        pending = await self._pending.find(secret_hash(cookie))
        if pending is None:
            return None
        for membership in await self._memberships(pending.issuer, pending.subject):
            if membership.slug == slug:
                organization = SignInOrganization(membership.slug, membership.name)
                return Choice(membership.org_id, membership.member_id, organization, pending.issuer, pending.subject)
        raise Forbidden(_INACTIVE, slug=ProblemType.MEMBERSHIP_INACTIVE)

    async def open_chosen(self, cookie: str, choice: Choice) -> SignedIn | None:
        """In the chosen organization's unit: the deployment provider identity still links that active person, then
        the pending sign-in is taken (single use) and the console session opens with the secrets derived for this
        organization, naming that identity, on which the sign-in is recorded as the callback records one (D308), so
        the suspension window counts it; None when another choice took the pending sign-in first."""
        member = await self._members.get(choice.org_id, choice.member_id)
        linked = await self._identities.find(choice.org_id, None, choice.issuer, choice.subject)
        if (
            member is None
            or not member.active
            or member.kind is not MemberKind.PERSON
            or linked is None
            or linked.member_id != member.id
        ):
            raise Forbidden(_INACTIVE, slug=ProblemType.MEMBERSHIP_INACTIVE)
        # A choice keeps no second factor: an organization that requires its provider refuses it, break-glass
        # admins included, who sign in with the organization named instead.
        held = await self._pending.find(secret_hash(cookie))
        purpose, _ = await self._deployment_gate(
            choice.org_id, member, None, return_to=held.return_to if held is not None else None
        )
        taken = await self._pending.take(secret_hash(cookie))
        if taken is None:
            return None
        now = await self._clock.now()
        baton_session_id = await self._sessions_starter.start_console_session(choice.org_id, member.id)
        session, session_cookie, csrf = ConsoleSession.open(
            org_id=choice.org_id,
            session_id=uuid7(),
            member_id=member.id,
            baton_session_id=baton_session_id,
            now=now,
            auth_time=taken.auth_time,
            secrets_of=chosen_session_secrets(cookie, choice.org_id),
            purpose=purpose,
            identity_id=linked.id,
        )
        await self._sessions.add(session)
        await self._identities.record_sign_in(choice.org_id, linked.id)
        return SignedIn(session, session_cookie, csrf, taken.return_to, joined=False)

    async def retried_choice(self, cookie: str, slug: str) -> RetriedChoice | None:
        """In a read-only resolver unit: the console session an earlier choice of ``slug`` opened with this pending
        secret, found by the cookie hash derived for that organization; None when there is none."""
        organization = await self._organizations.get_by_slug(slug)
        if organization is None:
            return None
        session_cookie, _ = chosen_session_secrets(cookie, organization.id)
        found = await self._sessions.resolve(secret_hash(session_cookie))
        if found is None or found[0] != organization.id:
            return None
        return RetriedChoice(organization.id, found[1], SignInOrganization(organization.slug, organization.name))

    async def answer_retried(self, cookie: str, retried: RetriedChoice) -> SignedIn | None:
        """In the organization's read-only unit: the same session and secrets again while the session is live and
        no older than a pending sign-in lasts; the return path was the pending sign-in's, so the start page."""
        session = await self._sessions.get(retried.org_id, retried.session_id)
        if session is None or not session.answers_a_retried_choice(await self._clock.now()):
            return None
        session_cookie, csrf = chosen_session_secrets(cookie, retried.org_id)
        return SignedIn(session, session_cookie, csrf, DEFAULT_RETURN, joined=False)

    async def logout(self, session: ConsoleSession) -> None:
        """The console session ends, and with it the work session its sign-in opened (``console_logout``)."""
        session.end(await self._clock.now())
        await self._sessions.save(session)
        await self._sessions_starter.end_console_session(session.org_id, session.baton_session_id)


def sign_in_choices(memberships: Sequence[IdentityMembership], email: str | None) -> SignInChoicesView:
    """``listSignInOrganizations``: the organizations by name, then slug, and the email of who signed in."""
    named = sorted({(membership.name, membership.slug) for membership in memberships})
    return SignInChoicesView(tuple(SignInOrganization(slug, name) for name, slug in named), email)


_CHECK_REASONS = {
    "/iss": RefusalReason.ISSUER,
    "/aud": RefusalReason.AUDIENCE,
    "/azp": RefusalReason.AUDIENCE,
    "/exp": RefusalReason.EXPIRED,
    "/iat": RefusalReason.NOT_YET_VALID,
    "/nbf": RefusalReason.NOT_YET_VALID,
    "/nonce": RefusalReason.NONCE,
    "/auth_time": RefusalReason.AUTH_TIME,
}


_LINK_PAGE = re.compile(r"^/link/(lnk_[0-7][0-9a-hjkmnp-tv-z]{25})$")


def link_page(link: str) -> str:
    """The console page ``consoleLogin?link=`` returns to; 422 for anything but a link id (``lnk_…``)."""
    page = f"/link/{link}"
    if _LINK_PAGE.fullmatch(page) is None:
        raise ValidationFailed("link is an identity link's id.", errors=[("/link", "not a link id")])
    return page


def link_of(return_to: str | None) -> uuid.UUID | None:
    """The identity link a return path names, or None."""
    found = _LINK_PAGE.fullmatch(return_to or "")
    if found is None:
        return None
    try:
        return decode(found.group(1), "lnk")
    except InvalidTypeIdError:
        return None


def deployment_refusal(failed: Unauthorized | ValidationFailed) -> SignInRefused:
    """``sign_in.refused`` for the deployment provider's exchange or ID token check: the first check that failed
    (``check_id_token`` names it by pointer), a token without a subject as ``subject`` (D376), anything else of the
    exchange as ``token_request``. Only the pointer is read, never a value."""
    reason = RefusalReason.TOKEN_REQUEST
    if isinstance(failed, ValidationFailed):
        errors = (failed.extensions or {}).get("errors") or []
        pointer = errors[0].get("pointer") if errors and isinstance(errors[0], dict) else None
        reason = _CHECK_REASONS.get(str(pointer), RefusalReason.SIGNATURE)
    elif failed.detail == NO_SUBJECT:
        reason = RefusalReason.SUBJECT
    return SignInRefused("The sign-in could not be verified.", slug=ProblemType.ACCESS_DENIED, reason=reason)


def validate_callback(code: str | None, state: str | None, error: str | None) -> tuple[str, str]:
    if error:
        raise Unauthorized("The identity provider refused the sign-in.")
    if not code or not state or len(code) > 2048 or len(state) > 200:
        raise ValidationFailed("The callback needs code and state.", errors=[("/code", "missing")])
    return code, state
