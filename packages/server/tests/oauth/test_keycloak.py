"""The baton realm in a real Keycloak, and baton's /mcp as its protected resource (contracts/mcp-auth.md "Tests";
C-SE-01, C-SE-02, C-SE-04, C-SE-05, C-SE-06, C-SE-07; AB-20, AB-22, AB-23, AB-24, AB-54)."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
import secrets
import uuid
from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from pyfly.context import ApplicationContext

from baton_protocol.ids import encode
from baton_server.identity.application.handlers import RevokeDeviceHandler
from baton_server.identity.application.messages import RevokeDevice
from baton_server.identity.application.registered_clients import RegisteredClientCleanup
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import Principal, PrincipalKind, Scope, Surface
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from e2e.harness.keycloak import Person, browser, decode_jwt_claims, follow_until, pkce_pair, sign_in
from packages.server.tests.integration.conftest import BatonDatabase, Organization
from packages.server.tests.oauth.conftest import REALM, RealmUnderTest, connector_devices, sign_in_address

MODULE_LOOP = pytest.mark.asyncio(loop_scope="module")
CHATGPT_REDIRECT = "https://chatgpt.com/connector_platform_oauth_redirect"
CLAUDE_CODE_REDIRECT = "http://localhost:33418/callback"
CLAUDE_REDIRECT = "https://claude.ai/api/mcp/auth_callback"
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "oauth-suite", "version": "1"},
    },
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _connector_metadata(redirect: str, **changes: Any) -> dict[str, Any]:
    return {
        "client_name": "ChatGPT",
        "redirect_uris": [redirect],
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "scope": "baton.read baton.claims offline_access",
        **changes,
    }


# Every sign-in passes through the server, which serves on this module's event loop: a test runs the browser in a
# thread (``asyncio.to_thread``), so the loop keeps serving while it waits.


async def _sign_in_redirect(
    keycloak: RealmUnderTest, person: Person, query: dict[str, str], stop_at: str
) -> httpx.Response:
    """The realm's answer to ``query`` after the federated sign-in: the redirect to ``stop_at``, or where it stopped."""
    return await asyncio.to_thread(_browse, keycloak, person, query, stop_at)


def _browse(keycloak: RealmUnderTest, person: Person, query: dict[str, str], stop_at: str) -> httpx.Response:
    with browser(headers={"X-Forwarded-For": sign_in_address()}) as client:
        return sign_in(
            client, f"{keycloak.issuer}/protocol/openid-connect/auth?{urlencode(query)}", person, stop_at=stop_at
        )


async def _claude_code_tokens(keycloak: RealmUnderTest, person: Person) -> dict[str, Any]:
    return await asyncio.to_thread(_claude_code_sign_in, keycloak, person)


def _claude_code_sign_in(keycloak: RealmUnderTest, person: Person) -> dict[str, Any]:
    tokens = keycloak.server.authorization_code(
        REALM,
        client_id="baton-claude-code",
        redirect_uri=CLAUDE_CODE_REDIRECT,
        person=person,
        scope="openid baton.read baton.claims",
        forwarded_for=sign_in_address(),
    )
    return {"access_token": tokens.access_token, "claims": tokens.claims()}


def _admin_client_token(keycloak: RealmUnderTest) -> str:
    """A real token of the same realm and issuer, for baton's own admin client, which never gets the MCP audience."""
    granted = httpx.post(
        f"{keycloak.issuer}/protocol/openid-connect/token",
        data={"grant_type": "client_credentials"},
        auth=("baton-resource", keycloak.resource_secret),
        timeout=30,
    ).raise_for_status()
    return str(granted.json()["access_token"])


# -- the realm -------------------------------------------------------------------------------------------------------


