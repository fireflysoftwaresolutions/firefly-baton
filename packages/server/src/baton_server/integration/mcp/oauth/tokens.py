"""Access tokens of the authorization server at ``/mcp`` (contracts/mcp-auth.md "Token validation", C-SE-02).

Every JWT is checked by pyfly's bounded ``JWKSTokenValidator``: the signature with a key of the realm's key set
(fetched from the issuer's discovery document, cached five minutes, at most one refresh a minute when an unknown
``kid`` arrives, so a rotated key is picked up and random ``kid`` values cannot force refetch storms), the algorithm
RS256 or ES256 only (never ``none`` or an HMAC), ``iss`` exactly the issuer, ``aud`` containing the canonical
resource URI ``<public url>/mcp`` or the full tool set's ``<public url>/mcp/all`` (D209), ``exp`` required and
``nbf`` when present, with 30 seconds of leeway. baton then requires what a connector access token always carries:
``typ`` ``Bearer`` (an ID token is refused), the client in ``azp`` (never the console's own client), ``auth_time``,
and ``baton_member``: the member id baton's broker named in its ID token, which the realm imported into the brokered
user's attribute of that name (sync mode force, admin-only) and the ``baton-mcp`` scope maps into the access token
(ADR 0049 decision 13). Keycloak's own ``sub`` names its user, never a member, and is not read. The verified token
becomes a ``ConnectorSignIn`` for the identity context, which maps it to the member and the connector device.

A token that fails any check is ``TokenRefusedError``; ``ended`` tells an expired token apart, so the challenge says the
sign-in ended. Network and key set failures leave the previous key set in use and refuse the token.

Discovery and the key set go through the ``mcp-authorization-server`` outbound wrapper: no redirects, no proxy from
the environment, ``httpx.Timeout(5.0, connect=2.0)``, 64 KiB, a breaker and a bulkhead, at most 3 retries.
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
from pyfly.security.oauth2.jwks import AsyncJWKSFetcher

from baton_protocol.ids import InvalidTypeIdError, decode
from baton_server.configuration import BatonProperties
from baton_server.identity.adapters.oidc.fetcher import Fetched, FetchFailure, FetchRefused, direct_request
from baton_server.identity.adapters.oidc.keycloak import KeycloakProperties
from baton_server.identity.adapters.oidc.outbound import Dependency, Outbound, OutboundCalls
from baton_server.identity.adapters.oidc.provider import checked_endpoint
from baton_server.identity.application.api import ConnectorSignIn, ConnectorTokenAuthenticator
from baton_server.integration.mcp.oauth.metadata import full_set_resource
from baton_server.integration.mcp.oauth.scopes import granted
from baton_server.integration.mcp.oauth.settings import McpOAuthProperties
from baton_server.shared.kernel.errors import Unavailable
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
REFUSED_CLIENTS = frozenset({"baton-console", "baton-broker"})
MEMBER_CLAIM = "baton_member"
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
    member = claims.get(MEMBER_CLAIM)
    if not isinstance(member, str) or len(member) > 40:
        raise TokenRefusedError("no member")
    try:
        member_id = decode(member, "mbr")
    except InvalidTypeIdError:
        raise TokenRefusedError("no member") from None
    issuer = claims.get("iss")
    auth_time = _time(claims, "auth_time")
    if not isinstance(issuer, str) or auth_time is None:
        raise TokenRefusedError("no issuer or sign-in time")
    return ConnectorSignIn(
        issuer=issuer, member_id=member_id, client_id=client, auth_time=auth_time, scopes=granted(claims.get("scope"))
    )


def access_token_validator(
    jwks_uri: str,
    *,
    issuer: str,
    resource: str,
    fetcher: JWKSFetcher | None = None,
    async_fetcher: AsyncJWKSFetcher | None = None,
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
        async_jwks_fetcher=async_fetcher,
    )


def _verified(validator: JWKSTokenValidator, token: str) -> dict[str, Any]:
    try:
        return validator.validate(token, timeout=TIMEOUT_SECONDS)
    except SecurityException as refused:
        raise TokenRefusedError(
            "invalid token", ended=isinstance(refused.__cause__, jwt.ExpiredSignatureError)
        ) from None


async def _verified_async(validator: JWKSTokenValidator, token: str) -> dict[str, Any]:
    try:
        return await validator.validate_async(token, timeout=TIMEOUT_SECONDS)
    except SecurityException as refused:
        raise TokenRefusedError(
            "invalid token", ended=isinstance(refused.__cause__, jwt.ExpiredSignatureError)
        ) from None
    except (FetchRefused, Unavailable):
        raise TokenRefusedError("the authorization server is unreachable") from None


@component
class ConnectorJwtAuthentication:
    """Verifies a connector's JWT and resolves it to the member's principal. ``configured`` is False while access
    tokens are switched off, and then every JWT is refused; switched on but incomplete, it stops the server.

    ``discover`` and ``fetcher`` replace discovery and the key set fetch (tests); unset, both go through the
    ``mcp-authorization-server`` wrapper."""

    def __init__(
        self,
        properties: BatonProperties,
        oauth: McpOAuthProperties,
        keycloak: KeycloakProperties,
        connectors: ConnectorTokenAuthenticator,
        discover: Callable[[str], tuple[str, str]] | None = None,
        fetcher: JWKSFetcher | None = None,
        outbound: OutboundCalls | None = None,
    ) -> None:
        oauth.require_complete(properties, directory_configured=keycloak.configured)
        self._issuer = oauth.issuer_of(properties)
        self._jwks_uri = oauth.jwks_uri
        self._resource = properties.mcp_resource
        self._connectors = connectors
        self._discover = discover
        self._fetcher = fetcher
        self._outbound: Outbound = (
            outbound.mcp_authorization_server if outbound is not None else Outbound(Dependency.MCP_AUTHORIZATION_SERVER)
        )
        self._validator: JWKSTokenValidator | None = None
        self._lock = asyncio.Lock()

    @property
    def configured(self) -> bool:
        return self._issuer is not None

    async def _get(self, uri: str, *, max_bytes: int) -> Fetched:
        checked_endpoint(uri, "the authorization server")
        return await self._outbound.fetch(
            lambda: direct_request("GET", uri, headers={"Accept": "application/json"}, max_bytes=max_bytes),
            idempotent=True,
        )

    async def _discovered_jwks_uri(self, issuer: str) -> str:
        """The issuer's ``jwks_uri`` from its discovery document, which must name exactly this issuer."""
        if self._discover is not None:
            jwks_uri, _ = await asyncio.to_thread(self._discover, issuer)
            return jwks_uri
        try:
            fetched = await self._get(
                f"{issuer.rstrip('/')}/.well-known/openid-configuration", max_bytes=JWKS_MAX_BYTES
            )
        except (FetchRefused, ValueError):
            raise TokenRefusedError("the authorization server is unreachable") from None
        document = fetched.json_object() if fetched.status == 200 else None
        jwks_uri = document.get("jwks_uri") if document is not None and document.get("issuer") == issuer else None
        if not isinstance(jwks_uri, str):
            raise TokenRefusedError("the authorization server is unreachable")
        try:
            return checked_endpoint(jwks_uri, "jwks_uri")
        except ValueError:
            raise TokenRefusedError("the authorization server is unreachable") from None

    async def _key_set(self, uri: str, *, timeout: float, max_bytes: int) -> bytes:  # noqa: ASYNC109 - pyfly's AsyncJWKSFetcher protocol
        async with asyncio.timeout(timeout):
            fetched = await self._get(uri, max_bytes=max_bytes)
        if fetched.status != 200:
            raise FetchRefused(FetchFailure.UNREACHABLE)
        return fetched.content

    async def _validator_now(self) -> JWKSTokenValidator:
        if self._issuer is None:
            raise TokenRefusedError("no authorization server is configured")
        async with self._lock:
            if self._validator is None:
                jwks_uri = self._jwks_uri
                if jwks_uri is None:
                    try:
                        jwks_uri = await self._discovered_jwks_uri(self._issuer)
                    except SecurityException:
                        raise TokenRefusedError("the authorization server is unreachable") from None
                self._validator = access_token_validator(
                    jwks_uri,
                    issuer=self._issuer,
                    resource=self._resource,
                    fetcher=self._fetcher,
                    async_fetcher=None if self._fetcher is not None else self._key_set,
                )
            return self._validator

    async def verify(self, token: str) -> ConnectorSignIn:
        validator = await self._validator_now()
        if self._fetcher is not None:
            claims = await asyncio.to_thread(_verified, validator, token)
        else:
            claims = await _verified_async(validator, token)
        return sign_in_of(claims)

    async def authenticate(self, token: str, request_id: str, network: str | None) -> Principal:
        return await self._connectors.authenticate(await self.verify(token), request_id, network)
