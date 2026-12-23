"""Discovery, the authorization request, the code exchange and ID token verification for organization providers
(ADR 0049 decisions 2, 7, 11 and 12; D289, D309).

Everything here reaches the provider through ``BoundedFetcher`` (the SSRF rules) under the provider's own breaker and
bulkhead (``OutboundCalls.for_provider``):

- discovery only at ``<issuer>/.well-known/openid-configuration``, whose ``issuer`` must equal the expected issuer
  exactly; the authorization, token and key set endpoints on the issuer's host or on the hosts the kind allows (Entra
  ``login.microsoftonline.com``; Google ``accounts.google.com``, ``oauth2.googleapis.com``, ``www.googleapis.com``);
  PKCE S256 required for ``oidc`` and whenever the document lists methods; client authentication by
  ``client_secret_basic``, or ``client_secret_post`` when discovery lists only that;
- the ID token verified with pyfly's ``JWKSTokenValidator``: RS256, PS256 or ES256, the ``kid`` looked up only in this
  provider's key set (at most 20 keys, 64 KiB, at most one refresh a minute), ``iss`` and ``aud`` exact; the
  domain's ``check_sign_in`` then checks the rest against database time;
- the token POST is never retried: its code works once.

A refusal is a ``DiscoveryRefusal`` naming the test step (``discovery``, ``keys`` or ``token``), baton's fixed words,
the setting to check and, at most, the provider's short error code through ``sanitize_inline()``. No text the
provider sent reaches a log, the journal or an answer.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, cast
from urllib.parse import urlencode, urlsplit

import jwt
from pyfly.kernel import SecurityException
from pyfly.security.oauth2 import JWKSTokenValidator

from baton_server.identity.adapters.oidc.fetcher import BoundedFetcher, FetchRefused
from baton_server.identity.adapters.oidc.outbound import Outbound
from baton_server.identity.domain.providers import ProviderKind, ProviderSettings, RefusalReason
from baton_server.shared.kernel.text import sanitize_inline

ALGORITHMS = ["RS256", "PS256", "ES256"]
MAX_KEYS = 20
MAX_BYTES = 64 * 1024
TIMEOUT_SECONDS = 5.0
LEEWAY_SECONDS = 30
JWKS_CACHE_SECONDS = 600
JWKS_MIN_REFRESH_SECONDS = 60
SCOPES = "openid profile email"
MAX_LOGIN_HINT = 254
PROVIDER_CODE_LIMIT = 64
KIND_HOSTS: Mapping[ProviderKind, frozenset[str]] = {
    ProviderKind.ENTRA_ID: frozenset({"login.microsoftonline.com"}),
    ProviderKind.GOOGLE_WORKSPACE: frozenset({"accounts.google.com", "oauth2.googleapis.com", "www.googleapis.com"}),
    ProviderKind.OIDC: frozenset(),
}
_CODE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


class ProviderStep(StrEnum):
    DISCOVERY = "discovery"
    KEYS = "keys"
    TOKEN = "token"  # noqa: S105 - the name of a test step, not a secret


class DiscoveryRefusal(Exception):  # noqa: N818 - a refusal the test reports, not a programming error
    def __init__(
        self,
        message: str,
        *,
        step: ProviderStep,
        setting: str | None = None,
        provider_code: str | None = None,
        reason: RefusalReason | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.step = step
        self.setting = setting
        self.provider_code = provider_code
        self.reason = reason


def provider_code(value: object) -> str | None:
    """A provider's short error code (the OAuth ``error``, an ``AADSTS`` number) as the console may show it: only a
    code-shaped value of at most 64 characters, through ``sanitize_inline()``; anything else is dropped."""
    if not isinstance(value, str) or not _CODE.fullmatch(value):
        return None
    return sanitize_inline(value, PROVIDER_CODE_LIMIT)


@dataclass(frozen=True, slots=True)
class ProviderMetadata:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    client_auth: str
    """``client_secret_basic`` or ``client_secret_post``."""
    iss_parameter: bool
    """RFC 9207: the provider sends ``iss`` with the authorization response, so the callback requires it."""


def discovery_url(issuer: str) -> str:
    return f"{issuer.rstrip('/')}/.well-known/openid-configuration"


def _endpoint(document: Mapping[str, Any], name: str, *, settings: ProviderSettings, fetcher: BoundedFetcher) -> str:
    value = document.get(name)
    refusal = DiscoveryRefusal(
        f"{settings.kind.label}'s discovery document names no usable {name}.",
        step=ProviderStep.DISCOVERY,
        setting="issuer",
    )
    if not isinstance(value, str) or len(value) > 2000:
        raise refusal
    try:
        parts = fetcher.check(value)
    except FetchRefused:
        raise refusal from None
    issuer_host = urlsplit(settings.issuer).hostname
    if parts.hostname != issuer_host and parts.hostname not in KIND_HOSTS[settings.kind]:
        raise DiscoveryRefusal(
            f"{settings.kind.label}'s discovery document points {name} at another host.",
            step=ProviderStep.DISCOVERY,
            setting="issuer",
        )
    return value


def metadata_from(
    document: Mapping[str, Any], *, settings: ProviderSettings, fetcher: BoundedFetcher
) -> ProviderMetadata:
    label = settings.kind.label
    if document.get("issuer") != settings.issuer:
        raise DiscoveryRefusal(
            f"{label}'s discovery document names another issuer.", step=ProviderStep.DISCOVERY, setting="issuer"
        )
    methods = document.get("code_challenge_methods_supported")
    listed = isinstance(methods, list)
    if (listed and "S256" not in cast("list[object]", methods)) or (settings.kind is ProviderKind.OIDC and not listed):
        raise DiscoveryRefusal(f"{label} does not offer PKCE with S256.", step=ProviderStep.DISCOVERY, setting="issuer")
    algorithms = document.get("id_token_signing_alg_values_supported")
    if isinstance(algorithms, list) and not set(ALGORITHMS) & set(cast("list[object]", algorithms)):
        raise DiscoveryRefusal(
            f"{label} signs ID tokens with no algorithm baton accepts (RS256, PS256, ES256).",
            step=ProviderStep.DISCOVERY,
            setting="issuer",
        )
    auth_methods = document.get("token_endpoint_auth_methods_supported")
    if not isinstance(auth_methods, list) or "client_secret_basic" in cast("list[object]", auth_methods):
        client_auth = "client_secret_basic"
    elif "client_secret_post" in cast("list[object]", auth_methods):
        client_auth = "client_secret_post"
    else:
        raise DiscoveryRefusal(
            f"{label} takes no client secret at its token endpoint.",
            step=ProviderStep.DISCOVERY,
            setting="client_secret",
        )
    return ProviderMetadata(
        issuer=settings.issuer,
        authorization_endpoint=_endpoint(document, "authorization_endpoint", settings=settings, fetcher=fetcher),
        token_endpoint=_endpoint(document, "token_endpoint", settings=settings, fetcher=fetcher),
        jwks_uri=_endpoint(document, "jwks_uri", settings=settings, fetcher=fetcher),
        client_auth=client_auth,
        iss_parameter=document.get("authorization_response_iss_parameter_supported") is True,
    )


async def discover(settings: ProviderSettings, *, fetcher: BoundedFetcher, outbound: Outbound) -> ProviderMetadata:
    label = settings.kind.label
    try:
        fetched = await outbound.fetch(
            lambda: fetcher.request("GET", discovery_url(settings.issuer), headers={"Accept": "application/json"}),
            idempotent=True,
        )
    except FetchRefused:
        raise DiscoveryRefusal(
            f"baton could not read {label}'s discovery document.", step=ProviderStep.DISCOVERY, setting="issuer"
        ) from None
    document = fetched.json_object() if fetched.status == 200 else None
    if document is None:
        raise DiscoveryRefusal(
            f"{label}'s discovery document could not be read.", step=ProviderStep.DISCOVERY, setting="issuer"
        )
    return metadata_from(document, settings=settings, fetcher=fetcher)


def provider_validator(
    metadata: ProviderMetadata, settings: ProviderSettings, *, fetcher: BoundedFetcher, outbound: Outbound
) -> JWKSTokenValidator:
    """The provider's own validator: its key set only, fetched through the bounded fetcher under its breaker."""

    async def keys(uri: str, *, timeout: float, max_bytes: int) -> bytes:  # noqa: ASYNC109 - pyfly's AsyncJWKSFetcher protocol
        return await outbound.call(
            lambda: fetcher.get_bytes(uri, timeout=timeout, max_bytes=max_bytes), idempotent=True
        )

    return JWKSTokenValidator(
        metadata.jwks_uri,
        issuer=metadata.issuer,
        audiences=[settings.client_id],
        algorithms=ALGORITHMS,
        leeway=LEEWAY_SECONDS,
        jwks_timeout=TIMEOUT_SECONDS,
        jwks_cache_seconds=JWKS_CACHE_SECONDS,
        jwks_min_refresh_seconds=JWKS_MIN_REFRESH_SECONDS,
        jwks_max_bytes=MAX_BYTES,
        jwks_max_keys=MAX_KEYS,
        async_jwks_fetcher=keys,
    )


