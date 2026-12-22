"""Access tokens of the authorization server at ``/mcp`` (contracts/mcp-auth.md "Token validation", C-SE-02).

Every JWT is checked by pyfly's bounded ``JWKSTokenValidator``: the signature with a key of the realm's key set
(fetched from the issuer's discovery document, cached five minutes, at most one refresh a minute when an unknown
``kid`` arrives, so a rotated key is picked up and random ``kid`` values cannot force refetch storms), the algorithm
RS256 or ES256 only (never ``none`` or an HMAC), ``iss`` exactly the issuer, ``aud`` containing the canonical
resource URI ``<public url>/mcp`` or the full tool set's ``<public url>/mcp/all`` (D209), ``exp`` required and
``nbf`` when present, with 30 seconds of leeway. baton then requires what a connector access token always carries:
``typ`` ``Bearer`` (an ID token is refused), the client in ``azp`` (never the console's own client), ``sub`` and
``auth_time``. The verified token becomes a ``ConnectorSignIn`` for the identity context, which maps it to the member
and the connector device.

A token that fails any check is ``TokenRefusedError``; ``ended`` tells an expired token apart, so the challenge says the
sign-in ended. Network and key set failures leave the previous key set in use and refuse the token.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import re
from collections.abc import Callable, Mapping
from typing import Any

import jwt
from pyfly.container import component
from pyfly.kernel import SecurityException
from pyfly.security.oauth2 import JWKSFetcher, JWKSTokenValidator
from pyfly.security.oauth2.resource_server import discover_oidc

from baton_server.configuration import BatonProperties
from baton_server.identity.adapters.oidc.keycloak import KeycloakProperties
from baton_server.identity.application.api import ConnectorSignIn, ConnectorTokenAuthenticator
from baton_server.integration.mcp.oauth.metadata import full_set_resource
from baton_server.integration.mcp.oauth.scopes import granted
from baton_server.integration.mcp.oauth.settings import McpOAuthProperties
from baton_server.shared.kernel.principal import Principal

ALGORITHMS = ["RS256", "ES256"]
LEEWAY_SECONDS = 30
TIMEOUT_SECONDS = 5.0
JWKS_MAX_BYTES = 64 * 1024
JWKS_CACHE_SECONDS = 300
JWKS_MIN_REFRESH_SECONDS = 60
MAX_TOKEN_BYTES = 8192
ACCESS_TOKEN_TYPE = "Bearer"  # noqa: S105 - Keycloak's typ claim of an access token, not a secret
# The console's confidential client signs people in to the console; its tokens never act at /mcp (AB-20).
REFUSED_CLIENTS = frozenset({"baton-console"})
_CLIENT_ID = re.compile(r"^[A-Za-z0-9._:-]{1,200}$")


class TokenRefusedError(Exception):
    """The bearer JWT is not an access token baton accepts at ``/mcp``."""

    def __init__(self, reason: str, *, ended: bool = False) -> None:
        super().__init__(reason)
        self.ended = ended


def looks_like_jwt(value: str) -> bool:
    """Three base64url segments: told apart from ``btn_…`` tokens before any check."""
    parts = value.split(".")
    return len(parts) == 3 and all(parts) and all(re.fullmatch(r"[A-Za-z0-9_-]+", part) for part in parts)


def _time(claims: Mapping[str, Any], name: str) -> dt.datetime | None:
    value = claims.get(name)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return dt.datetime.fromtimestamp(value, dt.UTC)


def sign_in_of(claims: Mapping[str, Any]) -> ConnectorSignIn:
    """The connector sign-in of claims the validator verified (signature, ``iss``, ``aud``, ``exp``, ``nbf``)."""
    if claims.get("typ") != ACCESS_TOKEN_TYPE:
        raise TokenRefusedError("not an access token")
    client = claims.get("azp")
    if not isinstance(client, str) or not _CLIENT_ID.fullmatch(client) or client in REFUSED_CLIENTS:
        raise TokenRefusedError("not a connector client")
    subject = claims.get("sub")
    if not isinstance(subject, str) or not 1 <= len(subject) <= 255:
        raise TokenRefusedError("no subject")
    issuer = claims.get("iss")
    auth_time = _time(claims, "auth_time")
    if not isinstance(issuer, str) or auth_time is None:
        raise TokenRefusedError("no issuer or sign-in time")
    return ConnectorSignIn(
        issuer=issuer, subject=subject, client_id=client, auth_time=auth_time, scopes=granted(claims.get("scope"))
    )


def access_token_validator(
    jwks_uri: str, *, issuer: str, resource: str, fetcher: JWKSFetcher | None = None
) -> JWKSTokenValidator:
    return JWKSTokenValidator(
        jwks_uri,
        issuer=issuer,
        audiences=[resource, full_set_resource(resource)],
        algorithms=ALGORITHMS,
        leeway=LEEWAY_SECONDS,
        jwks_timeout=TIMEOUT_SECONDS,
        jwks_cache_seconds=JWKS_CACHE_SECONDS,
        jwks_min_refresh_seconds=JWKS_MIN_REFRESH_SECONDS,
        jwks_max_bytes=JWKS_MAX_BYTES,
        max_token_bytes=MAX_TOKEN_BYTES,
        jwks_fetcher=fetcher,
    )


def _verified(validator: JWKSTokenValidator, token: str) -> dict[str, Any]:
    try:
        return validator.validate(token, timeout=TIMEOUT_SECONDS)
    except SecurityException as refused:
        raise TokenRefusedError(
            "invalid token", ended=isinstance(refused.__cause__, jwt.ExpiredSignatureError)
        ) from None


@component
class ConnectorJwtAuthentication:
    """Verifies a connector's JWT and resolves it to the member's principal. ``configured`` is False while access
    tokens are switched off, and then every JWT is refused; switched on but incomplete, it stops the server."""

    def __init__(
        self,
        properties: BatonProperties,
        oauth: McpOAuthProperties,
        keycloak: KeycloakProperties,
        connectors: ConnectorTokenAuthenticator,
        discover: Callable[[str], tuple[str, str]] | None = None,
        fetcher: JWKSFetcher | None = None,
    ) -> None:
        oauth.require_complete(properties, directory_configured=keycloak.configured)
        self._issuer = oauth.issuer_of(properties)
        self._jwks_uri = oauth.jwks_uri
        self._resource = properties.mcp_resource
        self._connectors = connectors
        self._discover = discover or (lambda issuer: discover_oidc(issuer, timeout=TIMEOUT_SECONDS))
        self._fetcher = fetcher
        self._validator: JWKSTokenValidator | None = None
        self._lock = asyncio.Lock()

    @property
    def configured(self) -> bool:
        return self._issuer is not None

    async def _validator_now(self) -> JWKSTokenValidator:
        if self._issuer is None:
            raise TokenRefusedError("no authorization server is configured")
        async with self._lock:
            if self._validator is None:
                jwks_uri = self._jwks_uri
                if jwks_uri is None:
                    try:
                        jwks_uri, _ = await asyncio.to_thread(self._discover, self._issuer)
                    except SecurityException:
                        raise TokenRefusedError("the authorization server is unreachable") from None
                self._validator = access_token_validator(
                    jwks_uri, issuer=self._issuer, resource=self._resource, fetcher=self._fetcher
                )
            return self._validator

    async def verify(self, token: str) -> ConnectorSignIn:
        validator = await self._validator_now()
        claims = await asyncio.to_thread(_verified, validator, token)
        return sign_in_of(claims)

    async def authenticate(self, token: str, request_id: str, network: str | None) -> Principal:
        return await self._connectors.authenticate(await self.verify(token), request_id, network)
