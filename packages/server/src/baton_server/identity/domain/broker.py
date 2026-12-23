"""baton's broker for the MCP authorization server (ADR 0049 decision 13, D289, D308, R61.11).

Keycloak's ``baton`` realm holds no people: its one identity provider is this broker, so every connector sign-in
comes here and signs the person in exactly as the console does. The broker is an OpenID provider for one
confidential client only, ``baton-broker``, whose one redirect is the realm's broker endpoint, exactly; a request for
any other client or redirect is refused on a page of its own and never redirected, so the broker is no open
authorization server.

Its codes live 60 seconds and work once, PKCE S256 is required, and its ID tokens (ES256, 5 minutes) carry ``iss``,
``sub`` = the member id, ``aud`` ``baton-broker``, ``nonce``, ``auth_time`` and ``org``, never an email or a name.
``auth_time`` is baton's own record of the accepted sign-in the code rests on (the console session's opening, in
database time), never a provider's claim (D308).
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import re
import secrets
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from baton_protocol.ids import encode
from baton_server.shared.kernel.errors import BadRequest, Unauthorized

BROKER_CLIENT = "baton-broker"
CODE_LIFETIME = dt.timedelta(seconds=60)
ID_TOKEN_LIFETIME = dt.timedelta(minutes=5)
ACCESS_TOKEN_SECONDS = 60
JWKS_CACHE_SECONDS = 600
"""What ``getBrokerJwks`` lets Keycloak cache: a new key is published at least this long before it signs."""
KEY_RETIRE_AFTER = ID_TOKEN_LIFETIME + dt.timedelta(seconds=JWKS_CACHE_SECONDS)
"""How long a retired key stays published after it last signed: the ID token's lifetime plus the cache time."""
DISCOVERY_CACHE_SECONDS = 3600

_ASCII_VALUE = re.compile(r"^[\x21-\x7e]{8,500}$")
_CHALLENGE = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
_VERIFIER = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
_CODE = re.compile(r"^[A-Za-z0-9_-]{20,200}$")
_SCOPE = re.compile(r"^[\x21\x23-\x5b\x5d-\x7e]+(?: [\x21\x23-\x5b\x5d-\x7e]+)*$")


class BrokerRequestRefusedError(BadRequest):
    """An authorization request the broker answers with its own error page (400), never with a redirect: the client
    or the redirect is not the one registered, or the request itself is malformed. The page names the field, never a
    value the request carried."""

    def __init__(self, field_name: str, problem: str) -> None:
        super().__init__(
            "The connector sign-in request is not valid; start again from your chat app.",
            extensions={"errors": [{"pointer": f"/{field_name}", "message": problem}]},
        )
        self.field_name = field_name
        self.problem = problem


@dataclass(frozen=True, slots=True)
class BrokerRequest:
    """What Keycloak asked for, kept until the person is signed in: its ``state`` and ``nonce``, the PKCE challenge and
    the redirect (always the registered one, checked again whenever it is read back)."""

    state: str = field(repr=False)
    nonce: str = field(repr=False)
    code_challenge: str
    redirect_uri: str

    def record(self) -> dict[str, str]:
        """The JSON object ``console_login_attempts.broker_request`` keeps."""
        return {
            "state": self.state,
            "nonce": self.nonce,
            "code_challenge": self.code_challenge,
            "redirect_uri": self.redirect_uri,
        }

    @classmethod
    def from_record(cls, value: Mapping[str, Any]) -> BrokerRequest:
        return cls(
            state=str(value["state"]),
            nonce=str(value["nonce"]),
            code_challenge=str(value["code_challenge"]),
            redirect_uri=str(value["redirect_uri"]),
        )


