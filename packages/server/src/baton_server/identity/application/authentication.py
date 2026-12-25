"""Authentication: a presented baton token or console cookie becomes a ``Principal`` (C-BE-01, C-BE-02, C-BE-11).

The token format and its check are verified before any database call. A cache miss costs two short transactions:
a resolver transaction (``baton_resolve_token``, no organization set) and one in the token's organization that
reads the token, member, device and organization. The resolved principal is cached for 2 seconds per replica, keyed
by the token hash; ``NOTIFY baton_token_revoked`` and member deactivation evict it, so a revocation or a role change
holds on every replica within 5 seconds. Effective rights come from the member's current role, never the token.
"""

from __future__ import annotations

import datetime as dt
import time
import uuid
from collections.abc import Callable, Coroutine, Hashable, Sequence
from dataclasses import dataclass
from typing import Any

from pyfly.container import component, service
from pyfly.data.exception_translation import translate_exception
from pyfly.data.transaction import Isolation, TransactionTemplate

from baton_protocol.problems import ProblemType
from baton_server.identity.application.ports import (
    ConsoleSessionStore,
    DelegationRepository,
    DeviceRepository,
    MemberRepository,
    OrganizationRepository,
    ServiceAccountRepository,
    TokenRevocationNotifier,
    TokenStore,
)
from baton_server.identity.application.sign_in_window import SignInWindow
from baton_server.identity.domain.console import ConsoleSession, SessionPurpose, secret_hash
from baton_server.identity.domain.devices import DeviceKind
from baton_server.identity.domain.events import DeviceCompromised
from baton_server.identity.domain.tokens import RevocationReason, Token, TokenKind, TokenState, hash_token, parse_token
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, Unauthorized
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.facts import FactPublisher
from baton_server.shared.kernel.principal import (
    CONSOLE_SCOPES,
    CallerAuthenticator,
    ConsoleReach,
    OrgRole,
    Principal,
    PrincipalKind,
    RefusedCaller,
    Scope,
    Surface,
    with_refused_caller,
)
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.retryable import retry_transient

CACHE_SECONDS = 2.0
# Connector principals kept per replica at most; the oldest go first (each lives two seconds anyway).
MAX_CONNECTOR_ENTRIES = 10_000
USE_RECORD_INTERVAL = dt.timedelta(minutes=1)

TRUST_OF_KIND = {
    TokenKind.DEVICE: TrustLevel.DEVICE_CLI,
    TokenKind.SESSION: TrustLevel.DEVICE_HOOK,
    TokenKind.DELEGATED: TrustLevel.SERVICE,
    TokenKind.SERVICE: TrustLevel.SERVICE,
    TokenKind.CONNECTOR: TrustLevel.MCP_CONNECTOR,
    TokenKind.ADMIN: TrustLevel.DEVICE_CLI,
}
SURFACE_OF_KIND = {
    TokenKind.DEVICE: Surface.LOCAL,
    TokenKind.SESSION: Surface.LOCAL,
    TokenKind.ADMIN: Surface.LOCAL,
    TokenKind.DELEGATED: Surface.API_TOKENS,
    TokenKind.SERVICE: Surface.API_TOKENS,
    TokenKind.CONNECTOR: Surface.CLAUDE_CONNECTORS,
}


@dataclass(frozen=True, slots=True)
class _Cached:
    principal: Principal
    token_id: uuid.UUID
    expires_at: dt.datetime
    database_time: dt.datetime
    monotonic: float


