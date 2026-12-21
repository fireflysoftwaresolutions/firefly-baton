"""The console's backend-for-frontend session (ADR 0009, C-BE-03).

The server is a confidential OIDC client. A login keeps ``state``, ``nonce`` and the PKCE verifier server side;
the callback checks them once; the browser then holds only an opaque session cookie and a CSRF cookie whose value
it echoes in ``X-Baton-CSRF`` on every mutating call. Sessions end after 12 hours, or 8 hours without use.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import re
import secrets
import uuid
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from pyfly.domain import AggregateRoot, ValueObject

from baton_server.shared.kernel.errors import ValidationFailed

LOGIN_LIFETIME = dt.timedelta(minutes=10)
ABSOLUTE_LIFETIME = dt.timedelta(hours=12)
IDLE_LIFETIME = dt.timedelta(hours=8)
IDLE_WARNING = dt.timedelta(minutes=2)
STEP_UP_WINDOW = dt.timedelta(minutes=15)
AUTH_TIME_LEEWAY = dt.timedelta(seconds=60)
DEFAULT_RETURN = "/"
_RETURN_PATH = re.compile(r"^/(?![/\\])[A-Za-z0-9._~!$&'()*+,;=:@%/?#-]*$")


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


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


@dataclass(frozen=True, slots=True)
class LoginAttempt(ValueObject):
    """One sign-in in flight, kept server side until its callback (single use, 10 minutes)."""

    state: str
    nonce: str = field(repr=False)
    code_verifier: str = field(repr=False)
    return_to: str
    created_at: dt.datetime
    max_age_seconds: int | None = None

    @classmethod
    def start(cls, *, return_to: str | None, now: dt.datetime, max_age_seconds: int | None = None) -> LoginAttempt:
        return cls(
            state=secrets.token_urlsafe(32),
            nonce=secrets.token_urlsafe(32),
            code_verifier=secrets.token_urlsafe(64),
            return_to=safe_return_to(return_to),
            created_at=now,
            max_age_seconds=max_age_seconds,
        )

    @property
    def code_challenge(self) -> str:
        return pkce_challenge(self.code_verifier)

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


def check_id_token(
    claims: IdTokenClaims,
    *,
    issuer: str,
    client_id: str,
    nonce: str,
    now: dt.datetime,
    max_age_seconds: int | None = None,
) -> None:
    """``iss``, ``aud``, ``azp``, ``exp`` and ``nonce`` of an ID token (OIDC Core 3.1.3.7, C-BE-03); with
    ``max_age`` (a step-up sign-in) also an ``auth_time`` no older than it (OIDC Core 3.1.2.1, C-BE-08)."""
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
    if claims.nonce is None or not secrets.compare_digest(claims.nonce, nonce):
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
    ) -> tuple[ConsoleSession, str, str]:
        """A new session (a fresh id after every login) with its cookie and CSRF secrets, shown once."""
        cookie = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        session = cls(
            org_id=org_id,
            id=session_id,
            session_hash=secret_hash(cookie),
            csrf_hash=secret_hash(csrf),
            member_id=member_id,
            baton_session_id=baton_session_id,
            created_at=now,
            last_seen_at=now,
            expires_at=now + ABSOLUTE_LIFETIME,
            idle_expires_at=now + IDLE_LIFETIME,
            auth_time=min(auth_time, now),
        )
        return session, cookie, csrf

    def live(self, now: dt.datetime) -> bool:
        return self.ended_at is None and now < self.expires_at and now < self.idle_expires_at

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