def broker_request(params: Mapping[str, str | None], *, redirect_uri: str | None) -> tuple[BrokerRequest, str | None]:
    """The authorization request of ``authorizeBroker`` and its ``login_hint``, or ``BrokerRequestRefusedError``.

    The client and the redirect are checked first, and exactly: anything else is refused before any other field is
    read, so no answer of the broker ever redirects to an address it was handed. ``redirect_uri`` None (the broker
    is not set up) refuses every request."""
    if params.get("client_id") != BROKER_CLIENT:
        raise BrokerRequestRefusedError("client_id", "not the broker's client")
    if redirect_uri is None or params.get("redirect_uri") != redirect_uri:
        raise BrokerRequestRefusedError("redirect_uri", "not the registered redirect")
    if params.get("response_type") != "code":
        raise BrokerRequestRefusedError("response_type", "only code")
    scope = params.get("scope") or ""
    if len(scope) > 200 or not _SCOPE.fullmatch(scope) or "openid" not in scope.split(" "):
        raise BrokerRequestRefusedError("scope", "must contain openid")
    state = params.get("state") or ""
    if not _ASCII_VALUE.fullmatch(state):
        raise BrokerRequestRefusedError("state", "8 to 500 visible ASCII characters")
    nonce = params.get("nonce") or ""
    if not _ASCII_VALUE.fullmatch(nonce):
        raise BrokerRequestRefusedError("nonce", "8 to 500 visible ASCII characters")
    if params.get("code_challenge_method") != "S256":
        raise BrokerRequestRefusedError("code_challenge_method", "only S256")
    challenge = params.get("code_challenge") or ""
    if not _CHALLENGE.fullmatch(challenge):
        raise BrokerRequestRefusedError("code_challenge", "an RFC 7636 challenge")
    hint = params.get("login_hint")
    if hint is not None and (len(hint) > 254 or hint.count("@") != 1):
        raise BrokerRequestRefusedError("login_hint", "an email of at most 254 characters")
    return BrokerRequest(state=state, nonce=nonce, code_challenge=challenge, redirect_uri=redirect_uri), hint or None


def pkce_matches(verifier: str, challenge: str) -> bool:
    """RFC 7636 S256: ``BASE64URL(SHA256(verifier))`` equals the challenge, compared in constant time."""
    if not _VERIFIER.fullmatch(verifier):
        return False
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return secrets.compare_digest(computed, challenge)


def code_hash(code: str) -> bytes:
    """The SHA-256 ``broker_codes`` keeps: the code itself is never stored."""
    return hashlib.sha256(b"baton-broker-code\x00" + code.encode("ascii")).digest()


def code_shaped(code: str | None) -> bool:
    return code is not None and _CODE.fullmatch(code) is not None


@dataclass(frozen=True, slots=True)
class IssuedCode:
    """A new code with what its row keeps; ``code`` goes to Keycloak once and is never stored."""

    code: str = field(repr=False)
    code_hash: bytes = field(repr=False)
    org_id: uuid.UUID
    member_id: uuid.UUID
    nonce: str = field(repr=False)
    code_challenge: str
    redirect_uri: str
    auth_time: dt.datetime
    created_at: dt.datetime
    expires_at: dt.datetime


def issue_code(
    request: BrokerRequest, *, org_id: uuid.UUID, member_id: uuid.UUID, auth_time: dt.datetime, now: dt.datetime
) -> IssuedCode:
    """A single-use code of 60 seconds for the member, bound to the request's nonce, challenge and redirect;
    ``auth_time`` never later than ``now``."""
    code = secrets.token_urlsafe(32)
    return IssuedCode(
        code=code,
        code_hash=code_hash(code),
        org_id=org_id,
        member_id=member_id,
        nonce=request.nonce,
        code_challenge=request.code_challenge,
        redirect_uri=request.redirect_uri,
        auth_time=min(auth_time, now),
        created_at=now,
        expires_at=now + CODE_LIFETIME,
    )


def broker_subject(member_id: uuid.UUID) -> str:
    """The broker's ``sub`` for a member, its ``mbr_`` id: the realm's first broker login makes it the username of
    the member's realm user and keeps it in that user's ``baton_member`` attribute."""
    return encode("mbr", member_id)


def id_token_claims(
    *,
    issuer: str,
    org_id: uuid.UUID,
    member_id: uuid.UUID,
    nonce: str,
    auth_time: dt.datetime,
    now: dt.datetime,
) -> dict[str, Any]:
    """The broker's ID token (5 minutes): ids and times only, never an email or a name."""
    issued = int(now.timestamp())
    return {
        "iss": issuer,
        "sub": broker_subject(member_id),
        "aud": BROKER_CLIENT,
        "nonce": nonce,
        "auth_time": int(min(auth_time, now).timestamp()),
        "iat": issued,
        "exp": issued + int(ID_TOKEN_LIFETIME.total_seconds()),
        "org": encode("org", org_id),
    }


class BrokerGrantRefused(Unauthorized):
    """``invalid_grant``: the code is unknown, used, expired, or its redirect or PKCE verifier does not match."""