def test_the_realm_imports_with_its_placeholders_filled(keycloak: RealmUnderTest) -> None:
    discovery = httpx.get(f"{keycloak.issuer}/.well-known/openid-configuration", timeout=30).raise_for_status().json()
    with keycloak.admin() as admin:
        provider = admin.get(f"/{REALM}/identity-provider/instances/baton").raise_for_status().json()
        scopes = admin.get(f"/{REALM}/client-scopes").raise_for_status().json()
        consoles = admin.get(f"/{REALM}/clients", params={"clientId": "baton-console"}).raise_for_status().json()

    mappers = next(scope for scope in scopes if scope["name"] == "baton-mcp")["protocolMappers"]
    audience = next(mapper for mapper in mappers if mapper["protocolMapper"] == "oidc-audience-mapper")["config"]
    config = provider["config"]
    assert discovery["issuer"] == keycloak.issuer
    assert "S256" in discovery["code_challenge_methods_supported"]
    assert audience["included.custom.audience"] == keycloak.resource
    # The browser and the ID token's issuer use the public URL; Keycloak's own calls take the first set name of
    # ${BATON_BACK_CHANNEL_URL,BATON_PUBLIC_URL}.
    assert (config["issuer"], config["authorizationUrl"]) == (
        f"{keycloak.public_url}/auth/broker",
        f"{keycloak.public_url}/auth/broker/authorize",
    )
    assert (config["tokenUrl"], config["jwksUrl"]) == (
        f"{keycloak.back_channel}/auth/broker/token",
        f"{keycloak.back_channel}/auth/broker/jwks",
    )
    assert consoles == []


def test_the_realm_sends_every_sign_in_to_batons_broker_with_pkce_and_the_login_hint(keycloak: RealmUnderTest) -> None:
    _, challenge = pkce_pair()
    query = {
        "response_type": "code",
        "client_id": "baton-claude-code",
        "redirect_uri": CLAUDE_CODE_REDIRECT,
        "scope": "openid baton.read",
        "state": "s1",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "login_hint": "ana@acme.test",
    }
    with browser(headers={"X-Forwarded-For": sign_in_address()}) as client:
        first = client.get(f"{keycloak.issuer}/protocol/openid-connect/auth?{urlencode(query)}")
        hop = follow_until(client, first, stop_at=f"{keycloak.public_url}/auth/broker/authorize")

    assert "kc-form-login" not in first.text  # no username and password form of its own
    target = urlsplit(urljoin(str(hop.url), hop.headers["location"]))
    sent = parse_qs(target.query)
    assert (sent["client_id"], sent["redirect_uri"]) == (["baton-broker"], [f"{keycloak.issuer}/broker/baton/endpoint"])
    assert (sent["code_challenge_method"], sent["login_hint"]) == (["S256"], ["ana@acme.test"])


@MODULE_LOOP
async def test_a_code_flow_without_pkce_or_with_the_wrong_verifier_gets_no_tokens(
    keycloak: RealmUnderTest, ana_account: Person
) -> None:
    plain = {
        "response_type": "code",
        "client_id": "baton-claude-code",
        "redirect_uri": CLAUDE_CODE_REDIRECT,
        "scope": "openid baton.read",
    }

    without = await _sign_in_redirect(keycloak, ana_account, {**plain, "state": "s1"}, CLAUDE_CODE_REDIRECT)
    _, challenge = pkce_pair()
    with_pkce = await _sign_in_redirect(
        keycloak,
        ana_account,
        {**plain, "state": "s2", "code_challenge": challenge, "code_challenge_method": "S256"},
        CLAUDE_CODE_REDIRECT,
    )
    code = parse_qs(urlsplit(with_pkce.headers["location"]).query)["code"][0]
    async with httpx.AsyncClient(timeout=30) as client:
        exchange = await client.post(
            f"{keycloak.issuer}/protocol/openid-connect/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": CLAUDE_CODE_REDIRECT,
                "client_id": "baton-claude-code",
                "code_verifier": secrets.token_urlsafe(64),
            },
        )

    refused = parse_qs(urlsplit(without.headers.get("location", "")).query)
    assert "code" not in refused
    assert refused.get("error") == ["invalid_request"]
    assert exchange.status_code == 400
    assert "access_token" not in exchange.json()


