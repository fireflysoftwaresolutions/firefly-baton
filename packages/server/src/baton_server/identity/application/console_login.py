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
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from pyfly.container import service

from baton_protocol.problems import ProblemType
from baton_server.configuration import BatonProperties
from baton_server.identity.application.outbound import ConsoleSessionStarter, OidcProvider
from baton_server.identity.application.ports import (
    ConsoleSessionStore,
    InvitationRepository,
    LoginAttemptStore,
    MemberRepository,
    OrganizationRepository,
    PendingSignInStore,
    SignInMembership,
    TeamRepository,
)
from baton_server.identity.application.views import PendingSignInView, SignInChoicesView, SignInOrganization
from baton_server.identity.domain.console import (
    DEFAULT_RETURN,
    ConsoleSession,
    IdTokenClaims,
    LoginAttempt,
    PendingSignIn,
    check_id_token,
    chosen_session_secrets,
    secret_hash,
    secret_shaped,
    signed_in_at,
)
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus
from baton_server.identity.domain.teams import TeamMembership, TeamRole
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, NotFound, Unauthorized, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import OrgRole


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
    ) -> None:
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

    async def start(self, return_to: str | None, *, step_up: bool = False, organization: str | None = None) -> str:
        """Keep ``state``, ``nonce``, the PKCE verifier and the organization named server side; answer the provider
        URL to redirect to."""
        attempt = LoginAttempt.start(
            return_to=return_to,
            now=await self._clock.now(),
            max_age_seconds=0 if step_up else None,
            organization=organization,
        )
        await self._attempts.put(attempt)
        return await self._provider.authorization_url(attempt, redirect_uri=self._redirect_uri)

    async def take_attempt(self, state: str) -> LoginAttempt:
        """Single use: a replayed callback or a foreign ``state`` finds nothing (C-BE-03)."""
        attempt = await self._attempts.take(state) if state else None
        if attempt is None or attempt.expired(await self._clock.now()):
            raise Unauthorized("The sign-in expired or was used already; start again.")
        return attempt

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
        existing = await self._members.find_by_oidc(org_id, claims.issuer, claims.subject)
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
        step-up sign-in from a live session ends that session (``replaces``) so one browser keeps one session."""
        now = await self._clock.now()
        member, joined_via = await self._member_for(org_id, claims)
        if not member.active:
            raise Forbidden("The membership is not active.", slug=ProblemType.MEMBERSHIP_INACTIVE)
        if replaces is not None:
            previous = await self._sessions.get(org_id, replaces)
            if previous is not None and previous.member_id == member.id and previous.ended_at is None:
                previous.end(now)
                await self._sessions.save(previous)
        baton_session_id = await self._sessions_starter.start_console_session(org_id, member.id)
        session, cookie, csrf = ConsoleSession.open(
            org_id=org_id,
            session_id=uuid7(),
            member_id=member.id,
            baton_session_id=baton_session_id,
            now=now,
            auth_time=signed_in_at(claims, now),
        )
        await self._sessions.add(session)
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
        return SignedIn(session, cookie, csrf, attempt.return_to, joined_via is not None)

    async def _member_for(self, org_id: uuid.UUID, claims: IdTokenClaims) -> tuple[Member, str | None]:
        existing = await self._members.find_by_oidc(org_id, claims.issuer, claims.subject)
        if existing is not None:
            return existing, None
        email = claims.email if claims.email_verified else None
        invitation = await self._invitations.find_open_for(
            org_id, email=email, issuer=claims.issuer, subject=claims.subject
        )
        organization = await self._organizations.get(org_id)
        if organization is None:
            raise Unauthorized("Unknown organization.")
        now = await self._clock.now()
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
            return member, via
        group = organization.member_auto_join_group
        if group is not None and group in claims.groups and claims.email_verified:
            member = self._new_member(org_id, claims, OrgRole.MEMBER, now)
            await self._members.add(member)
            await self._teams.put_member(
                org_id, TeamMembership(organization.default_team_id, member.id, TeamRole.MEMBER)
            )
            return member, "group"
        raise Forbidden("You have no invitation to this organization; ask an admin.")

    @staticmethod
    def _new_member(org_id: uuid.UUID, claims: IdTokenClaims, role: OrgRole, now: dt.datetime) -> Member:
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
            oidc_issuer=claims.issuer,
            oidc_subject=claims.subject,
        )

    # -- choosing an organization (D160) ------------------------------------------------------------------------

    async def memberships(self, claims: IdTokenClaims) -> Sequence[SignInMembership]:
        """In a resolver unit: the organizations where the verified identity is an active person."""
        return await self._pending.memberships(claims.issuer, claims.subject)

    async def hold(self, attempt: LoginAttempt, claims: IdTokenClaims) -> PendingSignInView:
        """In a resolver unit: keep the verified identity for 5 minutes, without an organization, until the person
        chooses one; answers the cookie and CSRF secrets, shown once."""
        pending, cookie, csrf = PendingSignIn.open(claims, return_to=attempt.return_to, now=await self._clock.now())
        await self._pending.put(pending)
        return PendingSignInView(cookie, csrf, pending.return_to, pending.expires_at)

    async def choices(self, cookie: str | None) -> SignInChoicesView:
        """In a read-only resolver unit: the pending sign-in's organizations by name, then slug, and its email."""
        pending = (
            await self._pending.find(secret_hash(cookie)) if cookie is not None and secret_shaped(cookie) else None
        )
        if pending is None:
            raise Unauthorized(_PENDING_GONE)
        found = await self._pending.memberships(pending.issuer, pending.subject)
        named = sorted({(membership.name, membership.slug) for membership in found})
        return SignInChoicesView(tuple(SignInOrganization(slug, name) for name, slug in named), pending.email)

    async def choice(self, cookie: str, slug: str) -> Choice | None:
        """In a read-only resolver unit: the active membership ``slug`` names for the pending sign-in; None when the
        pending sign-in is gone (used or expired), 404 for an unknown organization, 403 ``membership-inactive`` for
        one where the person is not an active member. A refusal leaves the pending sign-in for another choice."""
        pending = await self._pending.find(secret_hash(cookie))
        if pending is None:
            return None
        for membership in await self._pending.memberships(pending.issuer, pending.subject):
            if membership.slug == slug:
                organization = SignInOrganization(membership.slug, membership.name)
                return Choice(membership.org_id, membership.member_id, organization, pending.issuer, pending.subject)
        if await self._organizations.get_by_slug(slug) is None:
            raise NotFound("organization")
        raise Forbidden(_INACTIVE, slug=ProblemType.MEMBERSHIP_INACTIVE)

    async def open_chosen(self, cookie: str, choice: Choice) -> SignedIn | None:
        """In the chosen organization's unit: the member is still that active person, then the pending sign-in is
        taken (single use) and the console session opens with the secrets derived for this organization; None when
        another choice took the pending sign-in first."""
        member = await self._members.get(choice.org_id, choice.member_id)
        if (
            member is None
            or not member.active
            or member.kind is not MemberKind.PERSON
            or (member.oidc_issuer, member.oidc_subject) != (choice.issuer, choice.subject)
        ):
            raise Forbidden(_INACTIVE, slug=ProblemType.MEMBERSHIP_INACTIVE)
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
        )
        await self._sessions.add(session)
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
        session.end(await self._clock.now())
        await self._sessions.save(session)


def validate_callback(code: str | None, state: str | None, error: str | None) -> tuple[str, str]:
    if error:
        raise Unauthorized("The identity provider refused the sign-in.")
    if not code or not state or len(code) > 2048 or len(state) > 200:
        raise ValidationFailed("The callback needs code and state.", errors=[("/code", "missing")])
    return code, state
