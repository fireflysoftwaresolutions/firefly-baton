"""The Keycloak realm export carries the realm controls of the threat model (C-SE-01, C-SE-04, C-SE-05, C-SE-06,
C-SE-07)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from baton_server.identity.adapters.oidc.keycloak import KeycloakProperties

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
    policy = next(item for item in realm["clientPolicies"]["policies"] if item["name"] == "baton-code-flow")
    assert policy["enabled"] is True
    assert policy["conditions"] == [{"condition": "any-client", "configuration": {}}]
    profile = next(item for item in realm["clientProfiles"]["profiles"] if item["name"] == "baton-code-flow")
    executors = {executor["executor"] for executor in profile["executors"]}
    assert all(executor["configuration"].get("auto-configure") == "true" for executor in profile["executors"])
    assert {"pkce-enforcer", "reject-implicit-grant", "reject-ropc-grant"} <= executors
    for client in realm["clients"]:
        assert client["attributes"]["pkce.code.challenge.method"] == "S256", client["clientId"]
        assert client["implicitFlowEnabled"] is False
        assert client["directAccessGrantsEnabled"] is False
        assert client["serviceAccountsEnabled"] is (client["clientId"] == "baton-resource"), client["clientId"]


ADMIN_ROLES = ["view-clients", "manage-users", "manage-clients"]


def test_batons_admin_client_holds_three_roles_of_this_realm_and_never_gets_the_mcp_audience(
    realm: dict[str, Any],
) -> None:
    resource = _client(realm, "baton-resource")
    assert resource["publicClient"] is False
    assert resource["secret"] == "${BATON_RESOURCE_CLIENT_SECRET}"  # noqa: S105 - the placeholder, not a secret
    assert resource["standardFlowEnabled"] is False
    assert resource["redirectUris"] == []
    assert resource["fullScopeAllowed"] is False
    assert resource["defaultClientScopes"] == ["basic", "kc-admin-api"]
    assert resource["optionalClientScopes"] == []
    (account,) = [user for user in realm["users"] if user.get("serviceAccountClientId") == "baton-resource"]
    assert account["clientRoles"] == {"realm-management": ADMIN_ROLES}
    assert account["realmRoles"] == []
    assert [user["username"] for user in realm["users"]] == ["service-account-baton-resource"]


def test_the_admin_clients_roles_reach_its_token_and_no_other_client_gets_a_realm_management_role(
    realm: dict[str, Any],
) -> None:
    """With Full Scope Disabled a role reaches a token only through a scope mapping, and Keycloak's admin API
    checks both the role and the mapping: without them every admin call answers 403 (C-SE-01, C-SE-04, C-SE-06)."""
    mappings = realm["clientScopeMappings"]
    assert list(mappings) == ["realm-management"]
    assert mappings["realm-management"] == [{"client": "baton-resource", "roles": ADMIN_ROLES}]


def test_only_batons_admin_client_gets_the_admin_api_audience(realm: dict[str, Any]) -> None:
    """Keycloak creates ``kc-admin-api`` only after the import has read the clients, so the realm declares it; no
    other client, default or registered, may carry the admin API's audience."""
    (scope,) = [scope for scope in realm["clientScopes"] if scope["name"] == "kc-admin-api"]
    assert [mapper["protocolMapper"] for mapper in scope["protocolMappers"]] == ["oidc-admin-api-audience-mapper"]
    holders = [
        client["clientId"]
        for client in realm["clients"]
        if "kc-admin-api" in client.get("defaultClientScopes", []) + client.get("optionalClientScopes", [])
    ]
    assert holders == ["baton-resource"]
    assert "kc-admin-api" not in realm["defaultDefaultClientScopes"] + realm["defaultOptionalClientScopes"]
    for policy in realm["components"]["org.keycloak.services.clientregistration.policy.ClientRegistrationPolicy"]:
        assert "kc-admin-api" not in policy["config"].get("allowed-client-scopes", [])