def test_dynamic_registration_needs_a_trusted_sender_and_a_vendor_redirect(keycloak: RealmUnderTest) -> None:
    untrusted = keycloak.register(_connector_metadata(CHATGPT_REDIRECT))
    keycloak.trust_sender(True)
    try:
        accepted = keycloak.register(_connector_metadata(CHATGPT_REDIRECT))
        claude = keycloak.register(_connector_metadata("https://claude.ai/api/mcp/auth_callback", client_name="Claude"))
        attacker = keycloak.register(_connector_metadata("https://attacker.test/cb"))
        lookalike = keycloak.register(_connector_metadata("https://chatgpt.com.attacker.test/cb"))
    finally:
        keycloak.trust_sender(False)

    assert untrusted.status_code == 403
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["redirect_uris"] == [CHATGPT_REDIRECT]
    assert claude.status_code == 201, claude.text
    assert attacker.status_code == 403
    assert lookalike.status_code == 403


def test_a_registered_client_cannot_move_its_redirects_off_the_vendors_hosts_later(keycloak: RealmUnderTest) -> None:
    """The registration access token updates a client under the anonymous policies too, so a vendor account cannot
    turn its client into one that sends codes elsewhere after baton read its vendor."""
    keycloak.trust_sender(True)
    try:
        registered = keycloak.register(_connector_metadata(CHATGPT_REDIRECT)).raise_for_status().json()
        kept = {key: value for key, value in registered.items() if key not in ("registration_access_token",)}
        moved = httpx.put(
            registered["registration_client_uri"],
            headers={"Authorization": f"Bearer {registered['registration_access_token']}"},
            json={**kept, "redirect_uris": ["https://attacker.test/cb"]},
            timeout=30,
        )
    finally:
        keycloak.trust_sender(False)
    with keycloak.admin() as admin:
        found = admin.get(f"/{REALM}/clients", params={"clientId": registered["client_id"]}).raise_for_status()
    (client,) = found.json()

    assert moved.status_code == 403, moved.text
    assert client["redirectUris"] == [CHATGPT_REDIRECT]


def test_a_registered_client_gets_no_client_credentials_grant_and_no_protocol_mapper(
    keycloak: RealmUnderTest,
) -> None:
    keycloak.trust_sender(True)
    try:
        confidential = keycloak.register(
            _connector_metadata(
                CHATGPT_REDIRECT,
                token_endpoint_auth_method="client_secret_basic",  # noqa: S106 - a method name, not a secret
                grant_types=["authorization_code", "client_credentials"],
            )
        )
        mapper = keycloak.register(
            {
                "clientId": f"mapper-{uuid.uuid4().hex[:8]}",
                "redirectUris": [CHATGPT_REDIRECT],
                "protocolMappers": [
                    {
                        "name": "audience",
                        "protocol": "openid-connect",
                        "protocolMapper": "oidc-audience-mapper",
                        "config": {
                            "included.custom.audience": "https://other.example/api",
                            "access.token.claim": "true",
                        },
                    }
                ],
            },
            flavor="default",
        )
    finally:
        keycloak.trust_sender(False)
    grant: httpx.Response | None = None
    if confidential.status_code == 201:
        registered = confidential.json()
        grant = httpx.post(
            f"{keycloak.issuer}/protocol/openid-connect/token",
            data={"grant_type": "client_credentials"},
            auth=(registered["client_id"], registered.get("client_secret", "")),
            timeout=30,
        )

    assert grant is None or (grant.status_code in (400, 401) and "access_token" not in grant.json()), (
        grant.text if grant is not None else confidential.text
    )
    assert mapper.status_code == 403, mapper.text


