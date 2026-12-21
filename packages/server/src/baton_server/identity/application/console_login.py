"""Console sign-in through the backend for frontend: ``/auth/login``, ``/auth/callback``, ``/auth/logout``
(ADR 0009, C-BE-03, C-BE-04, AB-19)."""

from __future__ import annotations

import datetime as dt
import uuid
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
    TeamRepository,
)
from baton_server.identity.domain.console import (
    ConsoleSession,
    IdTokenClaims,
    LoginAttempt,
    check_id_token,
    signed_in_at,
)
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus
from baton_server.identity.domain.teams import TeamMembership, TeamRole
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, Unauthorized, ValidationFailed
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


@service
class ConsoleLoginService:
    def __init__(
        self,
        provider: OidcProvider,
        attempts: LoginAttemptStore,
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
        self._organizations = organizations
        self._members = members
        self._invitations = invitations
        self._teams = teams
        self._sessions = sessions
        self._journal = journal
        self._clock = clock
        self._sessions_starter = sessions_starter
        self._redirect_uri = properties.callback_uri

    async def start(self, return_to: str | None, *, step_up: bool = False) -> str:
        """Keep ``state``, ``nonce`` and the PKCE verifier server side; answer the provider URL to redirect to."""
        attempt = LoginAttempt.start(
            return_to=return_to, now=await self._clock.now(), max_age_seconds=0 if step_up else None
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

    async def logout(self, session: ConsoleSession) -> None:
        session.end(await self._clock.now())
        await self._sessions.save(session)


def validate_callback(code: str | None, state: str | None, error: str | None) -> tuple[str, str]:
    if error:
        raise Unauthorized("The identity provider refused the sign-in.")
    if not code or not state or len(code) > 2048 or len(state) > 200:
        raise ValidationFailed("The callback needs code and state.", errors=[("/code", "missing")])
    return code, state
