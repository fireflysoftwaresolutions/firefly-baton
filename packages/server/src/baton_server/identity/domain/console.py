"""The console's backend-for-frontend session (ADR 0009, C-BE-03).

The server is a confidential OIDC client. A login keeps ``state``, ``nonce`` and the PKCE verifier server side;
the callback checks them once; the browser then holds only an opaque session cookie and a CSRF cookie whose value
it echoes in ``X-Baton-CSRF`` on every mutating call. Sessions end after 12 hours, or 8 hours without use.

A person with an active membership in several organizations of the deployment gets a pending sign-in instead (D160,
D180): a cookie whose secret the server keeps only as a SHA-256, lasting 5 minutes and naming no organization. Its
CSRF token and the secrets of the console session its choice opens are derived from that secret (HMAC-SHA256), so
nothing secret is stored and a retried choice answers the same session.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import re
import secrets
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from urllib.parse import urlsplit

from pyfly.domain import AggregateRoot, ValueObject

from baton_server.identity.domain.broker import BrokerRequest
from baton_server.shared.kernel.errors import ValidationFailed

LOGIN_LIFETIME = dt.timedelta(minutes=10)
PENDING_LIFETIME = dt.timedelta(minutes=5)
ABSOLUTE_LIFETIME = dt.timedelta(hours=12)
IDLE_LIFETIME = dt.timedelta(hours=8)
IDLE_WARNING = dt.timedelta(minutes=2)
STEP_UP_WINDOW = dt.timedelta(minutes=15)
AUTH_TIME_LEEWAY = dt.timedelta(seconds=60)
ID_TOKEN_LEEWAY = dt.timedelta(seconds=30)
DEFAULT_RETURN = "/"
_RETURN_PATH = re.compile(r"^/(?![/\\])[A-Za-z0-9._~!$&'()*+,;=:@%/?#-]*$")
_ORGANIZATION_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
_SECRET = re.compile(r"^[A-Za-z0-9_-]{20,200}$")


def secret_hash(value: str) -> bytes:
    return hashlib.sha256(value.encode("ascii")).digest()


def safe_return_to(value: str | None) -> str:
    """A relative console path only: no scheme, no host, no ``//`` or ``/\\`` prefix, at most 500 characters;
    anything else returns to the start page (open redirect, C-BE-03; openapi ``consoleLogin``)."""
    if not value:
        return DEFAULT_RETURN
    parts = urlsplit(value)
    if parts.scheme or parts.netloc or len(value) > 500 or not _RETURN_PATH.match(value):
        return DEFAULT_RETURN
    return value


def organization_slug(value: str | None, *, field_name: str = "organization") -> str | None:
    """An organization's slug as the sign-in names it: 2 to 63 lowercase letters, digits and dashes (422 otherwise)."""
    if value is None:
        return None
    if not _ORGANIZATION_SLUG.match(value):
        raise ValidationFailed(f"{field_name} is an organization's slug.", errors=[(f"/{field_name}", "not a slug")])
    return value


def secret_shaped(value: str | None) -> bool:
    """Whether a presented cookie could be one of baton's secrets (URL-safe base64, 20 to 200 characters), checked
    before it is hashed."""
    return value is not None and _SECRET.match(value) is not None


