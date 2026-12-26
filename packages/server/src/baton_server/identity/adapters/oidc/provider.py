"""The console's OpenID Connect client at Keycloak or firefly id (ADR 0009, ADR 0028, D37, C-BE-03).

baton is a confidential client (``baton-console``) of the authorization code flow with PKCE S256. The provider's
endpoints come from its discovery document, whose ``issuer`` must equal the configured issuer exactly; pyfly's
``ClientRegistration`` holds them. The ID token is verified with pyfly's bounded ``JWKSTokenValidator`` (RS256 or
ES256, ``iss`` exact, ``aud`` the client, ``exp`` with 30 seconds of leeway); the console login service then checks
``azp``, ``nonce`` and ``auth_time`` (``check_id_token``).

Every outbound call is bounded: HTTPS only (plain HTTP only to a loopback provider in development), no redirects, no
proxy from the environment, ``httpx.Timeout(5.0, connect=2.0)``, 64 KiB; and goes through the ``identity-provider``
outbound wrapper (a breaker, a bulkhead, at most 3 retries of discovery and the key set, never of the token request).
The client secret travels only in the token request's Basic authorization, never in a log or an answer.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import ipaddress
from collections.abc import Mapping
from typing import Any, cast
from urllib.parse import urlencode, urlsplit

from pyfly.container import component
from pyfly.kernel import SecurityException
from pyfly.security.oauth2 import ClientRegistration, JWKSFetcher, JWKSTokenValidator
from pyfly.security.oauth2.jwks import AsyncJWKSFetcher

from baton_server.configuration import BatonProperties
from baton_server.identity.adapters.oidc.fetcher import Fetched, FetchRefused, direct_request
from baton_server.identity.adapters.oidc.outbound import Dependency, Outbound, OutboundCalls
from baton_server.identity.application.outbound import OidcProvider
from baton_server.identity.domain.console import NO_SUBJECT, IdTokenClaims, LoginAttempt
from baton_server.shared.kernel.errors import Unauthorized, Unavailable

TIMEOUT_SECONDS = 5.0
MAX_BYTES = 64 * 1024
ALGORITHMS = ["RS256", "PS256", "ES256"]
LEEWAY_SECONDS = 30
SCOPES = ("openid", "profile", "email")


def checked_endpoint(uri: object, name: str) -> str:
    """An absolute HTTPS URL without credentials or a fragment; HTTP only on a loopback host (development)."""
    if not isinstance(uri, str) or not uri:
        raise ValueError(f"{name} is missing")
    parts = urlsplit(uri)
    if not parts.hostname or parts.username is not None or parts.password is not None or parts.fragment:
        raise ValueError(f"{name} is not an absolute URL")
    if parts.scheme == "https":
        return uri
    try:
        loopback = ipaddress.ip_address(parts.hostname).is_loopback
    except ValueError:
        loopback = parts.hostname == "localhost"
    if parts.scheme == "http" and loopback:
        return uri
    raise ValueError(f"{name} needs HTTPS")


def registration_from(
    document: Mapping[str, Any], *, issuer: str, client_id: str, secret: str, redirect_uri: str
) -> ClientRegistration:
    """pyfly's registration from a discovery document that names exactly the configured issuer."""
    if document.get("issuer") != issuer:
        raise ValueError("the discovery document names another issuer")
    methods = document.get("code_challenge_methods_supported")
    if isinstance(methods, list) and "S256" not in methods:
        raise ValueError("the provider does not support PKCE S256")
    return ClientRegistration(
        registration_id="baton-console",
        client_id=client_id,
        client_secret=secret,
        redirect_uri=redirect_uri,
        scopes=list(SCOPES),
        authorization_uri=checked_endpoint(document.get("authorization_endpoint"), "authorization_endpoint"),
        token_uri=checked_endpoint(document.get("token_endpoint"), "token_endpoint"),
        jwks_uri=checked_endpoint(document.get("jwks_uri"), "jwks_uri"),
        issuer_uri=issuer,
        provider_name="OIDC",
        use_pkce=True,
        require_iss=False,
    )


