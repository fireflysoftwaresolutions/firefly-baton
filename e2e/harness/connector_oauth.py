"""A chat host's connector sign-in at ``/mcp``, as claude.ai and ChatGPT do it (contracts/mcp-auth.md).

A vendor that is given only the connector's address learns everything else from baton and its authorization server:

1. ``/mcp`` without a token answers 401 with a challenge whose ``resource_metadata`` names the protected resource
   metadata (RFC 9728), which names the resource and its authorization server, the suite's ``baton`` realm.
2. The authorization server's metadata (RFC 8414) names its registration, authorization and token endpoints.
3. The vendor registers a client of its own (RFC 7591, anonymous), with its own redirect and name. The realm's Trusted
   Hosts policy accepts a registration only from a vendor's own servers: the suite's address is trusted for the
   moment of the registration (``Keycloak.trusting_sender``), as a vendor's egress address is.
4. The person signs in in a browser: the realm sends the sign-in to baton's broker, which signs the person in at the
   deployment's provider exactly as the console does, and Keycloak shows its consent screen for the registered client.
5. The browser arrives at the vendor's redirect with a code; the vendor exchanges it with its PKCE verifier (S256)
   and the resource it asked for, and calls ``/mcp`` with the access token.

Nothing here is a stand-in: the registration, the sign-in, the consent and the code exchange are the real Keycloak's
and the real broker's, and baton checks the token as it checks a vendor's.
"""

from __future__ import annotations

import base64
import itertools
import secrets
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from e2e.harness.keycloak import Keycloak, Person, browser, pkce_pair, sign_in
from e2e.harness.mcp_client import McpReference, ProtocolVersion, challenge, connect

# Every scope a connector asks for by default: the person consents once (contracts/mcp-auth.md, "Scopes").
CONNECTOR_SCOPES = (
    "baton.read",
    "baton.claims",
    "baton.work",
    "baton.ledger",
    "baton.handoffs",
    "baton.inbox",
    "offline_access",
)


@dataclass(frozen=True)
class ChatHost:
    """A vendor's chat host as it registers at the authorization server: its name and its own redirect."""

    key: str  # baton's connector host for it: the agent is ``mcp:<key>``
    client_name: str
    redirect_uri: str


CLAUDE_AI = ChatHost("claude-ai", "Claude", "https://claude.ai/api/mcp/auth_callback")
CHATGPT = ChatHost("chatgpt", "ChatGPT", "https://chatgpt.com/connector_platform_oauth_redirect")


@dataclass(frozen=True)
class AuthorizationServer:
    issuer: str
    registration_endpoint: str
    authorization_endpoint: str
    token_endpoint: str


@dataclass(frozen=True)
class Discovery:
    """What the vendor learned from the connector's address alone."""

    resource: str
    scopes_supported: tuple[str, ...]
    server: AuthorizationServer


@dataclass(frozen=True)
class ConnectorGrant:
    """The tokens a vendor holds for one person after the connector's sign-in."""

    host: ChatHost
    client_id: str
    resource: str
    access_token: str
    refresh_token: str | None
    scope: str


def discover(mcp_url: str) -> Discovery:
    """Steps 1 and 2: the challenge of ``/mcp``, the protected resource metadata, the authorization server's."""
    answered = challenge(mcp_url)
    if answered.status != 401 or "resource_metadata" not in answered.parameters:
        raise AssertionError(f"{mcp_url} without a token answered {answered.status} {answered.parameters}")
    metadata = httpx.get(answered.parameters["resource_metadata"], timeout=15).raise_for_status().json()
    (issuer,) = metadata["authorization_servers"]
    found = _authorization_server_metadata(issuer)
    server = AuthorizationServer(
        issuer=str(found["issuer"]),
        registration_endpoint=str(found["registration_endpoint"]),
        authorization_endpoint=str(found["authorization_endpoint"]),
        token_endpoint=str(found["token_endpoint"]),
    )
    return Discovery(str(metadata["resource"]), tuple(metadata.get("scopes_supported", ())), server)


def _authorization_server_metadata(issuer: str) -> dict[str, Any]:
    """RFC 8414 under the issuer (Keycloak serves it in the realm), then OpenID discovery, as vendors fall back."""
    for suffix in ("/.well-known/oauth-authorization-server", "/.well-known/openid-configuration"):
        answer = httpx.get(issuer.rstrip("/") + suffix, timeout=15)
        if answer.status_code == 200:
            document: dict[str, Any] = answer.json()
            return document
    raise AssertionError(f"{issuer} serves no authorization server metadata")