def _derived(secret: str, purpose: str) -> str:
    digest = hmac.new(secret.encode("ascii"), purpose.encode("ascii"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def pending_csrf(secret: str) -> str:
    """The CSRF token of a pending sign-in (D180): the console echoes it in ``X-Baton-CSRF`` when it chooses."""
    return _derived(secret, "baton:sign-in:csrf")


def pending_csrf_matches(secret: str, presented: str | None) -> bool:
    if presented is None or not presented.isascii():
        return False
    return secrets.compare_digest(presented, pending_csrf(secret))


def chosen_session_secrets(secret: str, org_id: uuid.UUID) -> tuple[str, str]:
    """The cookie and CSRF secrets of the console session that choosing ``org_id`` opens: another organization gives
    other secrets, and neither is the pending sign-in's CSRF token, so the choice rotates it."""
    return _derived(secret, f"baton:sign-in:session:{org_id}"), _derived(secret, f"baton:sign-in:session-csrf:{org_id}")


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class LoginPurpose(StrEnum):
    """What the callback does with a sign-in (ADR 0049 decision 12): open a console session (``sign_in``, ``step_up``),
    record a provider test and sign nobody in (``test``), record an identity on a link's member (``link``), or answer
    the broker (``broker``)."""

    SIGN_IN = "sign_in"
    STEP_UP = "step_up"
    TEST = "test"
    LINK = "link"
    BROKER = "broker"


@dataclass(frozen=True, slots=True)
class LoginStart(ValueObject):
    """A sign-in just started: the provider's URL (or the next page) and the browser secret the login cookie holds
    until the callback, which goes on only with that cookie (login CSRF)."""

    location: str
    browser: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class LoginAttempt(ValueObject):
    """One sign-in in flight, kept server side until its callback (single use, 10 minutes). Trust follows what the
    attempt binds (the organization, its provider, the purpose and, for a test or a link, the member and the test or
    link), never the issuer string the callback brings (D295, D308)."""

    state: str
    nonce: str = field(repr=False)
    code_verifier: str = field(repr=False)
    return_to: str
    created_at: dt.datetime
    max_age_seconds: int | None = None
    organization: str | None = None
    """The slug ``consoleLogin`` named, which skips the chooser (D160)."""
    purpose: LoginPurpose = LoginPurpose.SIGN_IN
    org_id: uuid.UUID | None = None
    """The organization whose provider the attempt went to, or that a deployment provider sign-in is for."""
    provider_id: uuid.UUID | None = None
    """None: the deployment provider."""
    member_id: uuid.UUID | None = None
    """A test's admin or a link's member."""
    target_id: uuid.UUID | None = None
    """A test's id or a link's id."""
    login_hint: str | None = field(default=None, repr=False)
    """The email the person typed (personal data: logs keep only its domain)."""
    broker_request: BrokerRequest | None = None
    """A broker attempt's request from the MCP authorization server, kept while the person signs in at the console
    (ADR 0049 decision 13). Its ``state`` is never sent to a provider: only a resumed ``authorizeBroker`` takes it."""
    browser_hash: bytes | None = field(default=None, repr=False)
    """The SHA-256 of the browser secret: the callback goes on only in the browser that started the attempt, which
    holds the secret in the login cookie (login CSRF). None for a broker attempt, whose ``state`` is that browser's
    cookie already."""
    browser_secret: str | None = field(default=None, repr=False, compare=False)
    """The browser secret itself, only on an attempt just started, for its login cookie; never stored."""

    def __post_init__(self) -> None:
        bound = self.member_id is not None and self.target_id is not None and self.org_id is not None
        if (self.purpose in (LoginPurpose.TEST, LoginPurpose.LINK)) != bound:
            raise ValueError("a test or a link attempt, and only one, names its organization, member and target")
        if (self.purpose is LoginPurpose.BROKER) != (self.broker_request is not None):
            raise ValueError("a broker attempt, and only one, keeps the authorization server's request")
        if self.provider_id is not None and self.org_id is None:
            raise ValueError("an organization provider's attempt names its organization")

    @classmethod
    def start(
        cls,
        *,
        return_to: str | None,
        now: dt.datetime,
        max_age_seconds: int | None = None,
        organization: str | None = None,
        purpose: LoginPurpose = LoginPurpose.SIGN_IN,
        org_id: uuid.UUID | None = None,
        provider_id: uuid.UUID | None = None,
        member_id: uuid.UUID | None = None,
        target_id: uuid.UUID | None = None,
        login_hint: str | None = None,
        broker_request: BrokerRequest | None = None,
    ) -> LoginAttempt:
        browser = None if purpose is LoginPurpose.BROKER else secrets.token_urlsafe(32)
        return cls(
            state=secrets.token_urlsafe(32),
            nonce=secrets.token_urlsafe(32),
            code_verifier=secrets.token_urlsafe(64),
            return_to=safe_return_to(return_to),
            created_at=now,
            max_age_seconds=max_age_seconds,
            organization=organization_slug(organization),
            purpose=purpose,
            org_id=org_id,
            provider_id=provider_id,
            member_id=member_id,
            target_id=target_id,
            login_hint=login_hint if login_hint is not None and len(login_hint) <= 254 else None,
            broker_request=broker_request,
            browser_hash=secret_hash(browser) if browser is not None else None,
            browser_secret=browser,
        )

    def started_in(self, browser: str | None) -> bool:
        """Whether ``browser``, the login cookie the callback brought, is this attempt's browser secret (compared in
        constant time). An attempt without a browser hash is started in no browser and matches none."""
        if browser is None or self.browser_hash is None or not secret_shaped(browser):
            return False
        return hmac.compare_digest(secret_hash(browser), self.browser_hash)

    def started(self, location: str) -> LoginStart:
        """Where the browser goes next, with the secret its login cookie keeps."""
        if self.browser_secret is None:
            raise ValueError("only an attempt just started for a browser has its browser secret")
        return LoginStart(location, self.browser_secret)

    @property
    def code_challenge(self) -> str:
        return pkce_challenge(self.code_verifier)

    @property
    def record_id(self) -> uuid.UUID:
        """The attempt's id in ``sign_in.refused`` and the request log: derived from ``state`` one way, so it names the
        attempt without revealing the state (a record id, not a secret, ADR 0051 decision 1)."""
        digest = hashlib.sha256(b"baton-login-attempt\x00" + self.state.encode("ascii", "replace")).digest()
        return uuid.UUID(bytes=digest[:16], version=4)

    @property
    def fresh(self) -> bool:
        """A step-up or a test asks the provider for a new sign-in (``max_age=0``)."""
        return self.max_age_seconds is not None

    def expired(self, now: dt.datetime) -> bool:
        return now - self.created_at > LOGIN_LIFETIME


@dataclass(frozen=True, slots=True)
class IdTokenClaims(ValueObject):
    """The claims of a validated ID token the callback needs."""

    issuer: str
    subject: str
    audience: tuple[str, ...]
    authorized_party: str | None
    expires_at: dt.datetime
    nonce: str | None
    auth_time: dt.datetime | None
    email: str | None
    email_verified: bool
    name: str | None
    groups: tuple[str, ...] = ()
    issued_at: dt.datetime | None = None
    """``iat``: required by the check; a token without it is refused."""
    not_before: dt.datetime | None = None
    amr: tuple[str, ...] = ()
    """RFC 8176 authentication methods: read for the break-glass second factor only, and only from the deployment
    provider, whose operator baton trusts (D308)."""
    acr: str | None = None


NO_SUBJECT = "The identity provider's ID token names no subject."


def second_factor_of(claims: IdTokenClaims, *, amr_values: Sequence[str], acr_values: Sequence[str]) -> str | None:
    """How a deployment provider's ID token shows a second factor, as ``member.break_glass_signed_in`` names it:
    ``amr`` when it holds one of ``amr_values``, ``acr`` when it equals one of ``acr_values``; None without one."""
    if any(method in amr_values for method in claims.amr):
        return "amr"
    if claims.acr is not None and claims.acr in acr_values:
        return "acr"
    return None


def check_id_token(
    claims: IdTokenClaims,
    *,
    issuer: str,
    client_id: str,
    nonce: str,
    now: dt.datetime,
    max_age_seconds: int | None = None,
) -> None:
    """``iss``, ``aud``, ``azp``, ``exp``, ``iat``, ``nbf`` and ``nonce`` of an ID token against database time
    (OIDC Core 3.1.3.7, C-BE-03, D309): ``iat`` required and ``nbf`` when present, neither more than 30 seconds
    ahead; an ``auth_time`` more than 60 seconds ahead is refused (D308); with ``max_age`` (a step-up sign-in) also an
    ``auth_time`` no older than it (OIDC Core 3.1.2.1, C-BE-08)."""
    problems: list[tuple[str, str]] = []
    if claims.issuer != issuer:
        problems.append(("/iss", "unexpected issuer"))
    if client_id not in claims.audience:
        problems.append(("/aud", "not for this client"))
    if len(claims.audience) > 1 and claims.authorized_party != client_id:
        problems.append(("/azp", "not this client"))
    if claims.authorized_party is not None and claims.authorized_party != client_id:
        problems.append(("/azp", "not this client"))
    if claims.expires_at <= now:
        problems.append(("/exp", "expired"))
    if claims.issued_at is None or claims.issued_at - ID_TOKEN_LEEWAY > now:
        problems.append(("/iat", "missing or in the future"))
    if claims.not_before is not None and claims.not_before - ID_TOKEN_LEEWAY > now:
        problems.append(("/nbf", "not valid yet"))
    if claims.auth_time is not None and claims.auth_time - AUTH_TIME_LEEWAY > now:
        problems.append(("/auth_time", "in the future"))
    if claims.nonce is None or not claims.nonce.isascii() or not secrets.compare_digest(claims.nonce, nonce):
        problems.append(("/nonce", "does not match the login"))
    if max_age_seconds is not None and (
        claims.auth_time is None or now - claims.auth_time > dt.timedelta(seconds=max_age_seconds) + AUTH_TIME_LEEWAY
    ):
        problems.append(("/auth_time", "not a fresh sign-in"))
    if problems:
        raise ValidationFailed("The sign-in could not be verified.", errors=problems)


def signed_in_at(claims: IdTokenClaims, now: dt.datetime) -> dt.datetime:
    """When the person signed in at the provider. An ID token without ``auth_time`` proves no recent sign-in, so it
    counts as older than the step-up window: privileged work and device approval then ask for a fresh sign-in."""
    if claims.auth_time is None:
        return now - STEP_UP_WINDOW - dt.timedelta(seconds=1)
    return min(claims.auth_time, now)


@dataclass(frozen=True, slots=True)
class PendingSignIn(ValueObject):
    """A sign-in with its identity and no organization yet (D160): 5 minutes, single use. The browser holds the
    secret in ``__Host-baton_signin``; the row keeps its SHA-256."""

    id_hash: bytes = field(repr=False)
    issuer: str
    subject: str
    auth_time: dt.datetime
    return_to: str
    email: str | None = field(repr=False)
    """The provider's verified email, shown only to the person signing in (D181, D208)."""
    created_at: dt.datetime
    expires_at: dt.datetime

    @classmethod
    def open(cls, claims: IdTokenClaims, *, return_to: str, now: dt.datetime) -> tuple[PendingSignIn, str, str]:
        """The pending sign-in of verified ``claims``, with its cookie secret and CSRF token, shown once."""
        secret = secrets.token_urlsafe(32)
        pending = cls(
            id_hash=secret_hash(secret),
            issuer=claims.issuer,
            subject=claims.subject,
            auth_time=signed_in_at(claims, now),
            return_to=safe_return_to(return_to),
            email=claims.email if claims.email_verified and claims.email else None,
            created_at=now,
            expires_at=now + PENDING_LIFETIME,
        )
        return pending, secret, pending_csrf(secret)


class SessionPurpose(StrEnum):
    """What a console session reaches (ADR 0049 decisions 3 and 9): everything (``full``); a break-glass admin's
    sign-in through the deployment provider while the organization requires its own (``break_glass``, 1 hour, the
    sign-in settings, the members and the organization's reads); or the identity link of a member signed in the old
    way while the provider is required (``link_only``, 1 hour)."""

    FULL = "full"
    BREAK_GLASS = "break_glass"
    LINK_ONLY = "link_only"


SHORT_SESSION = dt.timedelta(hours=1)


@dataclass(slots=True, eq=False)
class ConsoleSession(AggregateRoot[uuid.UUID]):
    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored session has its id
    session_hash: bytes = field(repr=False)
    csrf_hash: bytes = field(repr=False)
    member_id: uuid.UUID
    baton_session_id: uuid.UUID
    created_at: dt.datetime
    last_seen_at: dt.datetime
    expires_at: dt.datetime
    idle_expires_at: dt.datetime
    auth_time: dt.datetime
    ended_at: dt.datetime | None = None
    provider_id: uuid.UUID | None = None
    """The organization provider the sign-in came through; None: the deployment provider. A step-up goes back to
    it (ADR 0049 decision 11)."""
    purpose: SessionPurpose = SessionPurpose.FULL
    identity_id: uuid.UUID | None = None
    """The member identity of the sign-in."""

    @classmethod
    def open(
        cls,
        *,
        org_id: uuid.UUID,
        session_id: uuid.UUID,
        member_id: uuid.UUID,
        baton_session_id: uuid.UUID,
        now: dt.datetime,
        auth_time: dt.datetime,
        secrets_of: tuple[str, str] | None = None,
        provider_id: uuid.UUID | None = None,
        purpose: SessionPurpose = SessionPurpose.FULL,
        identity_id: uuid.UUID | None = None,
    ) -> tuple[ConsoleSession, str, str]:
        """A new session (a fresh id after every login) with its cookie and CSRF secrets, shown once: new random
        ones, or the ``(cookie, csrf)`` a pending sign-in's choice derives (``chosen_session_secrets``)."""
        cookie, csrf = secrets_of if secrets_of is not None else (secrets.token_urlsafe(32), secrets.token_urlsafe(32))
        session = cls(
            org_id=org_id,
            id=session_id,
            session_hash=secret_hash(cookie),
            csrf_hash=secret_hash(csrf),
            member_id=member_id,
            baton_session_id=baton_session_id,
            created_at=now,
            last_seen_at=now,
            expires_at=now + (ABSOLUTE_LIFETIME if purpose is SessionPurpose.FULL else SHORT_SESSION),
            idle_expires_at=now + (IDLE_LIFETIME if purpose is SessionPurpose.FULL else SHORT_SESSION),
            auth_time=min(auth_time, now),
            provider_id=provider_id,
            purpose=purpose,
            identity_id=identity_id,
        )
        return session, cookie, csrf

    def live(self, now: dt.datetime) -> bool:
        return self.ended_at is None and now < self.expires_at and now < self.idle_expires_at

    def answers_a_retried_choice(self, now: dt.datetime) -> bool:
        """A choice retried with the same pending sign-in answers this session again while it is live and no older
        than the pending sign-in could have been (5 minutes)."""
        return self.live(now) and now - self.created_at <= PENDING_LIFETIME

    def touch(self, now: dt.datetime) -> None:
        self.last_seen_at = now
        self.idle_expires_at = min(self.expires_at, now + IDLE_LIFETIME)

    def csrf_matches(self, presented: str | None) -> bool:
        if presented is None or not presented.isascii():
            return False
        return secrets.compare_digest(secret_hash(presented), self.csrf_hash)

    def step_up_until(self) -> dt.datetime:
        """Privileged operations need a sign-in under 15 minutes old (C-BE-08)."""
        return self.auth_time + STEP_UP_WINDOW

    def end(self, now: dt.datetime) -> None:
        if self.ended_at is None:
            self.ended_at = now