@component
class PrincipalCache:
    """Per-replica cache of resolved principals; every key is a token hash, every value names its organization.

    Expiry inside the cache is judged against the database time read when the entry was made plus the monotonic
    time since, so no decision reads the process's wall clock.
    """

    def __init__(self, seconds: float = CACHE_SECONDS, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._seconds = seconds
        self._monotonic = monotonic
        self._by_hash: dict[bytes, _Cached] = {}
        self._hash_by_token: dict[uuid.UUID, bytes] = {}
        self._hashes_by_member: dict[tuple[uuid.UUID, uuid.UUID], set[bytes]] = {}
        self._connectors: dict[Hashable, tuple[Principal, float]] = {}
        self._connectors_by_member: dict[tuple[uuid.UUID, uuid.UUID], set[Hashable]] = {}

    def get(self, token_hash: bytes) -> Principal | None:
        cached = self._by_hash.get(token_hash)
        if cached is None:
            return None
        elapsed = self._monotonic() - cached.monotonic
        if elapsed >= self._seconds:
            self._drop(token_hash)
            return None
        if cached.database_time + dt.timedelta(seconds=elapsed) >= cached.expires_at:
            self._drop(token_hash)
            return None
        return cached.principal

    def put(self, token_hash: bytes, token: Token, principal: Principal, database_time: dt.datetime) -> None:
        self._by_hash[token_hash] = _Cached(principal, token.id, token.expires_at, database_time, self._monotonic())
        self._hash_by_token[token.id] = token_hash
        if principal.member_id is not None:
            self._hashes_by_member.setdefault((principal.org_id, principal.member_id), set()).add(token_hash)

    def _drop(self, token_hash: bytes) -> None:
        cached = self._by_hash.pop(token_hash, None)
        if cached is not None:
            self._hash_by_token.pop(cached.token_id, None)

    def evict_tokens(self, token_ids: Sequence[uuid.UUID]) -> None:
        for token_id in token_ids:
            token_hash = self._hash_by_token.pop(token_id, None)
            if token_hash is not None:
                self._by_hash.pop(token_hash, None)

    def evict_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> None:
        for token_hash in self._hashes_by_member.pop((org_id, member_id), set()):
            self._drop(token_hash)
        for key in self._connectors_by_member.pop((org_id, member_id), set()):
            self._connectors.pop(key, None)

    def get_connector(self, key: Hashable) -> Principal | None:
        """A connector sign-in's principal (``ConnectorTokenAuthenticator``), for two seconds after it was resolved."""
        cached = self._connectors.get(key)
        if cached is None:
            return None
        principal, at = cached
        if self._monotonic() - at >= self._seconds:
            self._connectors.pop(key, None)
            return None
        return principal

    def put_connector(self, key: Hashable, principal: Principal) -> None:
        if len(self._connectors) >= MAX_CONNECTOR_ENTRIES:
            now = self._monotonic()
            for stale in [k for k, (_, at) in self._connectors.items() if now - at >= self._seconds]:
                self._connectors.pop(stale, None)
            if len(self._connectors) >= MAX_CONNECTOR_ENTRIES:
                self._connectors.pop(next(iter(self._connectors)))
        self._connectors[key] = (principal, self._monotonic())
        if principal.member_id is not None:
            self._connectors_by_member.setdefault((principal.org_id, principal.member_id), set()).add(key)


async def _in_unit[T](
    settings: TransactionSettings, work: Callable[[], Coroutine[Any, Any, T]], *, read_only: bool = False
) -> T:
    """One pyfly unit for ``settings``: a resolver unit (no organization yet) or the caller's organization. A driver
    error is translated, so a transient one is the retryable failure ``retry_transient`` starts the unit again for."""
    with bind_transaction_settings(settings):
        try:
            return await TransactionTemplate(isolation=Isolation.READ_COMMITTED, read_only=read_only).execute(work)
        except Exception as error:
            translated = translate_exception(error)
            if translated is error:
                raise
            raise translated from error


@service
class Authenticator(CallerAuthenticator):
    """Resolves a baton token or a console cookie into the caller (C-BE-01): format and check digits first, then
    ``baton_resolve_token`` in a resolver unit, then the token, member, device and organization in the caller's
    organization; the result is cached for two seconds and evicted by ``NOTIFY baton_token_revoked``."""

    def __init__(
        self,
        tokens: TokenStore,
        members: MemberRepository,
        organizations: OrganizationRepository,
        devices: DeviceRepository,
        service_accounts: ServiceAccountRepository,
        delegations: DelegationRepository,
        console_sessions: ConsoleSessionStore,
        notifier: TokenRevocationNotifier,
        journal: Journal,
        facts: FactPublisher,
        clock: DatabaseClock,
        cache: PrincipalCache,
        window: SignInWindow | None = None,
    ) -> None:
        """``window`` is the application's (always registered); a slice without it applies no suspension window."""
        self._window = window
        self._tokens = tokens
        self._members = members
        self._organizations = organizations
        self._devices = devices
        self._service_accounts = service_accounts
        self._delegations = delegations
        self._console_sessions = console_sessions
        self._notifier = notifier
        self._journal = journal
        self._facts = facts
        self._clock = clock
        self.cache = cache

    async def authenticate_bearer(self, presented: str, request_id: str) -> Principal:
        """A ``btn_…`` token from ``Authorization: Bearer``. Malformed tokens are refused with no lookup."""
        kind = parse_token(presented)
        if kind is None:
            raise Unauthorized("The bearer token is not a baton token.")
        token_hash = hash_token(presented)
        cached = self.cache.get(token_hash)
        if cached is not None:
            return cached
        resolved = await _in_unit(
            TransactionSettings.resolver(request_id), lambda: self._tokens.resolve(token_hash), read_only=True
        )
        if resolved is None or resolved.kind is not kind:
            raise Unauthorized("Unknown token.")
        settings = TransactionSettings(resolved.org_id, None, request_id)
        reused: list[Token] = []

        async def finish() -> Principal:
            reused.clear()  # a retried attempt decides again
            token = await self._tokens.get(resolved.org_id, resolved.token_id)
            if token is None or token.token_hash != token_hash:
                raise Unauthorized("Unknown token.")
            now = await self._clock.now()
            if token.usable_at(now) is TokenState.REUSED_AFTER_ROTATION:
                await self._revoke_compromised_family(token, now)
                reused.append(token)
                return _refused_principal(token)
            try:
                token.refuse_unless_usable(now)
                principal = await self._principal_for(token)
            except (Unauthorized, Forbidden) as refused:
                raise with_refused_caller(refused, refused_caller(token)) from None
            if token.last_used_at is None or now - token.last_used_at >= USE_RECORD_INTERVAL:
                token.touch(now)
                await self._tokens.record_use(token.org_id, token.id, now, token.expires_at)
            self.cache.put(token_hash, token, principal, now)
            return principal

        # This unit is the request's first and runs outside every handler's: a copied token's family revocation
        # writes in it, so a transient failure there starts the unit again instead of answering 503.
        @retry_transient
        async def attempt() -> Principal:
            return await _in_unit(settings, finish)

        principal = await attempt()
        if reused:
            refused = Unauthorized("The token was revoked.", slug=ProblemType.TOKEN_REVOKED)
            raise with_refused_caller(refused, refused_caller(reused[0]))
        return principal

    async def _principal_for(self, token: Token) -> Principal:
        organization = await self._organizations.get(token.org_id)
        if organization is None:
            raise Unauthorized("Unknown token.")
        surface = SURFACE_OF_KIND[token.kind]
        org_role: OrgRole | None = None
        if token.subject_member_id is not None:
            member = await self._members.get(token.org_id, token.subject_member_id)
            if member is None or not member.active:
                raise Unauthorized("The membership is not active.", slug=ProblemType.MEMBERSHIP_INACTIVE)
            org_role = member.org_role
            if self._window is not None:
                # Every token a member's work runs on, delegated ones included, follows the member's window
                # (ADR 0049 decision 10); a service account's own token has no member and is outside it.
                await self._window.refuse_if_suspended(token.org_id, member.id)
        account_id = token.actor_service_account_id or token.subject_service_account_id
        if account_id is not None:
            account = await self._service_accounts.get(token.org_id, account_id)
            if account is None or not account.active:
                raise Unauthorized("The service account is disabled.")
        trust = TRUST_OF_KIND[token.kind]
        if token.device_id is not None:
            device = await self._devices.get(token.org_id, token.device_id)
            if device is None or not device.active:
                raise Unauthorized("The device was revoked.", slug=ProblemType.DEVICE_REVOKED)
            if device.kind is DeviceKind.CLOUD:
                # A cloud session's token (R38.8, D30): what it does is reported, never observed.
                trust = TrustLevel.CLOUD_REPORTED
        if token.delegation_id is not None:
            # A second line behind the revocation of its tokens: a delegated token never outlives its delegation.
            delegation = await self._delegations.get(token.org_id, token.delegation_id)
            if (
                delegation is None
                or delegation.revoked_at is not None
                or delegation.expires_at <= await self._clock.now()
            ):
                raise Unauthorized("The delegation ended.", slug=ProblemType.TOKEN_REVOKED)
        # After every 401 (D545): a token that is ended, of a former member or of a suspended one learns no more
        # than that, and only a usable credential hears that its surface is off and whom to ask.
        organization.require_surface(surface)
        delegated = token.kind is TokenKind.DELEGATED
        return Principal(
            org_id=token.org_id,
            kind=PrincipalKind.SERVICE_ACCOUNT if token.subject_member_id is None else PrincipalKind.MEMBER,
            scopes=token.scopes,
            trust=trust,
            surface=surface,
            member_id=token.subject_member_id,
            service_account_id=account_id,
            agent_id=token.actor_agent_id,
            device_id=token.device_id,
            device_label=DeviceLabel.CONNECTOR if token.kind is TokenKind.CONNECTOR else None,
            session_id=token.session_id,
            token_id=token.id,
            token_kind=token.kind.value,
            org_role=org_role,
            project_ids=token.project_ids,
            step_up_until=token.expires_at if token.kind is TokenKind.ADMIN else None,
            on_behalf_of=token.subject_member_id if delegated else None,
        )

    async def _revoke_compromised_family(self, token: Token, now: dt.datetime) -> None:
        """A rotated token used after its grace: revoke the family, end the device's sessions (C-BE-11, AB-13)."""
        await revoke_family(
            token, now, tokens=self._tokens, notifier=self._notifier, journal=self._journal, facts=self._facts
        )
        self.cache.evict_tokens([token.id])

    async def authenticate_console(
        self, cookie: str, *, csrf: str | None, mutating: bool, request_id: str
    ) -> tuple[Principal, ConsoleSession]:
        """The console cookie session; mutating calls must echo the CSRF value in ``X-Baton-CSRF``."""
        if not cookie.isascii() or not 20 <= len(cookie) <= 200:
            raise Unauthorized("No console session.")
        cookie_hash = secret_hash(cookie)
        resolved = await _in_unit(
            TransactionSettings.resolver(request_id),
            lambda: self._console_sessions.resolve(cookie_hash),
            read_only=True,
        )
        if resolved is None:
            raise Unauthorized("The console session ended; sign in again.")
        org_id, session_id = resolved

        async def finish() -> tuple[Principal, ConsoleSession]:
            session = await self._console_sessions.get(org_id, session_id)
            now = await self._clock.now()
            if session is None or session.session_hash != cookie_hash or not session.live(now):
                raise Unauthorized("The console session ended; sign in again.")
            if mutating and not session.csrf_matches(csrf):
                raise Forbidden("The X-Baton-CSRF header is missing or wrong.")
            member = await self._members.get(org_id, session.member_id)
            if member is None or not member.active:
                raise Unauthorized("The membership is not active.", slug=ProblemType.MEMBERSHIP_INACTIVE)
            session.touch(now)
            await self._console_sessions.save(session)
            return console_principal(session, member.org_role), session

        return await _in_unit(TransactionSettings(org_id, None, request_id), finish)

    async def authenticate_console_cookie(
        self, cookie: str, *, csrf: str | None, mutating: bool, request_id: str
    ) -> Principal:
        principal, _ = await self.authenticate_console(cookie, csrf=csrf, mutating=mutating, request_id=request_id)
        return principal

    def evict_tokens(self, token_ids: Sequence[uuid.UUID]) -> None:
        """Called by the live listener for each ``baton_token_revoked`` notice."""
        self.cache.evict_tokens(token_ids)

    def evict_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> None:
        self.cache.evict_member(org_id, member_id)


def console_principal(session: ConsoleSession, org_role: OrgRole) -> Principal:
    return Principal(
        org_id=session.org_id,
        kind=PrincipalKind.MEMBER,
        scopes=CONSOLE_SCOPES if org_role is OrgRole.ADMIN else CONSOLE_SCOPES - {Scope.ADMIN},
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=session.member_id,
        device_label=DeviceLabel.WEB_CONSOLE,
        session_id=session.baton_session_id,
        console_session_id=session.id,
        org_role=org_role,
        step_up_until=session.step_up_until(),
        console_reach=_REACH[session.purpose],
    )


_REACH = {
    SessionPurpose.FULL: ConsoleReach.FULL,
    SessionPurpose.BREAK_GLASS: ConsoleReach.BREAK_GLASS,
    SessionPurpose.LINK_ONLY: ConsoleReach.LINK_ONLY,
}


def _refused_principal(token: Token) -> Principal:
    return Principal(
        org_id=token.org_id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset(),
        trust=TrustLevel.SYSTEM,
        surface=Surface.LOCAL,
    )


def refused_caller(token: Token) -> RefusedCaller:
    """Whom a resolved but refused token names, for a refusal the journal must show (EC-15)."""
    return RefusedCaller(token.org_id, token.subject_member_id, token.device_id)


async def revoke_family(
    token: Token,
    now: dt.datetime,
    *,
    tokens: TokenStore,
    notifier: TokenRevocationNotifier,
    journal: Journal,
    facts: FactPublisher,
) -> int:
    """Revoke every live token of the family as compromised, journal each, end the device's sessions. Only a
    revocation that revoked something tells the device's member and ends its sessions: the copied token, presented
    again, revokes nothing more, so a thief replaying it cannot fill the member's inbox (it is refused before any
    rate limit)."""
    revoked = await tokens.revoke_family(token.org_id, token.family, now, RevocationReason.COMPROMISED)
    ids = [item.id for item in revoked]
    if not ids:
        return 0
    await notifier.token_revoked(token.org_id, ids)
    attribution = Attribution(
        org_id=token.org_id, trust=TrustLevel.SYSTEM, member_id=token.subject_member_id, device_id=token.device_id
    )
    events = [EntryDraft("token.revoked", "token", token_id, {"reason": "compromised"}) for token_id in ids]
    await journal.record(token.org_id, ChainRef.organization(token.org_id), events, attribution)
    if token.device_id is not None:
        await facts.publish(
            DeviceCompromised(org_id=token.org_id, device_id=token.device_id, member_id=token.subject_member_id)
        )
    return len(ids)


def require_recent_sign_in(principal: Principal, now: dt.datetime) -> None:
    """Writes that need a fresh sign-in but not the admin role (a maintainer's project policy or project playbook,
    D119, D128): the console session signed in under 15 minutes ago, or the one-hour admin token; never a token an
    agent holds."""
    if not principal.stepped_up(now):
        raise Forbidden(
            "Sign in again in the console to do this.",
            slug=ProblemType.RECENT_SIGN_IN_REQUIRED,
        )


def require_step_up(principal: Principal, now: dt.datetime) -> None:
    """Privileged operations need a console sign-in under 15 minutes old or the one-hour admin token (C-BE-08)."""
    if principal.org_role is not OrgRole.ADMIN:
        raise Forbidden("This operation needs an organization admin.")
    if not principal.stepped_up(now):
        raise Forbidden(
            "Sign in again in the console, or use an admin token from baton login --admin.",
            slug=ProblemType.RECENT_SIGN_IN_REQUIRED,
        )
