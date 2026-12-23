"""The MCP resource server's discovery and key set through the ``mcp-authorization-server`` outbound wrapper (ADR
0037 decision 6, R52.4): no thread, no redirect, the issuer's own discovery document, and the breaker refusing tokens
while the authorization server is down."""

from __future__ import annotations

import base64
import datetime as dt
import json
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from jwt.algorithms import RSAAlgorithm
from pydantic import SecretStr

from baton_server.configuration import BatonProperties
from baton_server.identity.adapters.oidc.keycloak import KeycloakProperties
from baton_server.identity.adapters.oidc.outbound import Dependency, Outbound
from baton_server.integration.mcp.oauth.settings import McpOAuthProperties
from baton_server.integration.mcp.oauth.tokens import ConnectorJwtAuthentication, TokenRefusedError

ISSUER = "https://id.example/realms/baton"
JWKS_URI = ISSUER + "/protocol/openid-connect/certs"
RESOURCE = "https://baton.example/mcp"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_BROKER_DER = ec.generate_private_key(ec.SECP256R1()).private_bytes(
    serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
)
BROKER = {
    "client_secret": "b" * 40,
    "redirect_uri": ISSUER + "/broker/baton/endpoint",
    "signing_keys": "k1=" + base64.urlsafe_b64encode(_BROKER_DER).rstrip(b"=").decode("ascii"),
    "active_signing_key": "k1",
}
"""Connectors need baton's broker before the server starts (ADR 0049 decision 13)."""
KEYCLOAK = KeycloakProperties(
    base_url="https://id.example", realm="baton", client_id="baton-resource", client_secret=SecretStr("s" * 32)
)


class AuthorizationServer:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.discovery: dict[str, Any] = {"issuer": ISSUER, "jwks_uri": JWKS_URI}
        self.down = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            return httpx.Response(503)
        if request.url.path.endswith("/.well-known/openid-configuration"):
            return httpx.Response(200, json=self.discovery)
        public = json.loads(RSAAlgorithm.to_jwk(KEY.public_key()))
        return httpx.Response(200, json={"keys": [{**public, "kid": "k1", "alg": "RS256", "use": "sig"}]})


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> AuthorizationServer:
    found = AuthorizationServer()
    real = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **options: real(transport=httpx.MockTransport(found.handle), **options)
    )
    return found


async def no_wait(seconds: float) -> None:
    return None


def verifier() -> ConnectorJwtAuthentication:
    item = ConnectorJwtAuthentication(
        BatonProperties.model_validate({"profile": "test", "public_url": "https://baton.example", "broker": BROKER}),
        McpOAuthProperties(enabled=True, issuer=ISSUER),
        KEYCLOAK,
        None,  # type: ignore[arg-type] - verify() never reaches the connector authenticator
    )
    item._outbound = Outbound(Dependency.MCP_AUTHORIZATION_SERVER, sleep=no_wait)
    return item


def access_token(**changes: Any) -> str:
    now = int(dt.datetime.now(dt.UTC).timestamp())
    claims = {
        "iss": ISSUER, "aud": [RESOURCE], "typ": "Bearer", "azp": "baton-claude-code", "sub": "u-1",
        "baton_member": "mbr_01jfb0q4z6x8n2m4k6h8g0f2d4",
        "auth_time": now - 60, "iat": now, "exp": now + 600, "scope": "baton.read", **changes,
    }  # fmt: skip
    return jwt.encode(claims, KEY, algorithm="RS256", headers={"kid": "k1"})


async def test_discovery_and_the_key_set_go_through_the_wrapper_without_redirects_or_proxies(
    server: AuthorizationServer,
) -> None:
    sign_in = await verifier().verify(access_token())
    assert (sign_in.issuer, sign_in.client_id) == (ISSUER, "baton-claude-code")
    assert [request.url.path for request in server.requests] == [
        "/realms/baton/.well-known/openid-configuration",
        "/realms/baton/protocol/openid-connect/certs",
    ]
    assert all(request.headers["accept-encoding"] == "identity" for request in server.requests)


async def test_a_discovery_document_naming_another_issuer_refuses_every_token(server: AuthorizationServer) -> None:
    server.discovery = {"issuer": "https://attacker.example", "jwks_uri": "https://attacker.example/keys"}
    with pytest.raises(TokenRefusedError, match="unreachable"):
        await verifier().verify(access_token())
    assert all(request.url.host == "id.example" for request in server.requests)


async def test_a_key_set_on_plain_http_is_refused(server: AuthorizationServer) -> None:
    server.discovery = {"issuer": ISSUER, "jwks_uri": "http://id.example/keys"}
    with pytest.raises(TokenRefusedError):
        await verifier().verify(access_token())


async def test_a_down_authorization_server_is_retried_then_refuses_the_token(server: AuthorizationServer) -> None:
    server.down = True
    with pytest.raises(TokenRefusedError, match="unreachable"):
        await verifier().verify(access_token())
    assert len(server.requests) == 4, "one call and at most 3 retries of the discovery GET"