def authorization_url(
    registration: ClientRegistration,
    attempt: LoginAttempt,
    *,
    redirect_uri: str,
    acr_values: tuple[str, ...] = (),
) -> str:
    """The authorization request: code flow, PKCE S256, ``state`` and ``nonce``; a step-up adds ``max_age`` and
    ``prompt=login`` so the provider asks for the password again (ADR 0024); the person's typed email goes as
    ``login_hint``; the second factor levels of ``baton.oidc.second-factor.acr`` go as ``acr_values`` (decision 9)."""
    parameters = {
        "response_type": "code",
        "client_id": registration.client_id,
        "redirect_uri": redirect_uri,
        "scope": " ".join(registration.scopes),
        "state": attempt.state,
        "nonce": attempt.nonce,
        "code_challenge": attempt.code_challenge,
        "code_challenge_method": "S256",
    }
    if attempt.max_age_seconds is not None:
        parameters["max_age"] = str(attempt.max_age_seconds)
        parameters["prompt"] = "login"
    if attempt.login_hint is not None:
        parameters["login_hint"] = attempt.login_hint
    if acr_values:
        parameters["acr_values"] = " ".join(acr_values)
    separator = "&" if urlsplit(registration.authorization_uri).query else "?"
    return f"{registration.authorization_uri}{separator}{urlencode(parameters)}"


def _time(claims: Mapping[str, Any], name: str) -> dt.datetime | None:
    value = claims.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return dt.datetime.fromtimestamp(value, dt.UTC)


def id_token_claims(claims: Mapping[str, Any]) -> IdTokenClaims:
    """The verified claims the callback needs; a missing ``exp`` or ``sub`` is a refusal."""
    expires_at = _time(claims, "exp")
    subject = claims.get("sub")
    issuer = claims.get("iss")
    if not isinstance(subject, str) or not subject:
        raise Unauthorized(NO_SUBJECT)
    if expires_at is None or not isinstance(issuer, str):
        raise Unauthorized("The identity provider's answer could not be verified.")
    audience = claims.get("aud")
    audiences: tuple[str, ...]
    if isinstance(audience, str):
        audiences = (audience,)
    elif isinstance(audience, list):
        audiences = tuple(str(item) for item in cast("list[object]", audience))
    else:
        audiences = ()
    groups = claims.get("groups")
    group_names = tuple(str(item) for item in cast("list[object]", groups)) if isinstance(groups, list) else ()
    email = claims.get("email")
    name = claims.get("name")
    nonce = claims.get("nonce")
    azp = claims.get("azp")
    acr = claims.get("acr")
    return IdTokenClaims(
        issuer=issuer,
        subject=subject[:255],
        audience=audiences,
        authorized_party=azp if isinstance(azp, str) else None,
        expires_at=expires_at,
        nonce=nonce if isinstance(nonce, str) else None,
        auth_time=_time(claims, "auth_time"),
        email=email if isinstance(email, str) and len(email) <= 320 else None,
        email_verified=claims.get("email_verified") is True,
        name=name if isinstance(name, str) else None,
        groups=group_names,
        issued_at=_time(claims, "iat"),
        not_before=_time(claims, "nbf"),
        amr=_methods(claims.get("amr")),
        acr=acr if isinstance(acr, str) and len(acr) <= 200 else None,
    )


def _methods(value: object) -> tuple[str, ...]:
    """``amr`` as RFC 8176 method names: strings of at most 32 characters, at most 20 of them; anything else none."""
    if not isinstance(value, list):
        return ()
    methods = [item for item in cast("list[object]", value) if isinstance(item, str) and 1 <= len(item) <= 32]
    return tuple(methods[:20])


def id_token_validator(
    registration: ClientRegistration,
    fetcher: JWKSFetcher | None = None,
    async_fetcher: AsyncJWKSFetcher | None = None,
) -> JWKSTokenValidator:
    """pyfly's bounded JWKS validator as the console's ID tokens need it: RS256, PS256 or ES256, ``iss`` exact,
    ``aud`` the client, ``exp`` required, 30 seconds of leeway, the key set fetched within 5 seconds and 64 KiB."""
    return JWKSTokenValidator(
        registration.jwks_uri,
        issuer=registration.issuer_uri,
        audiences=[registration.client_id],
        algorithms=ALGORITHMS,
        leeway=LEEWAY_SECONDS,
        jwks_timeout=TIMEOUT_SECONDS,
        jwks_max_bytes=MAX_BYTES,
        jwks_fetcher=fetcher,
        async_jwks_fetcher=async_fetcher,
    )