def authorization_url(
    metadata: ProviderMetadata,
    settings: ProviderSettings,
    *,
    redirect_uri: str,
    state: str,
    nonce: str,
    code_challenge: str,
    login_hint: str | None = None,
    fresh: bool = False,
) -> str:
    """The authorization request of decisions 2 and 11: code flow, PKCE S256, ``state`` and ``nonce``; Google
    always ``hd``; Entra ``domain_hint`` with a ``login_hint``; a fresh sign-in (step-up, test) ``max_age=0`` with
    ``prompt=login``, or ``prompt=select_account`` for Google, which has no ``prompt=login``."""
    parameters = {
        "response_type": "code",
        "client_id": settings.client_id,
        "redirect_uri": redirect_uri,
        "scope": SCOPES,
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    if settings.kind is ProviderKind.GOOGLE_WORKSPACE and settings.workspace_domain is not None:
        parameters["hd"] = settings.workspace_domain
    if login_hint is not None and 3 <= len(login_hint) <= MAX_LOGIN_HINT and login_hint.count("@") == 1:
        parameters["login_hint"] = login_hint
        if settings.kind is ProviderKind.ENTRA_ID:
            parameters["domain_hint"] = login_hint.rsplit("@", 1)[1]
    if fresh:
        parameters["max_age"] = "0"
        parameters["prompt"] = "select_account" if settings.kind is ProviderKind.GOOGLE_WORKSPACE else "login"
    separator = "&" if urlsplit(metadata.authorization_endpoint).query else "?"
    return f"{metadata.authorization_endpoint}{separator}{urlencode(parameters)}"


async def exchange(
    metadata: ProviderMetadata,
    settings: ProviderSettings,
    *,
    client_secret: str,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    fetcher: BoundedFetcher,
    outbound: Outbound,
) -> str:
    """Redeem the code (never retried) and answer the raw ID token; the caller verifies it."""
    label = settings.kind.label
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": code_verifier,
    }
    auth: tuple[str, str] | None = None
    if metadata.client_auth == "client_secret_basic":
        auth = (settings.client_id, client_secret)
    else:
        form = {**form, "client_id": settings.client_id, "client_secret": client_secret}
    try:
        fetched = await outbound.fetch(
            lambda: fetcher.request(
                "POST", metadata.token_endpoint, headers={"Accept": "application/json"}, data=form, auth=auth
            ),
            idempotent=False,
        )
    except FetchRefused:
        raise DiscoveryRefusal(
            f"baton could not reach {label}'s token endpoint.", step=ProviderStep.TOKEN, setting="issuer"
        ) from None
    answer = fetched.json_object()
    if fetched.status in (400, 401):
        code_sent = provider_code(answer.get("error")) if answer is not None else None
        setting = (
            "client_secret" if code_sent in ("invalid_client", "unauthorized_client") or fetched.status == 401 else None
        )
        raise DiscoveryRefusal(
            f"{label} refused the client secret. Check the client secret in the provider's app registration."
            if setting == "client_secret"
            else f"{label} refused the sign-in at its token endpoint.",
            step=ProviderStep.TOKEN,
            setting=setting,
            provider_code=code_sent,
        )
    id_token = answer.get("id_token") if fetched.status == 200 and answer is not None else None
    if not isinstance(id_token, str):
        raise DiscoveryRefusal(f"{label}'s token endpoint answered no ID token.", step=ProviderStep.TOKEN)
    return id_token


