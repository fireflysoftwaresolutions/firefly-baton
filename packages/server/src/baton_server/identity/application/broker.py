"""baton's broker for the MCP authorization server: ``authorizeBroker``, its resume after a console sign-in, and
``brokerToken`` (ADR 0049 decision 13, D289, D308, R61.11; the rules are ``identity.domain.broker``).

**Authorization.** The request is checked first, the client and its one redirect exactly; a refusal is a page of its
own, never a redirect. A browser with a live console session of full reach, whose member is an active person and not
stopped by the suspension window, gets a code at once, without a second sign-in. What confirms that sign-in is the
connector's client at Keycloak, not the broker: a client with consent required (the chat vendors' registrations,
``baton-claude`` and ``baton-vscode``, whose redirect may be VS Code's ``https://vscode.dev/redirect`` page, D486)
shows Keycloak's consent screen; only the loopback-only clients ``baton-claude-code`` and ``baton-codex`` have consent
off, so the person sees nothing, and what keeps the code from anyone else is their redirect (a loopback address on the
person's own computer) and the PKCE verifier the local tool holds. Any other browser signs in as at the
console: the request is kept in a login attempt of purpose ``broker`` (10 minutes, single use, its ``state`` only in
an ``HttpOnly`` cookie of this browser, never sent to any provider), and the person goes through ``/auth/login`` with
the typed email as ``login_hint``, so the routing, the provider sign-in, the chooser, break-glass and identity links
are the console's own. The browser comes back with the
console session that sign-in opened to ``authorizeBroker`` without any authorization parameter, which takes the
attempt and answers with a code, or, when that session still cannot be used, with ``error=access_denied`` to the
registered redirect.

**Codes and tokens.** A code lives 60 seconds and is redeemed once (``DELETE … RETURNING``), by ``baton-broker``
with its secret (``client_secret_basic``), the code's redirect and its PKCE verifier; the member must still be an
active person. ``auth_time`` is baton's record of the accepted sign-in the code rests on: when the console session
opened, in database time, never a provider's claim (D308). The token answer's ``access_token`` is random, stored
nowhere and accepted by no operation.
"""

from __future__ import annotations

import base64
import binascii
import secrets
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import unquote_plus, urlencode

from pyfly.container import service
from pyfly.cqrs import Command, CommandHandler, command_handler

from baton_server.configuration import BatonProperties
from baton_server.identity.application.authentication import _in_unit
from baton_server.identity.application.ports import (
    BrokerCode,
    BrokerCodeStore,
    ConsoleSessionStore,
    LoginAttemptStore,
    MemberRepository,
)
from baton_server.identity.application.sign_in_window import SignInWindow
from baton_server.identity.domain.broker import (
    ACCESS_TOKEN_SECONDS,
    BROKER_CLIENT,
    BrokerGrantRefused,
    BrokerRequest,
    BrokerRequestRefusedError,
    broker_request,
    code_hash,
    code_shaped,
    id_token_claims,
    issue_code,
    pkce_matches,
)
from baton_server.identity.domain.console import (
    ConsoleSession,
    LoginAttempt,
    LoginPurpose,
    SessionPurpose,
    secret_hash,
    secret_shaped,
)
from baton_server.identity.domain.organization import MemberKind
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import BadRequest
from baton_server.shared.kernel.transactions import TransactionSettings

RESUME_PATH = "/auth/broker/authorize"
"""Where the console sign-in of a broker attempt returns: ``authorizeBroker`` without any authorization parameter,
with the broker cookie, resumes the attempt that cookie names."""
CLIENT_AUTHENTICATION = "client_secret_basic"


class BrokerSigner(Protocol):
    """The broker's key ring (``baton.broker.signing-keys``): signs with the active key, publishes every key."""

    @property
    def configured(self) -> bool: ...

    def sign(self, claims: Mapping[str, Any]) -> str: ...

    def jwks(self) -> dict[str, Any]: ...


class BrokerResumeGoneError(BadRequest):
    """A resumed ``authorizeBroker`` without a live broker attempt of this browser: a page of its own (400), never a
    redirect."""

    def __init__(self) -> None:
        super().__init__("The connector sign-in expired or was used already; start again from your chat app.")


@dataclass(frozen=True, slots=True)
class BrokerRedirect:
    """Where the browser goes next, and for a sign-in the broker attempt's handle its cookie keeps."""

    location: str
    handle: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class BrokerTokens:
    id_token: str = field(repr=False)
    access_token: str = field(repr=False)
    expires_in: int = ACCESS_TOKEN_SECONDS


