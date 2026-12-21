"""Outbound ports of the identity context: the OIDC provider, the authorization server's client directory, session
revocation and registered clients, the execution session behind a console sign-in, the rate limits of the device flow
and the client network of a request. The provider and the authorization server ports are implemented in
``identity.adapters.oidc``; the console session starter is execution's ``SessionService``; the limiter is
``identity.application.limits``."""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from baton_server.identity.domain.console import IdTokenClaims, LoginAttempt


class OidcProvider(Protocol):
    async def authorization_url(self, attempt: LoginAttempt, *, redirect_uri: str) -> str:
        """The provider's authorization endpoint with ``state``, ``nonce``, PKCE S256, and ``max_age`` with
        ``prompt=login`` for a step-up sign-in."""
        ...

    async def exchange(self, code: str, *, code_verifier: str, redirect_uri: str) -> IdTokenClaims:
        """Redeem the code (confidential client) and return the ID token's claims after its signature is verified.

        ``iss``, ``aud``, ``azp``, ``exp``, ``nonce`` and ``auth_time`` are checked by the caller
        (``check_id_token``). Raises ``Unauthorized`` when the provider refuses or answers something unusable.
        """
        ...

    @property
    def issuer(self) -> str: ...

    @property
    def client_id(self) -> str: ...


class ConnectorClientDirectory(Protocol):
    async def redirect_uris(self, client_id: str) -> tuple[str, ...] | None:
        """The redirect URIs the authorization server holds for a client registered at it (the vendor of a dynamically
        registered connector), or None when it knows no such client or no directory is configured."""
        ...


class RevocationOutcome(StrEnum):
    """What the authorization server did when baton asked it to end a person's sign-ins for one client."""

    REVOKED = "revoked"
    NOTHING_TO_REVOKE = "nothing_to_revoke"
    NOT_CONFIGURED = "not_configured"


class AuthorizationServerRefusal(Exception):  # noqa: N818 - a refusal, not a programming error
    """The authorization server refused a request for good (a role baton's admin client lacks, an id it does not
    take): asking again changes nothing. A refusal that may pass on its own raises ``Unavailable`` instead."""


class ConnectorSessionRevoker(Protocol):
    async def revoke_offline_sessions(self, subject: str, client_id: str) -> RevocationOutcome:
        """Revoke the consent and every offline and online session the person ``subject`` holds for ``client_id``,
        so the client's refresh tokens stop working (C-SE-04). ``NOTHING_TO_REVOKE`` when the person holds none or is
        unknown there. Raises ``Unavailable`` when the authorization server cannot be reached or asks to come back,
        and ``AuthorizationServerRefusal`` when it refuses for good."""
        ...


@dataclass(frozen=True, slots=True)
class RegisteredClient:
    """A client a connector registered at the authorization server through anonymous dynamic registration.

    ``key`` is the authorization server's own id of the client; ``unused_since`` the moment baton's cleanup first
    found it unused and has not seen it used since (None while it is in use or not looked at yet)."""

    key: str
    client_id: str
    redirect_uris: tuple[str, ...]
    unused_since: dt.datetime | None


@dataclass(frozen=True, slots=True)
class RealmClients:
    """Every client of the realm counted (the registration cap counts them all), and the registered ones."""

    total: int
    cap: int
    registered: tuple[RegisteredClient, ...]


class RegisteredClients(Protocol):
    async def inventory(self) -> RealmClients | None:
        """The realm's clients, or None when no authorization server admin client is configured."""
        ...

    async def has_sessions(self, client: RegisteredClient) -> bool:
        """Whether anyone holds an online or offline session of the client (signed in through it and not ended)."""
        ...

    async def mark_unused(self, client: RegisteredClient, since: dt.datetime) -> None: ...

    async def mark_used(self, client: RegisteredClient) -> None: ...

    async def delete(self, client: RegisteredClient) -> None:
        """Delete the client and with it every session and token issued to it; an unknown client is no error."""
        ...


class ConsoleSessionStarter(Protocol):
    async def start_console_session(self, org_id: uuid.UUID, member_id: uuid.UUID) -> uuid.UUID:
        """The execution session behind a console sign-in (agent ``direct``, device web console), in the open unit."""
        ...


class RateLimiter(Protocol):
    async def allow(self, key: str, *, limit: int, per: dt.timedelta) -> int | None:
        """None when the call may go ahead; otherwise the seconds until it may (answered as 429 ``Retry-After``)."""
        ...


@dataclass(frozen=True, slots=True)
class ClientNetwork:
    """Where a request came from, as the console approval page shows it (C-BE-05, C-BE-06)."""

    address: str | None
    network: str | None
    country: str | None