def test_every_person_may_hold_offline_tokens_for_a_connector(realm: dict[str, Any]) -> None:
    """A connector that asks for offline_access gets no token at all unless the person holds the role."""
    name = realm["defaultRole"]["name"]
    (default_role,) = [role for role in realm["roles"]["realm"] if role["name"] == name]
    assert default_role["composite"] is True
    assert default_role["composites"]["realm"] == ["offline_access"]
    assert {"clientScope": "offline_access", "roles": ["offline_access"]} in realm["scopeMappings"]


def test_the_cleanups_cap_is_the_realms_max_clients_limit(realm: dict[str, Any]) -> None:
    limit = _policies(realm, "anonymous")["max-clients"]["config"]["max-clients"]
    assert limit == [str(KeycloakProperties().max_clients)]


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
    assert allowed == {"basic", "baton-mcp", "baton.read", "baton.claims", "baton.work", "baton.ledger",
                       "baton.handoffs", "baton.inbox", "offline_access"}  # fmt: skip
    for sub_type in ("anonymous", "authenticated"):
        mappers = _policies(realm, sub_type)["allowed-protocol-mappers"]
        assert mappers["config"]["allowed-protocol-mapper-types"] == [], sub_type
    assert "allowedProtocolMapperTypesForClientAdministrators" not in realm.get("attributes", {})


def test_the_groups_claim_reaches_only_the_console(realm: dict[str, Any]) -> None:
    groups = next(scope for scope in realm["clientScopes"] if scope["name"] == "baton-groups")
    assert groups["protocolMappers"][0]["config"]["access.token.claim"] == "false"
    for client in realm["clients"]:
        has_groups = "baton-groups" in client["defaultClientScopes"] + client["optionalClientScopes"]
        assert has_groups == (client["clientId"] == "baton-console")


def test_registered_clients_get_the_subject_and_the_mcp_audience_by_default_and_baton_scopes_on_request(
    realm: dict[str, Any],
) -> None:
    assert realm["defaultDefaultClientScopes"] == ["basic", "baton-mcp"]
    assert set(realm["defaultOptionalClientScopes"]) == {
        "baton.read", "baton.claims", "baton.work", "baton.ledger", "baton.handoffs", "baton.inbox", "offline_access",
    }  # fmt: skip
    basic = next(scope for scope in realm["clientScopes"] if scope["name"] == "basic")
    assert {mapper["protocolMapper"] for mapper in basic["protocolMappers"]} == {
        "oidc-sub-mapper",
        "oidc-usersessionmodel-note-mapper",
    }
    for client in realm["clients"]:
        assert "basic" in client["defaultClientScopes"], client["clientId"]
        assert ("baton-mcp" in client["defaultClientScopes"]) is (
            client["clientId"] not in ("baton-console", "baton-resource")
        ), client["clientId"]


def test_every_client_with_the_mcp_audience_is_public_so_none_gets_a_token_of_its_own(realm: dict[str, Any]) -> None:
    policy = next(
        item for item in realm["clientPolicies"]["policies"] if item["name"] == "baton-connectors-act-for-people"
    )
    assert policy["enabled"] is True
    # Keycloak applies a policy when any of its conditions holds, so this one has exactly one.
    assert policy["conditions"] == [
        {"condition": "client-scopes", "configuration": {"type": "Default", "scopes": ["baton-mcp"]}},
    ]
    for client in realm["clients"]:
        if "baton-mcp" in client["defaultClientScopes"]:
            assert client["publicClient"] is True, client["clientId"]
    (profile_name,) = policy["profiles"]
    profile = next(item for item in realm["clientProfiles"]["profiles"] if item["name"] == profile_name)
    (executor,) = profile["executors"]
    assert executor["executor"] == "secure-client-authenticator"
    assert executor["configuration"]["allowed-client-authenticators"] == ["client-x509"]
