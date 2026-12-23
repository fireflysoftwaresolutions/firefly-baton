"""baton-issued opaque tokens (ADR 0009): format, kinds, lifetimes, scope rules, rotation and reuse detection.

A token is ``btn_<kind>_<43 base62 characters of 32 random bytes>_<6 base62 characters of a CRC32 check>``. Only
the SHA-256 of the whole string is stored; the plain token is shown once. The check lets secret scanners recognize
tokens and lets the server refuse a malformed one before any database call (C-BE-01).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import secrets
import uuid
import zlib
from dataclasses import dataclass, field
from enum import StrEnum

from pyfly.domain import AggregateRoot, ValueObject

from baton_protocol.canonical import format_time
from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import Conflict, Unauthorized, ValidationFailed
from baton_server.shared.kernel.events import EntryDraft
from baton_server.shared.kernel.principal import Scope

BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
SECRET_LENGTH = 43
CHECK_LENGTH = 6
MAX_TOKEN_LENGTH = 1280


class TokenKind(StrEnum):
    DEVICE = "device"
    SESSION = "session"
    DELEGATED = "delegated"
    SERVICE = "service"
    CONNECTOR = "connector"
    ADMIN = "admin"

    @property
    def code(self) -> str:
        return _CODES[self]

    @classmethod
    def from_code(cls, code: str) -> TokenKind | None:
        return _KINDS_BY_CODE.get(code)


_CODES = {
    TokenKind.DEVICE: "dev",
    TokenKind.SESSION: "ses",
    TokenKind.DELEGATED: "del",
    TokenKind.SERVICE: "svc",
    TokenKind.CONNECTOR: "con",
    TokenKind.ADMIN: "adm",
}
_KINDS_BY_CODE = {code: kind for kind, code in _CODES.items()}

# Longest lifetime per kind (ADR 0009, C-BE-33, C-BE-08). The runner kind is reserved for the next release (ADR
# 0041): it has no code here, so a ``btn_run_`` token is refused before any lookup.
MAX_LIFETIME: dict[TokenKind, dt.timedelta] = {
    TokenKind.DEVICE: dt.timedelta(days=90),
    TokenKind.SESSION: dt.timedelta(hours=12),
    TokenKind.DELEGATED: dt.timedelta(days=30),
    TokenKind.SERVICE: dt.timedelta(days=365),
    TokenKind.CONNECTOR: dt.timedelta(days=30),
    TokenKind.ADMIN: dt.timedelta(hours=1),
}
DEVICE_SLIDING = dt.timedelta(days=90)
ROTATION_GRACE = dt.timedelta(minutes=10)
ROTATION_MIN_AGE = dt.timedelta(days=1)

AGENT_SCOPES: frozenset[Scope] = frozenset(Scope) - {Scope.ADMIN}
# Agent-held tokens never carry admin (C-BE-08); connectors also never import or export the journal (C-BE-33).
FORBIDDEN_SCOPES: dict[TokenKind, frozenset[Scope]] = {
    TokenKind.DEVICE: frozenset({Scope.ADMIN}),
    TokenKind.SESSION: frozenset({Scope.ADMIN}),
    TokenKind.CONNECTOR: frozenset({Scope.ADMIN, Scope.IMPORT, Scope.JOURNAL_EXPORT}),
    TokenKind.DELEGATED: frozenset({Scope.ADMIN}),
    TokenKind.SERVICE: frozenset({Scope.ADMIN}),
    TokenKind.ADMIN: frozenset(),
}


def _base62(number: int, length: int) -> str:
    characters: list[str] = []
    for _ in range(length):
        number, remainder = divmod(number, 62)
        characters.append(BASE62[remainder])
    if number:
        raise ValueError("number does not fit")
    return "".join(reversed(characters))


def _check(body: str) -> str:
    return _base62(zlib.crc32(body.encode("ascii")), CHECK_LENGTH)


def hash_token(token: str) -> bytes:
    """The stored form: SHA-256 of the whole token string."""
    return hashlib.sha256(token.encode("ascii")).digest()


@dataclass(frozen=True, slots=True)
class IssuedSecret(ValueObject):
    """A new token: the plain text to show once and the hash to store."""

    plaintext: str = field(repr=False)
    token_hash: bytes = field(repr=False)
    kind: TokenKind


def generate_token(kind: TokenKind) -> IssuedSecret:
    random_part = _base62(int.from_bytes(secrets.token_bytes(32), "big"), SECRET_LENGTH)
    body = f"btn_{kind.code}_{random_part}"
    plaintext = f"{body}_{_check(body)}"
    return IssuedSecret(plaintext, hash_token(plaintext), kind)


def parse_token(presented: str) -> TokenKind | None:
    """The kind of a well-formed token whose check matches; None for anything else (no database call follows)."""
    if len(presented) > MAX_TOKEN_LENGTH or not presented.isascii():
        return None
    parts = presented.split("_")
    if len(parts) != 4 or parts[0] != "btn":
        return None
    _, code, random_part, check = parts
    kind = TokenKind.from_code(code)
    if kind is None or len(random_part) != SECRET_LENGTH or len(check) != CHECK_LENGTH:
        return None
    if any(character not in BASE62 for character in random_part + check):
        return None
    if not secrets.compare_digest(check, _check(f"btn_{code}_{random_part}")):
        return None
    return kind


def validate_scopes(kind: TokenKind, requested: frozenset[Scope]) -> frozenset[Scope]:
    """Scopes are fixed at issue; refuse the ones the kind may never carry."""
    if not requested:
        raise ValidationFailed("A token needs at least one scope.", errors=[("/scopes", "empty")])
    refused = requested & FORBIDDEN_SCOPES[kind]
    if refused:
        names = ", ".join(sorted(scope.value for scope in refused))
        raise ValidationFailed(
            f"A {kind.value} token cannot carry {names}.", errors=[("/scopes", f"not allowed: {names}")]
        )
    return requested


class RevocationReason(StrEnum):
    LOGOUT = "logout"
    ROTATED = "rotated"
    LOST_DEVICE = "lost_device"
    COMPROMISED = "compromised"
    MEMBER_REMOVED = "member_removed"
    ADMIN = "admin"
    SESSION_ENDED = "session_ended"
    EXPIRED = "expired"
    REISSUED = "reissued"
    SURFACE_DISABLED = "surface_disabled"


@dataclass(slots=True, eq=False)
class Token(AggregateRoot[uuid.UUID]):
    """A token record. ``family_id`` is the first token of a rotation line (the device token and its successors)."""

    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored token has its id
    kind: TokenKind
    token_hash: bytes = field(repr=False)
    scopes: frozenset[Scope]
    created_at: dt.datetime
    expires_at: dt.datetime
    subject_member_id: uuid.UUID | None = None
    subject_service_account_id: uuid.UUID | None = None
    actor_agent_id: uuid.UUID | None = None
    actor_service_account_id: uuid.UUID | None = None
    device_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    delegation_id: uuid.UUID | None = None
    project_ids: frozenset[uuid.UUID] | None = None
    sliding_days: int | None = None
    last_used_at: dt.datetime | None = None
    family_id: uuid.UUID | None = None
    rotated_from_token_id: uuid.UUID | None = None
    successor_token_id: uuid.UUID | None = None
    grace_until: dt.datetime | None = None
    revoked_at: dt.datetime | None = None
    revoked_reason: RevocationReason | None = None

    @property
    def family(self) -> uuid.UUID:
        """The first token of the rotation line (``tokens.family_id``); a token that never rotated is its own."""
        return self.family_id or self.id

    @property
    def sliding(self) -> bool:
        return self.sliding_days is not None

    def usable_at(self, now: dt.datetime) -> TokenState:
        """Whether a presented token may authenticate at ``now`` (the database clock)."""
        if self.revoked_at is not None:
            if self.revoked_reason is RevocationReason.ROTATED and self.grace_until is not None:
                return TokenState.IN_GRACE if now < self.grace_until else TokenState.REUSED_AFTER_ROTATION
            return TokenState.REVOKED
        if now >= self.expires_at:
            return TokenState.EXPIRED
        return TokenState.ACTIVE

    def refuse_unless_usable(self, now: dt.datetime) -> None:
        state = self.usable_at(now)
        if state is TokenState.EXPIRED:
            raise Unauthorized("The token has expired.", slug=ProblemType.TOKEN_EXPIRED)
        if state is TokenState.REVOKED and self.revoked_reason is RevocationReason.SESSION_ENDED:
            # ADR 0037 decision 3: the client starts a new session; every other revocation stays 401
            raise Conflict(ProblemType.SESSION_ENDED, "The session has ended; start a new one.")
        if state in (TokenState.REVOKED, TokenState.REUSED_AFTER_ROTATION):
            raise Unauthorized("The token was revoked.", slug=ProblemType.TOKEN_REVOKED)

    def touch(self, now: dt.datetime) -> None:
        """Record a use. A sliding token's expiry moves with the use but never past its kind's longest lifetime from
        its creation (the database's CHECK on ``tokens``); a device token slides past that by its daily rotation,
        whose successor starts a new 90 days (ADR 0009)."""
        self.last_used_at = now
        if self.sliding_days is not None and self.revoked_at is None:
            slid = max(self.expires_at, now + dt.timedelta(days=self.sliding_days))
            self.expires_at = min(slid, self.created_at + MAX_LIFETIME[self.kind])

    def revoke(self, now: dt.datetime, reason: RevocationReason) -> list[EntryDraft]:
        if self.revoked_at is not None and self.revoked_reason is not RevocationReason.ROTATED:
            return []
        self.revoked_at = now
        self.revoked_reason = reason
        self.grace_until = None
        return [EntryDraft("token.revoked", "token", self.id, {"reason": reason.value})]

    def rotation_due(self, now: dt.datetime) -> bool:
        """Device tokens rotate on use at most daily."""
        return self.kind is TokenKind.DEVICE and self.revoked_at is None and now - self.created_at >= ROTATION_MIN_AGE

    def rotate(
        self, now: dt.datetime, successor_id: uuid.UUID, successor_hash: bytes
    ) -> tuple[Token, list[EntryDraft]]:
        """Issue the successor; this token keeps working for the 10-minute grace (ADR 0009).

        A second rotation from the same token is a reuse: the caller revokes the whole family (C-BE-11).
        """
        if self.successor_token_id is not None:
            raise TokenReuseDetected(self.family)
        successor = Token(
            org_id=self.org_id,
            id=successor_id,
            kind=self.kind,
            token_hash=successor_hash,
            scopes=self.scopes,
            created_at=now,
            expires_at=now + MAX_LIFETIME[self.kind],
            subject_member_id=self.subject_member_id,
            subject_service_account_id=self.subject_service_account_id,
            actor_agent_id=self.actor_agent_id,
            actor_service_account_id=self.actor_service_account_id,
            device_id=self.device_id,
            session_id=self.session_id,
            delegation_id=self.delegation_id,
            project_ids=self.project_ids,
            sliding_days=self.sliding_days,
            family_id=self.family,
            rotated_from_token_id=self.id,
        )
        self.successor_token_id = successor_id
        self.revoked_at = now
        self.revoked_reason = RevocationReason.ROTATED
        self.grace_until = now + ROTATION_GRACE
        events = [
            EntryDraft("token.rotated", "token", self.id, {"successor": str(successor_id)}),
            successor.issued_event(),
        ]
        return successor, events

    def issued_event(self) -> EntryDraft:
        return EntryDraft(
            "token.issued",
            "token",
            self.id,
            {
                "kind": self.kind.value,
                "scopes": sorted(scope.value for scope in self.scopes),
                "expires_at": format_time(self.expires_at),
                "device": str(self.device_id) if self.device_id else None,
                "session": str(self.session_id) if self.session_id else None,
            },
        )


class TokenState(StrEnum):
    ACTIVE = "active"
    IN_GRACE = "in_grace"
    EXPIRED = "expired"
    REVOKED = "revoked"
    REUSED_AFTER_ROTATION = "reused_after_rotation"


class TokenRevokedMeanwhile(Exception):  # noqa: N818 - a refusal, answered as 401 token-revoked
    """A revocation committed while a successor's write waited for the token's row: nothing is issued."""

    def __init__(self, token_id: uuid.UUID) -> None:
        super().__init__("the token was revoked meanwhile")
        self.token_id = token_id


class TokenReuseDetected(Exception):  # noqa: N818 - a detection, answered as 401 after the family is revoked
    """A rotated token presented after its grace, or rotated twice: the family is compromised."""

    def __init__(self, family_id: uuid.UUID) -> None:
        super().__init__("token reuse detected")
        self.family_id = family_id


def new_token(
    *,
    org_id: uuid.UUID,
    token_id: uuid.UUID,
    secret: IssuedSecret,
    scopes: frozenset[Scope],
    now: dt.datetime,
    lifetime: dt.timedelta | None = None,
    **holders: uuid.UUID | frozenset[uuid.UUID] | None,
) -> Token:
    """A token of ``secret.kind`` with its scopes checked and its lifetime capped by the kind's maximum."""
    kind = secret.kind
    validate_scopes(kind, scopes)
    longest = MAX_LIFETIME[kind]
    chosen = longest if lifetime is None else min(lifetime, longest)
    if chosen <= dt.timedelta(0):
        raise ValidationFailed("A token lifetime is positive.", errors=[("/expires_in", "not positive")])
    token = Token(
        org_id=org_id,
        id=token_id,
        kind=kind,
        token_hash=secret.token_hash,
        scopes=scopes,
        created_at=now,
        expires_at=now + chosen,
        sliding_days=DEVICE_SLIDING.days if kind is TokenKind.DEVICE else None,
    )
    for name, value in holders.items():
        if not hasattr(token, name):
            raise TypeError(f"unknown token holder field {name}")
        setattr(token, name, value)
    if kind is TokenKind.SESSION and (token.session_id is None or token.device_id is None):
        raise ValueError("a session token names one session and one device")
    if kind in (TokenKind.CONNECTOR, TokenKind.ADMIN) and (token.device_id is None or token.subject_member_id is None):
        raise ValueError("a connector or admin token is bound to one device of one member")
    if kind is TokenKind.DELEGATED and (token.delegation_id is None or token.subject_member_id is None):
        raise ValueError("a delegated token names its delegation and member")
    if (token.subject_member_id is None) == (token.subject_service_account_id is None):
        raise ValueError("a token has exactly one subject: a member or a service account")
    return token
