"""Outbound ports of the identity context: the OIDC provider, the authorization server's client directory, the
execution session behind a console sign-in, the rate limits of the device flow and the client network of a request.
The provider and the client directory are implemented in ``identity.adapters.oidc``; the console session starter is
execution's ``SessionService``; the limiter is ``identity.application.limits``."""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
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