@dataclass(frozen=True)
class AuthorizeBroker(Command[BrokerRedirect]):
    """``authorizeBroker``: the query's parameters, each given once, and the browser's console cookie."""

    request_id: str
    params: Mapping[str, str | None] = field(repr=False)
    session_cookie: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class ResumeBroker(Command[BrokerRedirect]):
    """The return of a broker attempt's console sign-in: the attempt's handle and the new console cookie."""

    request_id: str
    handle: str | None = field(default=None, repr=False)
    session_cookie: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class RedeemBrokerCode(Command[BrokerTokens]):
    """``brokerToken``, once the client authenticated: the code, its redirect and the PKCE verifier."""

    request_id: str
    code: str = field(repr=False)
    redirect_uri: str
    code_verifier: str = field(repr=False)


def client_authenticated(authorization: str | None, secret: str | None) -> bool:
    """``client_secret_basic`` of ``baton-broker`` (RFC 6749 section 2.3.1: each part form-encoded, then base64),
    the secret compared in constant time; False whenever the broker has no secret."""
    if secret is None or authorization is None:
        return False
    scheme, _, credentials = authorization.partition(" ")
    if scheme.lower() != "basic" or not credentials or len(credentials) > 1024:
        return False
    try:
        decoded = base64.b64decode(credentials.strip(), validate=True).decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return False
    client, separator, given = decoded.partition(":")
    if not separator:
        return False
    client_ok = secrets.compare_digest(unquote_plus(client).encode(), BROKER_CLIENT.encode())
    secret_ok = secrets.compare_digest(unquote_plus(given).encode(), secret.encode())
    return client_ok and secret_ok