async def verified_claims(
    validator: JWKSTokenValidator, id_token: str, *, settings: ProviderSettings
) -> dict[str, Any]:
    """The ID token's claims once its signature, ``iss``, ``aud`` and ``exp`` hold; the domain checks the rest."""
    try:
        return await validator.validate_async(id_token, timeout=TIMEOUT_SECONDS)
    except SecurityException as refused:
        reason = _validation_reason(refused.__cause__)
        raise DiscoveryRefusal(
            f"{settings.kind.label}'s ID token could not be verified with its keys."
            if reason is RefusalReason.SIGNATURE
            else f"{settings.kind.label}'s ID token is not for this sign-in ({reason.value}).",
            step=ProviderStep.KEYS,
            reason=reason,
        ) from None


def _validation_reason(cause: BaseException | None) -> RefusalReason:
    """The reason word of a signed token the validator refused for its ``iss``, ``aud``, ``exp`` or ``iat`` and
    ``nbf``; any other failure (algorithm, key, signature, size) is ``signature``. Only the exception's class is
    read, never its text."""
    if isinstance(cause, jwt.InvalidIssuerError):
        return RefusalReason.ISSUER
    if isinstance(cause, jwt.InvalidAudienceError):
        return RefusalReason.AUDIENCE
    if isinstance(cause, jwt.ExpiredSignatureError):
        return RefusalReason.EXPIRED
    if isinstance(cause, jwt.ImmatureSignatureError | jwt.InvalidIssuedAtError):
        return RefusalReason.NOT_YET_VALID
    if isinstance(cause, jwt.MissingRequiredClaimError) and cause.claim == "exp":
        return RefusalReason.EXPIRED
    return RefusalReason.SIGNATURE


def login_hint_domain(login_hint: str | None) -> str | None:
    """What logs keep of a ``login_hint``: its domain only, never the address (personal data)."""
    if login_hint is None or login_hint.count("@") != 1:
        return None
    return sanitize_inline(login_hint.rsplit("@", 1)[1], 253)
