"""The Keycloak realm export carries the realm controls of the threat model (C-SE-01, C-SE-05, C-SE-06, C-SE-07)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

REALM_FILE = Path(__file__).resolve().parents[5] / "deploy" / "keycloak" / "realm-baton.json"
TRUSTED_HOSTS = {"chatgpt.com", "chat.openai.com", "claude.ai", "claude.com"}


@pytest.fixture(scope="module")
def realm() -> dict[str, Any]:
    return json.loads(REALM_FILE.read_text(encoding="utf-8"))


def _client(realm: dict[str, Any], client_id: str) -> dict[str, Any]:
    return next(client for client in realm["clients"] if client["clientId"] == client_id)


def _policies(realm: dict[str, Any], sub_type: str) -> dict[str, dict[str, Any]]:
    found = realm["components"]["org.keycloak.services.clientregistration.policy.ClientRegistrationPolicy"]
    return {policy["providerId"]: policy for policy in found if policy["subType"] == sub_type}


def test_people_cannot_register_or_change_their_email_and_guessing_is_slowed(realm: dict[str, Any]) -> None:
    assert realm["registrationAllowed"] is False
    assert realm["verifyEmail"] is True
    assert realm["bruteForceProtected"] is True
    assert realm["failureFactor"] <= 5
    profile = json.loads(
        realm["components"]["org.keycloak.userprofile.UserProfileProvider"][0]["config"]["kc.user.profile.config"][0]
    )
    email = next(attribute for attribute in profile["attributes"] if attribute["name"] == "email")
    assert email["permissions"]["edit"] == ["admin"]


def test_tokens_are_short_and_refresh_tokens_rotate(realm: dict[str, Any]) -> None:
    assert realm["accessTokenLifespan"] == 600
    assert realm["revokeRefreshToken"] is True
    assert realm["refreshTokenMaxReuse"] == 0
    assert realm["ssoSessionIdleTimeout"] == 8 * 3600


def test_every_client_must_use_pkce_s256_and_no_implicit_or_password_grant(realm: dict[str, Any]) -> None:
    (policy,) = realm["clientPolicies"]["policies"]
    assert policy["enabled"] is True
    assert policy["conditions"] == [{"condition": "any-client", "configuration": {}}]
    (profile,) = realm["clientProfiles"]["profiles"]
    executors = {executor["executor"] for executor in profile["executors"]}
    assert {"pkce-enforcer", "reject-implicit-grant", "reject-ropc-grant"} <= executors
    for client in realm["clients"]:
        assert client["attributes"]["pkce.code.challenge.method"] == "S256", client["clientId"]
        assert client["implicitFlowEnabled"] is False
        assert client["directAccessGrantsEnabled"] is False
        assert client["serviceAccountsEnabled"] is False


def test_the_console_client_is_confidential_with_one_exact_redirect_and_no_secret_in_the_file(
    realm: dict[str, Any],
) -> None:
    console = _client(realm, "baton-console")
    assert console["publicClient"] is False
    assert console["redirectUris"] == ["${BATON_PUBLIC_URL}/auth/callback"]
    assert console["secret"] == "${BATON_CONSOLE_CLIENT_SECRET}"  # noqa: S105 - the placeholder, not a secret


def test_the_claude_fallback_is_public_with_exact_redirects_and_consent(realm: dict[str, Any]) -> None:
    claude = _client(realm, "baton-claude")
    assert claude["publicClient"] is True
    assert sorted(claude["redirectUris"]) == [
        "https://claude.ai/api/mcp/auth_callback",
        "https://claude.com/api/mcp/auth_callback",
    ]
    assert claude["consentRequired"] is True
    assert "Continue only if you started this from your own account." in claude["attributes"]["consent.screen.text"]


def test_no_redirect_uses_a_wildcard_outside_loopback(realm: dict[str, Any]) -> None:
    for client in realm["clients"]:
        for uri in client["redirectUris"]:
            assert "*" not in uri or uri.startswith("http://127.0.0.1/"), (client["clientId"], uri)


def test_only_the_baton_mcp_scope_adds_the_audience(realm: dict[str, Any]) -> None:
    with_audience = [
        scope["name"]
        for scope in realm["clientScopes"]
        for mapper in scope["protocolMappers"]
        if mapper["protocolMapper"] == "oidc-audience-mapper"
    ]
    assert with_audience == ["baton-mcp"]
    mcp = next(scope for scope in realm["clientScopes"] if scope["name"] == "baton-mcp")
    assert mcp["protocolMappers"][0]["config"]["included.custom.audience"] == "${BATON_PUBLIC_URL}/mcp"


def test_anonymous_registration_is_limited_to_the_vendors_and_baton_scopes(realm: dict[str, Any]) -> None:
    policies = _policies(realm, "anonymous")
    assert set(policies["trusted-hosts"]["config"]["trusted-hosts"]) == TRUSTED_HOSTS
    assert policies["trusted-hosts"]["config"]["client-uris-must-match"] == ["true"]
    assert {"consent-required", "scope", "max-clients"} <= set(policies)
    assert int(policies["max-clients"]["config"]["max-clients"][0]) <= 1000
    allowed = set(policies["allowed-client-templates"]["config"]["allowed-client-scopes"])
    assert allowed == {"baton-mcp", "baton.read", "baton.claims", "baton.work", "baton.ledger", "baton.handoffs",
                       "baton.inbox", "offline_access"}  # fmt: skip
    assert policies["allowed-protocol-mappers"]["config"]["allowed-protocol-mapper-types"] == ["oidc-audience-mapper"]


def test_the_groups_claim_reaches_only_the_console(realm: dict[str, Any]) -> None:
    groups = next(scope for scope in realm["clientScopes"] if scope["name"] == "baton-groups")
    assert groups["protocolMappers"][0]["config"]["access.token.claim"] == "false"
    for client in realm["clients"]:
        has_groups = "baton-groups" in client["defaultClientScopes"] + client["optionalClientScopes"]
        assert has_groups == (client["clientId"] == "baton-console")