@MODULE_LOOP
async def test_the_audience_mapper_puts_the_mcp_resource_in_a_connectors_token(
    keycloak: RealmUnderTest, ana_account: Person, organization: Organization
) -> None:
    claims = (await _claude_code_tokens(keycloak, ana_account))["claims"]

    audiences = claims["aud"] if isinstance(claims["aud"], list) else [claims["aud"]]
    member = encode("mbr", organization.member_id)
    # Keycloak's user is the one the broker's first sign-in created, named by the member id, and the token names
    # the member, never the person's account at the provider or their email.
    assert keycloak.resource in audiences
    assert (claims["azp"], claims["typ"], claims["baton_member"]) == ("baton-claude-code", "Bearer", member)
    assert claims["sub"] == keycloak.server.find_person(REALM, member)
    assert claims["sub"] != ana_account.subject
    assert "email" not in claims
    assert {"baton.read", "baton.claims"} <= set(claims["scope"].split())
    assert isinstance(claims["auth_time"], int)


# -- baton's /mcp ----------------------------------------------------------------------------------------------------


@MODULE_LOOP
async def test_a_realm_token_is_accepted_at_mcp_and_makes_the_members_connector_device(
    keycloak: RealmUnderTest,
    ana_account: Person,
    application: str,
    organization: Organization,
    deployment: BatonDatabase,
) -> None:
    token = (await _claude_code_tokens(keycloak, ana_account))["access_token"]

    async with httpx.AsyncClient(base_url=application, timeout=30) as client:
        answer = await client.post("/mcp", json=INITIALIZE, headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"})

    assert answer.status_code == 200, answer.text
    assert answer.json()["result"]["serverInfo"]["name"]
    assert await connector_devices(deployment, organization)() == [("baton-claude-code", "oauth", "claude-code")]


@MODULE_LOOP
async def test_a_token_without_the_mcp_audience_is_refused_with_the_challenge(
    keycloak: RealmUnderTest, ana_account: Person, application: str, organization: Organization
) -> None:
    other = _admin_client_token(keycloak)
    assert keycloak.resource not in decode_jwt_claims(other).get("aud", [])

    async with httpx.AsyncClient(base_url=application, timeout=30) as client:
        answer = await client.post("/mcp", json=INITIALIZE, headers={**MCP_HEADERS, "Authorization": f"Bearer {other}"})

    assert answer.status_code == 401
    assert answer.headers["www-authenticate"] == (
        f'Bearer resource_metadata="{keycloak.public_url}/.well-known/oauth-protected-resource/mcp", '
        'scope="baton.read baton.claims"'
    )


@MODULE_LOOP
async def test_a_token_of_an_unknown_issuer_is_refused_with_the_challenge(
    keycloak: RealmUnderTest, ana_account: Person, application: str, organization: Organization
) -> None:
    real = (await _claude_code_tokens(keycloak, ana_account))["claims"]
    stranger = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    forged = jwt.encode(
        {
            **real,
            "iss": keycloak.issuer.replace(f"/realms/{REALM}", "/realms/other"),
            "exp": int((dt.datetime.now(dt.UTC) + dt.timedelta(minutes=5)).timestamp()),
        },
        stranger,
        algorithm="RS256",
        headers={
            "kid": jwt.get_unverified_header((await _claude_code_tokens(keycloak, ana_account))["access_token"])["kid"]
        },
    )

    async with httpx.AsyncClient(base_url=application, timeout=30) as client:
        answer = await client.post(
            "/mcp", json=INITIALIZE, headers={**MCP_HEADERS, "Authorization": f"Bearer {forged}"}
        )
        metadata = await client.get("/.well-known/oauth-protected-resource/mcp")

    assert answer.status_code == 401
    assert answer.headers["www-authenticate"].startswith("Bearer resource_metadata=")
    assert metadata.status_code == 200
    assert metadata.json()["authorization_servers"] == [keycloak.issuer]
    assert metadata.json()["resource"] == keycloak.resource


# -- revocation and registration cleanup at Keycloak (C-SE-04, C-SE-06; AB-22, AB-23) ----------------------------------


def _registered_client(keycloak: RealmUnderTest, redirect: str = CHATGPT_REDIRECT) -> str:
    keycloak.trust_sender(True)
    try:
        answer = keycloak.register(_connector_metadata(redirect))
    finally:
        keycloak.trust_sender(False)
    assert answer.status_code == 201, answer.text
    return str(answer.json()["client_id"])


async def _sign_in_with_consent(
    keycloak: RealmUnderTest, person: Person, client_id: str, scope: str, redirect: str = CHATGPT_REDIRECT
) -> dict[str, Any]:
    return await asyncio.to_thread(_consenting_sign_in, keycloak, person, client_id, scope, redirect)


def _consenting_sign_in(
    keycloak: RealmUnderTest, person: Person, client_id: str, scope: str, redirect: str
) -> dict[str, Any]:
    """A connector's sign-in as the person sees it: through the broker to the provider's login form, then the consent
    screen, then the code exchange of a public client with PKCE."""
    verifier, challenge = pkce_pair()
    query = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect,
        "scope": scope,
        "state": "connector",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    with browser(headers={"X-Forwarded-For": sign_in_address()}) as client:
        arrival = sign_in(
            client, f"{keycloak.issuer}/protocol/openid-connect/auth?{urlencode(query)}", person, stop_at=redirect
        )
    assert "location" in arrival.headers, (arrival.status_code, str(arrival.url), _page_text(arrival))
    code = parse_qs(urlsplit(arrival.headers["location"]).query)["code"][0]
    exchange = httpx.post(
        f"{keycloak.issuer}/protocol/openid-connect/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect,
            "client_id": client_id,
            "code_verifier": verifier,
        },
        timeout=30,
    )
    assert exchange.status_code == 200, exchange.text
    return exchange.json()


