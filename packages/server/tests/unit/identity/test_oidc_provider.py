"""The console's OIDC client (C-BE-03, C-BE-08): discovery, the authorization request, and ID token verification
with the settings the server uses, against a key set held in the test."""

from __future__ import annotations

import datetime as dt
import json
import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from pyfly.kernel import SecurityException
from pyfly.security.oauth2 import ClientRegistration

from baton_server.identity.adapters.oidc.provider import (
    authorization_url,
    checked_endpoint,
    id_token_claims,
    id_token_validator,
    registration_from,
)
from baton_server.identity.domain.console import LoginAttempt, check_id_token
from baton_server.shared.kernel.errors import Unauthorized
from packages.server.tests.unit.shared.clock import START

ISSUER = "https://id.example.org/realms/baton"
CLIENT = "baton-console"
DISCOVERY = {
    "issuer": ISSUER,
    "authorization_endpoint": f"{ISSUER}/protocol/openid-connect/auth",
    "token_endpoint": f"{ISSUER}/protocol/openid-connect/token",
    "jwks_uri": f"{ISSUER}/protocol/openid-connect/certs",
    "code_challenge_methods_supported": ["plain", "S256"],
}
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _registration(**document: Any) -> ClientRegistration:
    return registration_from(
        {**DISCOVERY, **document},
        issuer=ISSUER,
        client_id=CLIENT,
        secret="test-only",  # noqa: S106 - a test value
        redirect_uri="https://baton/cb",
    )


def _jwks(uri: str, *, timeout: float, max_bytes: int) -> bytes:
    public = json.loads(RSAAlgorithm.to_jwk(KEY.public_key()))
    return json.dumps({"keys": [{**public, "kid": "k1", "alg": "RS256", "use": "sig"}]}).encode()


def _id_token(**changes: Any) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": ISSUER, "sub": "ana", "aud": CLIENT, "azp": CLIENT, "exp": now + 300, "iat": now, "nonce": "n",
        "auth_time": now - 10, "email": "ana@example.org", "email_verified": True, "groups": ["baton-members"],
    }  # fmt: skip
    claims.update(changes)
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, KEY, algorithm="RS256", headers={"kid": "k1"})


def test_the_discovery_document_must_name_the_configured_issuer() -> None:
    with pytest.raises(ValueError, match="another issuer"):
        _registration(issuer="https://evil.example/realms/baton")


def test_the_provider_must_support_pkce_s256() -> None:
    with pytest.raises(ValueError, match="S256"):
        _registration(code_challenge_methods_supported=["plain"])


@pytest.mark.parametrize(
    "uri", ["http://id.example.org/token", "https://user:pw@id.example.org/token", "https://id.example.org/t#x", ""]
)
def test_endpoints_need_https_without_credentials(uri: str) -> None:
    with pytest.raises(ValueError, match="token_endpoint"):
        checked_endpoint(uri, "token_endpoint")


def test_a_loopback_provider_may_use_http_in_development() -> None:
    assert checked_endpoint("http://127.0.0.1:8180/token", "token") == "http://127.0.0.1:8180/token"


def test_the_authorization_request_carries_pkce_state_and_nonce() -> None:
    """AC-76 (in part: Keycloak and firefly id console sessions): Sign-in uses the code flow with PKCE."""
    attempt = LoginAttempt.start(return_to="/board", now=START)
    url = authorization_url(_registration(), attempt, redirect_uri="https://baton/cb")
    assert url.startswith(DISCOVERY["authorization_endpoint"] + "?")
    assert f"state={attempt.state}" in url
    assert f"nonce={attempt.nonce}" in url
    assert f"code_challenge={attempt.code_challenge}" in url
    assert "code_challenge_method=S256" in url
    assert "max_age" not in url
    assert "prompt" not in url
    assert attempt.code_verifier not in url


def test_a_step_up_request_asks_the_provider_for_a_fresh_login() -> None:
    attempt = LoginAttempt.start(return_to="/", now=START, max_age_seconds=0)
    url = authorization_url(_registration(), attempt, redirect_uri="https://baton/cb")
    assert "max_age=0" in url
    assert "prompt=login" in url


def test_a_signed_id_token_maps_to_its_claims() -> None:
    validator = id_token_validator(_registration(), fetcher=_jwks)
    claims = id_token_claims(validator.validate(_id_token()))
    assert (claims.issuer, claims.subject, claims.audience, claims.email_verified) == (ISSUER, "ana", (CLIENT,), True)
    assert claims.groups == ("baton-members",)
    assert claims.auth_time is not None
    assert claims.auth_time.tzinfo is dt.UTC


def test_a_keycloak_id_token_passes_every_check_of_the_deployment_provider() -> None:
    """The callback's whole path for the token Keycloak issues the console: signature, claim mapping, then the checks
    against database time, which need ``iat`` and read ``nbf`` (D309)."""
    now = int(time.time())
    token = _id_token(
        typ="ID", sid="5b7d0c1e", acr="1", at_hash="x2Yz", session_state="5b7d0c1e", preferred_username="ana",
        given_name="Ana", family_name="Ruiz", name="Ana Ruiz", iat=now - 2, auth_time=now - 3, nbf=None,
    )  # fmt: skip
    claims = id_token_claims(id_token_validator(_registration(), fetcher=_jwks).validate(token))
    database_now = dt.datetime.fromtimestamp(now, dt.UTC)
    check_id_token(claims, issuer=ISSUER, client_id=CLIENT, nonce="n", now=database_now)
    assert claims.issued_at == dt.datetime.fromtimestamp(now - 2, dt.UTC)
    assert claims.not_before is None


def test_the_claims_carry_iat_and_nbf_for_the_database_time_checks() -> None:
    now = int(time.time())
    claims = id_token_claims(id_token_validator(_registration(), fetcher=_jwks).validate(_id_token(nbf=now - 5)))
    assert claims.not_before == dt.datetime.fromtimestamp(now - 5, dt.UTC)
    assert claims.issued_at is not None


@pytest.mark.parametrize(
    "changes",
    [{"aud": "another-client"}, {"iss": "https://evil.example"}, {"exp": int(time.time()) - 120}, {"exp": None}],
)
def test_an_id_token_for_another_client_issuer_or_time_is_refused(changes: dict[str, Any]) -> None:
    validator = id_token_validator(_registration(), fetcher=_jwks)
    with pytest.raises(SecurityException):
        validator.validate(_id_token(**changes))


def test_a_symmetric_or_unsigned_token_is_refused() -> None:
    validator = id_token_validator(_registration(), fetcher=_jwks)
    forged = jwt.encode({"iss": ISSUER, "sub": "ana", "aud": CLIENT, "exp": int(time.time()) + 60}, "s" * 32,
                        algorithm="HS256", headers={"kid": "k1"})  # fmt: skip
    with pytest.raises(SecurityException):
        validator.validate(forged)


def test_email_counts_as_verified_only_when_the_claim_is_true() -> None:
    validator = id_token_validator(_registration(), fetcher=_jwks)
    assert not id_token_claims(validator.validate(_id_token(email_verified="true"))).email_verified


def test_claims_without_a_subject_are_refused() -> None:
    with pytest.raises(Unauthorized):
        id_token_claims({"iss": ISSUER, "exp": int(time.time()) + 60})