def register(keycloak: Keycloak, realm: str, discovery: Discovery, host: ChatHost) -> str:
    """Step 3: the vendor's anonymous registration from its own (trusted) address; the client id it was given."""
    metadata = {
        "client_name": host.client_name,
        "redirect_uris": [host.redirect_uri],
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "scope": " ".join(CONNECTOR_SCOPES),
    }
    with keycloak.trusting_sender(realm):
        answer = httpx.post(discovery.server.registration_endpoint, json=metadata, timeout=30)
    if answer.status_code != 201:
        raise AssertionError(f"the registration of {host.client_name} answered {answer.status_code}: {answer.text}")
    return str(answer.json()["client_id"])


def authorize(
    discovery: Discovery, host: ChatHost, client_id: str, person: Person, scopes: Sequence[str] = CONNECTOR_SCOPES
) -> ConnectorGrant:
    """Steps 4 and 5: the person's sign-in and consent in a browser of their own, then the vendor's code exchange;
    ``scopes`` narrows what the connector asks for."""
    verifier, code_challenge = pkce_pair()
    state = secrets.token_urlsafe(16)
    query = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": host.redirect_uri,
        "scope": " ".join(scopes),
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "resource": discovery.resource,
        "login_hint": person.email,
    }
    # The person's own browser, at an address of its own: the server limits sign-in starts per address, as the
    # suite's server trusts loopback to name it (``X-Forwarded-For``).
    with browser(headers={"X-Forwarded-For": next_browser_address()}) as client:
        url = f"{discovery.server.authorization_endpoint}?{urlencode(query)}"
        arrival = sign_in(client, url, person, stop_at=host.redirect_uri)
    location = arrival.headers.get("location", "")
    if not location.startswith(host.redirect_uri):
        raise AssertionError(f"the sign-in stopped at {arrival.url} ({arrival.status_code}), not at the vendor")
    answer = parse_qs(urlsplit(location).query)
    if answer.get("state") != [state] or "code" not in answer:
        raise AssertionError(f"the vendor's redirect carried no code for its state: {sorted(answer)}")
    exchange = httpx.post(
        discovery.server.token_endpoint,
        data={
            "grant_type": "authorization_code",
            "code": answer["code"][0],
            "redirect_uri": host.redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier,
            "resource": discovery.resource,
        },
        timeout=30,
    )
    if exchange.status_code != 200:
        raise AssertionError(f"the code exchange answered {exchange.status_code}: {exchange.text}")
    tokens = exchange.json()
    return ConnectorGrant(
        host,
        client_id,
        discovery.resource,
        str(tokens["access_token"]),
        tokens.get("refresh_token"),
        str(tokens.get("scope", "")),
    )


_ADDRESSES = itertools.count()


def next_browser_address() -> str:
    """A browser address no other sign-in of the run has used (a documentation range, RFC 5737)."""
    number = next(_ADDRESSES)
    return f"198.51.{100 + number // 254 % 100}.{1 + number % 254}"


def connect_chat_host(
    mcp_url: str,
    keycloak: Keycloak,
    realm: str,
    host: ChatHost,
    person: Person,
    scopes: Sequence[str] = CONNECTOR_SCOPES,
) -> ConnectorGrant:
    """The whole connector sign-in of ``person`` at ``host``, from the connector's address alone."""
    discovery = discover(mcp_url)
    client_id = register(keycloak, realm, discovery, host)
    return authorize(discovery, host, client_id, person, scopes)


@asynccontextmanager
async def chat_session(
    mcp_url: str, grant: ConnectorGrant, version: ProtocolVersion = "2025-11-25"
) -> AsyncIterator[McpReference]:
    """The vendor's MCP session with the access token it holds, under the name it calls itself."""
    async with connect(mcp_url, version=version, token=grant.access_token, client_name=grant.host.client_name) as mcp:
        yield mcp


def broker_signing_key() -> str:
    """A P-256 private key in unpadded base64url PKCS#8 DER, as ``baton.broker.signing-keys`` takes it."""
    # The broker's signing keys are P-256 by contract (ES256, ADR 0053).
    # nosemgrep: python.cryptography.security.insufficient-ec-key-size.insufficient-ec-key-size
    der = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    return base64.urlsafe_b64encode(der).rstrip(b"=").decode("ascii")