@service
class BrokerService:
    def __init__(
        self,
        attempts: LoginAttemptStore,
        codes: BrokerCodeStore,
        sessions: ConsoleSessionStore,
        members: MemberRepository,
        signer: BrokerSigner,
        clock: DatabaseClock,
        properties: BatonProperties,
        window: SignInWindow | None = None,
    ) -> None:
        """``window`` is the application's (always registered); a slice without it applies no suspension window."""
        self._attempts = attempts
        self._codes = codes
        self._sessions = sessions
        self._members = members
        self._signer = signer
        self._clock = clock
        self._window = window
        broker = properties.broker
        self._redirect_uri = broker.redirect_uri if broker.configured and signer.configured else None
        self._secret = broker.client_secret.get_secret_value() if broker.client_secret is not None else None
        self._issuer = properties.broker_issuer
        self._public_url = properties.public_url

    @property
    def issuer(self) -> str:
        return self._issuer

    @property
    def configured(self) -> bool:
        return self._redirect_uri is not None

    def discovery(self) -> dict[str, Any]:
        """OpenID Provider metadata for the one client (``getBrokerConfiguration``)."""
        base = self._issuer
        return {
            "issuer": base,
            "authorization_endpoint": f"{base}/authorize",
            "token_endpoint": f"{base}/token",
            "jwks_uri": f"{base}/jwks",
            "response_types_supported": ["code"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["ES256"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": [CLIENT_AUTHENTICATION],
            "grant_types_supported": ["authorization_code"],
            "scopes_supported": ["openid"],
            "claims_supported": ["iss", "sub", "aud", "exp", "iat", "nonce", "auth_time", "org"],
            "authorization_response_iss_parameter_supported": True,
        }

    def jwks(self) -> dict[str, Any]:
        return self._signer.jwks()

    def client_authenticated(self, authorization: str | None) -> bool:
        return self.configured and client_authenticated(authorization, self._secret)

    def request(self, params: Mapping[str, str | None]) -> tuple[BrokerRequest, str | None]:
        """The checked authorization request and its ``login_hint``; ``BrokerRequestRefusedError`` otherwise."""
        return broker_request(params, redirect_uri=self._redirect_uri)

    def readback(self, request: BrokerRequest) -> BrokerRequest:
        """A kept request is used only while its redirect is still the registered one."""
        if self._redirect_uri is None or request.redirect_uri != self._redirect_uri:
            raise BrokerResumeGoneError
        return request

    # -- console sessions --------------------------------------------------------------------------------------------

    async def resolve_session(self, cookie: str | None) -> tuple[uuid.UUID, uuid.UUID] | None:
        """In a resolver unit: the organization and console session the browser's cookie names."""
        if cookie is None or not secret_shaped(cookie):
            return None
        return await self._sessions.resolve(secret_hash(cookie))

    async def usable(self, org_id: uuid.UUID, session_id: uuid.UUID) -> ConsoleSession | None:
        """In the organization's read-only unit: the session when a connector may sign in with it: live, of full
        reach (never a break-glass or link-only session), its member an active person the suspension window has not
        stopped (decision 10)."""
        session = await self._sessions.get(org_id, session_id)
        now = await self._clock.now()
        if session is None or not session.live(now) or session.purpose is not SessionPurpose.FULL:
            return None
        member = await self._members.get(org_id, session.member_id)
        if member is None or not member.active or member.kind is not MemberKind.PERSON:
            return None
        if self._window is not None and (await self._window.of_member(org_id, member.id)).suspended:
            return None
        return session

    async def issue(self, session: ConsoleSession, request: BrokerRequest) -> str:
        """In the organization's unit: a code for the session's member, and the redirect back with ``code``,
        ``state`` and ``iss`` (RFC 9207)."""
        issued = issue_code(
            request,
            org_id=session.org_id,
            member_id=session.member_id,
            auth_time=session.created_at,
            now=await self._clock.now(),
        )
        await self._codes.put(
            BrokerCode(
                code_hash=issued.code_hash,
                org_id=issued.org_id,
                member_id=issued.member_id,
                nonce=issued.nonce,
                code_challenge=issued.code_challenge,
                redirect_uri=issued.redirect_uri,
                auth_time=issued.auth_time,
                created_at=issued.created_at,
                expires_at=issued.expires_at,
            )
        )
        return _back(request.redirect_uri, {"code": issued.code, "state": request.state, "iss": self._issuer})

    def denied(self, request: BrokerRequest) -> str:
        """``error=access_denied`` to the registered redirect (RFC 6749 section 4.1.2.1)."""
        return _back(request.redirect_uri, {"error": "access_denied", "state": request.state, "iss": self._issuer})

    # -- the sign-in at the console ---------------------------------------------------------------------------------

    async def hold(self, request: BrokerRequest, login_hint: str | None) -> BrokerRedirect:
        """In a resolver unit: keep the request in a broker attempt and send the person to the console sign-in, which
        returns to ``authorizeBroker`` without parameters."""
        attempt = LoginAttempt.start(
            return_to=RESUME_PATH,
            now=await self._clock.now(),
            purpose=LoginPurpose.BROKER,
            broker_request=request,
        )
        await self._attempts.put(attempt)
        query = {"return_to": RESUME_PATH}
        if login_hint is not None:
            query["login_hint"] = login_hint
        return BrokerRedirect("/auth/login?" + urlencode(query), handle=attempt.state)

    async def take(self, handle: str | None) -> LoginAttempt | None:
        """In a resolver unit of its own, which commits: remove and return the attempt this browser's broker cookie
        names, or None when there is none or it is used already (single use). It refuses nothing: ``accept`` decides
        after this unit commits, because a refusal raised inside it would roll the removal back and leave a refused
        attempt usable."""
        if handle is None or not secret_shaped(handle):
            return None
        return await self._attempts.take(handle)

    async def accept(self, attempt: LoginAttempt | None) -> BrokerRequest:
        """In a read-only unit, after the unit that took ``attempt`` committed: a broker attempt within its 10 minutes,
        whose request's redirect is still the registered one; ``BrokerResumeGoneError`` otherwise, and the attempt is
        used up already."""
        if attempt is None or attempt.expired(await self._clock.now()):
            raise BrokerResumeGoneError
        if attempt.purpose is not LoginPurpose.BROKER or attempt.broker_request is None:
            raise BrokerResumeGoneError
        return self.readback(attempt.broker_request)

    # -- the token endpoint -----------------------------------------------------------------------------------------

    async def redeem(self, code: str) -> BrokerCode | None:
        """In a resolver unit that commits: the code's row, taken once; None when unknown, used or expired."""
        if not code_shaped(code):
            return None
        return await self._codes.redeem(code_hash(code))

    @staticmethod
    def check(found: BrokerCode | None, redirect_uri: str, verifier: str) -> BrokerCode:
        """After the code is taken (so a mismatch uses it up): its redirect and PKCE verifier must match."""
        if found is None:
            raise BrokerGrantRefused("The code is unknown, used or expired.")
        if not secrets.compare_digest(found.redirect_uri.encode(), redirect_uri.encode()):
            raise BrokerGrantRefused("The redirect does not match the code.")
        if not pkce_matches(verifier, found.code_challenge):
            raise BrokerGrantRefused("The PKCE verifier does not match the code.")
        return found

    async def tokens(self, code: BrokerCode) -> BrokerTokens:
        """In the organization's read-only unit: the member is still an active person; the signed ID token."""
        member = await self._members.get(code.org_id, code.member_id)
        if member is None or not member.active or member.kind is not MemberKind.PERSON:
            raise BrokerGrantRefused("The membership is not active.")
        claims = id_token_claims(
            issuer=self._issuer,
            org_id=code.org_id,
            member_id=code.member_id,
            nonce=code.nonce,
            auth_time=code.auth_time,
            now=await self._clock.now(),
        )
        return BrokerTokens(id_token=self._signer.sign(claims), access_token=secrets.token_urlsafe(32))


def _back(redirect_uri: str, query: Mapping[str, str]) -> str:
    separator = "&" if "?" in redirect_uri else "?"
    return redirect_uri + separator + urlencode(dict(query))


# -- handlers ------------------------------------------------------------------------------------------------------


async def _with_session(
    broker: BrokerService, request_id: str, cookie: str | None, request: BrokerRequest
) -> str | None:
    """The redirect with a code when the browser's console session can be used, else None."""
    found = await _in_unit(
        TransactionSettings.resolver(request_id), lambda: broker.resolve_session(cookie), read_only=True
    )
    if found is None:
        return None
    org_id, session_id = found
    unit = TransactionSettings.system(org_id, request_id)
    session = await _in_unit(unit, lambda: broker.usable(org_id, session_id), read_only=True)
    if session is None:
        return None
    usable = session
    return await _in_unit(unit, lambda: broker.issue(usable, request))


@command_handler
@service
class AuthorizeBrokerHandler(CommandHandler[AuthorizeBroker, BrokerRedirect]):
    """The request checked outside any unit; the console session resolved in a resolver unit and read in the
    organization's read-only unit; the code written in the organization's unit; a broker attempt in a resolver
    unit."""

    def __init__(self, broker: BrokerService) -> None:
        super().__init__()
        self._broker = broker

    async def do_handle(self, command: AuthorizeBroker) -> BrokerRedirect:
        broker = self._broker
        request, hint = broker.request(command.params)
        location = await _with_session(broker, command.request_id, command.session_cookie, request)
        if location is not None:
            return BrokerRedirect(location)
        return await _in_unit(TransactionSettings.resolver(command.request_id), lambda: broker.hold(request, hint))


@command_handler
@service
class ResumeBrokerHandler(CommandHandler[ResumeBroker, BrokerRedirect]):
    """The broker attempt taken in a resolver unit that commits before it is checked, so a refused resume (an expired
    attempt, a console sign-in's attempt, a redirect no longer registered) uses it up; then the console session the
    sign-in opened, or ``access_denied`` when it cannot be used: the resume never sends the person to sign in again,
    so a sign-in that keeps failing cannot loop."""

    def __init__(self, broker: BrokerService) -> None:
        super().__init__()
        self._broker = broker

    async def do_handle(self, command: ResumeBroker) -> BrokerRedirect:
        broker = self._broker
        resolver = TransactionSettings.resolver(command.request_id)
        taken = await _in_unit(resolver, lambda: broker.take(command.handle))
        request = await _in_unit(resolver, lambda: broker.accept(taken), read_only=True)
        location = await _with_session(broker, command.request_id, command.session_cookie, request)
        return BrokerRedirect(location if location is not None else broker.denied(request))


@command_handler
@service
class RedeemBrokerCodeHandler(CommandHandler[RedeemBrokerCode, BrokerTokens]):
    """The code taken in a resolver unit that commits before its redirect and verifier are checked, so a code works
    once whatever follows; the member read and the ID token signed in the organization's read-only unit."""

    def __init__(self, broker: BrokerService) -> None:
        super().__init__()
        self._broker = broker

    async def do_handle(self, command: RedeemBrokerCode) -> BrokerTokens:
        broker = self._broker
        taken = await _in_unit(TransactionSettings.resolver(command.request_id), lambda: broker.redeem(command.code))
        code = broker.check(taken, command.redirect_uri, command.code_verifier)
        return await _in_unit(
            TransactionSettings.system(code.org_id, command.request_id), lambda: broker.tokens(code), read_only=True
        )


__all__ = [
    "RESUME_PATH",
    "AuthorizeBroker",
    "AuthorizeBrokerHandler",
    "BrokerRedirect",
    "BrokerRequestRefusedError",
    "BrokerResumeGoneError",
    "BrokerService",
    "BrokerSigner",
    "BrokerTokens",
    "RedeemBrokerCode",
    "RedeemBrokerCodeHandler",
    "ResumeBroker",
    "ResumeBrokerHandler",
    "client_authenticated",
]