@component
class OidcClient(OidcProvider):
    """The provider of ``baton.oidc``; unset (the dev and test profiles without a provider), a sign-in answers 503."""

    def __init__(self, properties: BatonProperties, outbound: OutboundCalls | None = None) -> None:
        self._outbound: Outbound = (
            outbound.identity_provider if outbound is not None else Outbound(Dependency.IDENTITY_PROVIDER)
        )
        oidc = properties.oidc
        self._issuer = oidc.issuer or ""
        self._client_id = oidc.client_id or ""
        self._secret = oidc.client_secret.get_secret_value() if oidc.client_secret is not None else ""
        self._redirect_uri = properties.callback_uri
        self._acr_values = oidc.second_factor.acr
        self._registration: ClientRegistration | None = None
        self._validator: JWKSTokenValidator | None = None
        self._lock = asyncio.Lock()

    @property
    def issuer(self) -> str:
        return self._issuer

    @property
    def client_id(self) -> str:
        return self._client_id

    async def _registered(self) -> tuple[ClientRegistration, JWKSTokenValidator]:
        if not self._issuer:
            raise Unavailable("No identity provider is configured for console sign-in.", retry_after_seconds=60)
        async with self._lock:
            if self._registration is None or self._validator is None:
                document = await self._get_json(f"{self._issuer.rstrip('/')}/.well-known/openid-configuration")
                try:
                    registration = registration_from(
                        document,
                        issuer=self._issuer,
                        client_id=self._client_id,
                        secret=self._secret,
                        redirect_uri=self._redirect_uri,
                    )
                except ValueError:
                    raise Unavailable("The identity provider's configuration is not usable.") from None
                self._validator = id_token_validator(registration, async_fetcher=self._key_set)
                self._registration = registration
            return self._registration, self._validator

    async def _get(self, uri: str, *, max_bytes: int = MAX_BYTES) -> Fetched:
        try:
            checked_endpoint(uri, "discovery")
            return await self._outbound.fetch(
                lambda: direct_request("GET", uri, headers={"Accept": "application/json"}, max_bytes=max_bytes),
                idempotent=True,
            )
        except (FetchRefused, ValueError):
            raise Unavailable("The identity provider is unreachable.") from None

    async def _get_json(self, uri: str) -> dict[str, Any]:
        return self._json(await self._get(uri))

    async def _key_set(self, uri: str, *, timeout: float, max_bytes: int) -> bytes:  # noqa: ASYNC109 - pyfly's AsyncJWKSFetcher protocol
        """pyfly's ``AsyncJWKSFetcher`` for the provider's key set, through the wrapper."""
        async with asyncio.timeout(timeout):
            fetched = await self._get(uri, max_bytes=max_bytes)
        if fetched.status != 200:
            raise Unavailable("The identity provider answered unexpectedly.")
        return fetched.content

    @staticmethod
    def _json(response: Fetched) -> dict[str, Any]:
        document = response.json_object() if response.status == 200 and len(response.content) <= MAX_BYTES else None
        if document is None:
            raise Unavailable("The identity provider answered unexpectedly.")
        return document

    async def authorization_url(self, attempt: LoginAttempt, *, redirect_uri: str) -> str:
        registration, _ = await self._registered()
        return authorization_url(registration, attempt, redirect_uri=redirect_uri, acr_values=self._acr_values)

    async def exchange(self, code: str, *, code_verifier: str, redirect_uri: str) -> IdTokenClaims:
        registration, validator = await self._registered()
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
        }
        try:
            response = await self._outbound.fetch(
                lambda: direct_request(
                    "POST",
                    registration.token_uri,
                    data=form,
                    auth=(registration.client_id, cast("str", registration.client_secret)),
                    headers={"Accept": "application/json"},
                ),
                idempotent=False,
            )
        except FetchRefused:
            raise Unavailable("The identity provider is unreachable.") from None
        if response.status in (400, 401):
            raise Unauthorized("The identity provider refused the sign-in.")
        tokens = self._json(response)
        id_token = tokens.get("id_token")
        if not isinstance(id_token, str):
            raise Unauthorized("The identity provider's answer has no ID token.")
        try:
            claims = await validator.validate_async(id_token, timeout=TIMEOUT_SECONDS)
        except SecurityException:
            raise Unauthorized("The identity provider's answer could not be verified.") from None
        return id_token_claims(claims)
