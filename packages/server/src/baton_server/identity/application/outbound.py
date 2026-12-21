"""Outbound ports of the identity context: the OIDC provider, workload token verification, rate limits and the
client network of a request. Implemented in ``identity.adapters.oidc`` and ``shared.web``."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from baton_server.identity.domain.console import IdTokenClaims, LoginAttempt
from baton_server.identity.domain.runners import RunnerEnvironment


class OidcProvider(Protocol):
    def authorization_url(self, attempt: LoginAttempt, *, redirect_uri: str) -> str:
        """The provider's authorization endpoint with ``state``, ``nonce``, PKCE S256 and ``max_age`` when set."""
        ...

    async def exchange(self, code: str, *, code_verifier: str, redirect_uri: str) -> IdTokenClaims:
        """Redeem the code (confidential client) and return the ID token's claims after its signature is verified.

        ``iss``, ``aud``, ``azp``, ``exp`` and ``nonce`` are checked by the caller (``check_id_token``).
        """
        ...

    @property
    def issuer(self) -> str: ...

    @property
    def client_id(self) -> str: ...


class WorkloadTokenVerifier(Protocol):
    async def verify(self, token: str, environment: RunnerEnvironment) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
        """Verify the signature against the environment's JWKS (HTTPS only, public addresses only, no redirects,
        2-second timeout, 64 KiB cap) and return the header and the claims. Raises ``ValueError`` when invalid."""
        ...

    def unverified_issuer(self, token: str) -> str | None:
        """The ``iss`` claim before verification, to find the candidate environments."""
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