def _page_text(page: httpx.Response) -> str:
    """A page's visible text, short: where a sign-in stopped."""
    text = re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", page.text, flags=re.S)
    return " ".join(text.split())[:400]


def _refresh(keycloak: RealmUnderTest, client_id: str, refresh_token: str) -> httpx.Response:
    return httpx.post(
        f"{keycloak.issuer}/protocol/openid-connect/token",
        data={"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": client_id},
        timeout=30,
    )


async def _eventually_refused(application: str, access_token: str, *, within: float) -> int:
    """Call /mcp until it answers 401 or ``within`` seconds pass (the principal cache lasts 2 seconds), on the
    server's own event loop; the last status."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + within
    async with httpx.AsyncClient(base_url=application, timeout=30) as client:
        while True:
            answer = await client.post(
                "/mcp", json=INITIALIZE, headers={**MCP_HEADERS, "Authorization": f"Bearer {access_token}"}
            )
            if answer.status_code == 401 or loop.time() >= deadline:
                return answer.status_code
            await asyncio.sleep(0.25)


async def _operations(deployment: BatonDatabase, org: Organization) -> list[dict[str, Any]]:
    async with deployment.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT payload FROM journal_entries WHERE org_id = $1 AND type = 'operation.reported' ORDER BY seq",
            org.id,
        )
    return [json.loads(row["payload"]) if isinstance(row["payload"], str) else dict(row["payload"]) for row in rows]


@MODULE_LOOP
async def test_revoking_a_connector_device_ends_its_offline_refresh_token_at_keycloak(
    keycloak: RealmUnderTest,
    ana_account: Person,
    application: str,
    organization: Organization,
    deployment: BatonDatabase,
    context: ApplicationContext,
) -> None:
    client_id = _registered_client(keycloak, CLAUDE_REDIRECT)
    tokens = await _sign_in_with_consent(
        keycloak, ana_account, client_id, "openid baton.read baton.claims offline_access", CLAUDE_REDIRECT
    )
    refreshed = _refresh(keycloak, client_id, tokens["refresh_token"])
    assert refreshed.status_code == 200, refreshed.text
    access = refreshed.json()["access_token"]
    async with httpx.AsyncClient(base_url=application, timeout=30) as client:
        first = await client.post("/mcp", json=INITIALIZE, headers={**MCP_HEADERS, "Authorization": f"Bearer {access}"})
    assert first.status_code == 200, first.text
    async with deployment.transaction("baton_app", organization.id) as connection:
        device_id = await connection.fetchval(
            "SELECT id FROM devices WHERE org_id = $1 AND mcp_client_id = $2", organization.id, client_id
        )
    assert isinstance(device_id, uuid.UUID)
    owner = Principal(  # the member in her console session: only the person revokes a device
        console_session_id=uuid.uuid4(),
        org_id=organization.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=organization.member_id,
    )

    with bind_transaction_settings(TransactionSettings.for_principal(owner, "req-revoke-connector")):
        await context.get_bean(RevokeDeviceHandler).do_handle(
            RevokeDevice(owner, device_id, "I no longer use this connector")
        )
    after = _refresh(keycloak, client_id, refreshed.json()["refresh_token"])
    at_mcp = await _eventually_refused(application, access, within=5.0)

    assert after.status_code == 400, after.text
    assert after.json()["error"] == "invalid_grant"
    assert at_mcp == 401
    assert {"kind": "connector_sessions_revoked", "target": client_id} in await _operations(deployment, organization)


# ``codex mcp login`` listens on a loopback port of its own; baton-codex registers http://127.0.0.1/* (RFC 8252).
CODEX_REDIRECT = "http://127.0.0.1:1455/auth/callback"


@MODULE_LOOP
async def test_revoking_a_codex_connector_ends_its_refresh_token_though_its_client_asks_no_consent(
    keycloak: RealmUnderTest,
    ana_account: Person,
    application: str,
    organization: Organization,
    deployment: BatonDatabase,
    context: ApplicationContext,
) -> None:
    """baton-codex is pre-registered with consent off, so Keycloak holds no consent of Ana's for it. Revoking its
    connector device must still end the sessions Keycloak keeps for it, the offline one included: its refresh token
    stops working at Keycloak, and its access token at /mcp."""
    tokens = await _sign_in_with_consent(
        keycloak, ana_account, "baton-codex", "openid baton.read offline_access", CODEX_REDIRECT
    )
    refreshed = _refresh(keycloak, "baton-codex", tokens["refresh_token"])
    assert refreshed.status_code == 200, refreshed.text
    access = refreshed.json()["access_token"]
    async with httpx.AsyncClient(base_url=application, timeout=30) as client:
        first = await client.post("/mcp", json=INITIALIZE, headers={**MCP_HEADERS, "Authorization": f"Bearer {access}"})
    assert first.status_code == 200, first.text
    async with deployment.transaction("baton_app", organization.id) as connection:
        device_id = await connection.fetchval(
            "SELECT id FROM devices WHERE org_id = $1 AND mcp_client_id = 'baton-codex'", organization.id
        )
    assert isinstance(device_id, uuid.UUID)
    owner = Principal(  # the member in her console session: only the person revokes a device
        console_session_id=uuid.uuid4(),
        org_id=organization.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=organization.member_id,
    )

    with bind_transaction_settings(TransactionSettings.for_principal(owner, "req-revoke-codex")):
        await context.get_bean(RevokeDeviceHandler).do_handle(RevokeDevice(owner, device_id, "I stopped using Codex"))
    after = _refresh(keycloak, "baton-codex", refreshed.json()["refresh_token"])
    at_mcp = await _eventually_refused(application, access, within=5.0)

    assert (after.status_code, after.json().get("error")) == (400, "invalid_grant"), after.text
    assert at_mcp == 401
    assert {"kind": "connector_sessions_revoked", "target": "baton-codex"} in await _operations(
        deployment, organization
    )


@MODULE_LOOP
async def test_the_cleanup_deletes_a_registered_client_unused_for_24_hours_and_keeps_one_in_use(
    keycloak: RealmUnderTest,
    ana_account: Person,
    application: str,
    organization: Organization,
    deployment: BatonDatabase,
    context: ApplicationContext,
) -> None:
    unused = _registered_client(keycloak)
    in_use = _registered_client(keycloak)
    await _sign_in_with_consent(keycloak, ana_account, in_use, "openid baton.read offline_access")
    cleanup = context.get_bean(RegisteredClientCleanup)

    first = await cleanup.run()
    with keycloak.admin() as admin:
        (marked,) = admin.get(f"/{REALM}/clients", params={"clientId": unused}).raise_for_status().json()
        day_ago = str(int((dt.datetime.now(dt.UTC) - dt.timedelta(hours=25)).timestamp()))
        admin.put(
            f"/{REALM}/clients/{marked['id']}", json={"attributes": {"baton.unused-since": day_ago}}
        ).raise_for_status()
    second = await cleanup.run()
    with keycloak.admin() as admin:
        gone = admin.get(f"/{REALM}/clients", params={"clientId": unused}).raise_for_status().json()
        (kept,) = admin.get(f"/{REALM}/clients", params={"clientId": in_use}).raise_for_status().json()

    assert first is not None
    assert unused in first.marked
    assert in_use not in first.marked
    assert marked["attributes"]["baton.unused-since"].isdigit()
    assert (marked["publicClient"], marked["consentRequired"], marked["redirectUris"]) == (
        True,
        True,
        [CHATGPT_REDIRECT],
    )
    assert marked["attributes"]["pkce.code.challenge.method"] == "S256"
    assert second is not None
    assert unused in second.deleted
    assert gone == []
    assert "baton.unused-since" not in kept["attributes"]
    assert first.total >= 6
    assert first.cap == 1000
    assert {"kind": "registered_client_deleted", "target": unused} in await _operations(deployment, organization)


@MODULE_LOOP
async def test_a_revocation_that_finds_no_realm_user_is_journaled_as_not_revoked(
    keycloak: RealmUnderTest,
    ana_account: Person,
    application: str,
    organization: Organization,
    deployment: BatonDatabase,
    context: ApplicationContext,
) -> None:
    """Keycloak lost the realm user the broker created for Ana (an admin deleted it): revoking her connector device
    ends nothing at Keycloak, and the journal says so instead of recording a revocation."""
    client_id = _registered_client(keycloak, CLAUDE_REDIRECT)
    tokens = await _sign_in_with_consent(
        keycloak, ana_account, client_id, "openid baton.read offline_access", CLAUDE_REDIRECT
    )
    async with httpx.AsyncClient(base_url=application, timeout=30) as client:
        first = await client.post(
            "/mcp", json=INITIALIZE, headers={**MCP_HEADERS, "Authorization": f"Bearer {tokens['access_token']}"}
        )
    assert first.status_code == 200, first.text  # the first call makes the connector's device
    member = encode("mbr", organization.member_id)
    realm_user = keycloak.server.find_person(REALM, member)
    assert realm_user is not None
    with keycloak.admin() as admin:
        admin.delete(f"/{REALM}/users/{realm_user}").raise_for_status()
    async with deployment.transaction("baton_app", organization.id) as connection:
        device_id = await connection.fetchval(
            "SELECT id FROM devices WHERE org_id = $1 AND mcp_client_id = $2", organization.id, client_id
        )
    assert isinstance(device_id, uuid.UUID)
    owner = Principal(  # the member in her console session: only the person revokes a device
        console_session_id=uuid.uuid4(),
        org_id=organization.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=organization.member_id,
    )

    with bind_transaction_settings(TransactionSettings.for_principal(owner, "req-revoke-lost-user")):
        await context.get_bean(RevokeDeviceHandler).do_handle(
            RevokeDevice(owner, device_id, "I no longer use this connector")
        )

    operations = await _operations(deployment, organization)
    assert {"kind": "connector_sessions_not_revoked", "target": client_id} in operations
    assert {"kind": "connector_sessions_revoked", "target": client_id} not in operations
