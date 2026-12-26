"""The Keycloak realm export carries the realm controls of the threat model (C-SE-01, C-SE-04, C-SE-05, C-SE-06,
C-SE-07), and holds no people: its one identity provider is baton's broker (ADR 0049 decision 13)."""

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
    assert realm["resetPasswordAllowed"] is False
    assert realm["loginWithEmailAllowed"] is False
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


def test_the_console_signs_in_elsewhere_so_its_client_groups_and_people_left_the_realm(realm: dict[str, Any]) -> None:
    assert "baton-console" not in {client["clientId"] for client in realm["clients"]}
    assert "baton-groups" not in {scope["name"] for scope in realm["clientScopes"]}
    assert realm["groups"] == []
    assert [user["username"] for user in realm["users"]] == ["service-account-baton-resource"]


def _broker(realm: dict[str, Any]) -> dict[str, Any]:
    (provider,) = realm["identityProviders"]
    return provider


def test_the_one_identity_provider_is_batons_broker_with_pkce_and_its_signing_keys(realm: dict[str, Any]) -> None:
    broker = _broker(realm)
    assert (broker["alias"], broker["providerId"], broker["enabled"]) == ("baton", "oidc", True)
    config = broker["config"]
    assert config["issuer"] == "${BATON_PUBLIC_URL}/auth/broker"
    assert config["authorizationUrl"] == "${BATON_PUBLIC_URL}/auth/broker/authorize"
    # D451: Keycloak reaches the token and key endpoints over the back channel when one is set, the public address
    # otherwise; the issuer it checks the ID token against stays the public one.
    assert config["tokenUrl"] == "${BATON_BACK_CHANNEL_URL,BATON_PUBLIC_URL}/auth/broker/token"
    assert (config["jwksUrl"], config["useJwksUrl"], config["validateSignature"]) == (
        "${BATON_BACK_CHANNEL_URL,BATON_PUBLIC_URL}/auth/broker/jwks",
        "true",
        "true",
    )
    assert config["clientId"] == "baton-broker"
    assert config["clientSecret"] == "${BATON_BROKER_CLIENT_SECRET}"
    assert config["clientAuthMethod"] == "client_secret_basic"
    assert (config["pkceEnabled"], config["pkceMethod"]) == ("true", "S256")
    assert config["disableUserInfo"] == "true"
    assert config["syncMode"] == "FORCE"
    # The broker's ID token names no email: nothing may trust or link one.
    assert broker["trustEmail"] is False
    assert broker["storeToken"] is False
    assert broker["linkOnly"] is False


def _flow(realm: dict[str, Any], alias: str) -> list[dict[str, Any]]:
    flow = next(item for item in realm["authenticationFlows"] if item["alias"] == alias)
    assert flow["topLevel"] is True
    return flow["authenticationExecutions"]


def test_the_browser_flow_has_no_password_form_and_goes_straight_to_baton(realm: dict[str, Any]) -> None:
    steps = _flow(realm, realm["browserFlow"])
    assert [(step["authenticator"], step["requirement"]) for step in steps] == [
        ("auth-cookie", "ALTERNATIVE"),
        ("identity-provider-redirector", "ALTERNATIVE"),
    ]
    config = next(item for item in realm["authenticatorConfig"] if item["alias"] == steps[1]["authenticatorConfig"])
    assert config["config"] == {"defaultProvider": "baton"}
    every = [
        step["authenticator"] for flow in realm["authenticationFlows"] for step in flow["authenticationExecutions"]
    ]
    assert not {"auth-username-password-form", "auth-username-form", "auth-password-form"} & set(every)


def test_the_first_broker_login_creates_the_user_by_sub_with_no_review_and_no_linking(realm: dict[str, Any]) -> None:
    alias = _broker(realm)["firstBrokerLoginFlowAlias"]
    assert realm["firstBrokerLoginFlow"] == alias
    steps = _flow(realm, alias)
    assert [(step["authenticator"], step["requirement"]) for step in steps] == [
        ("idp-create-user-if-unique", "REQUIRED")
    ]
    mappers = {mapper["name"]: mapper for mapper in realm["identityProviderMappers"]}
    assert mappers["username-from-sub"]["config"]["template"] == "${CLAIM.sub}"


def test_the_member_id_is_imported_with_force_sync_and_only_an_admin_sees_or_edits_it(realm: dict[str, Any]) -> None:
    member = next(mapper for mapper in realm["identityProviderMappers"] if mapper["name"] == "baton-member")
    assert member["identityProviderAlias"] == "baton"
    assert member["identityProviderMapper"] == "oidc-user-attribute-idp-mapper"
    assert member["config"] == {"syncMode": "FORCE", "claim": "sub", "user.attribute": "baton_member"}
    profile = json.loads(
        realm["components"]["org.keycloak.userprofile.UserProfileProvider"][0]["config"]["kc.user.profile.config"][0]
    )
    attribute = next(item for item in profile["attributes"] if item["name"] == "baton_member")
    assert attribute["permissions"] == {"view": ["admin"], "edit": ["admin"]}
    # No attribute a brokered user lacks may send them to a profile review.
    assert all("required" not in item for item in profile["attributes"])


def test_the_mcp_scope_puts_the_member_id_in_access_tokens_only(realm: dict[str, Any]) -> None:
    mcp = next(scope for scope in realm["clientScopes"] if scope["name"] == "baton-mcp")
    member = next(mapper for mapper in mcp["protocolMappers"] if mapper["name"] == "baton-member")
    assert member["protocolMapper"] == "oidc-usermodel-attribute-mapper"
    config = member["config"]
    assert (config["user.attribute"], config["claim.name"]) == ("baton_member", "baton_member")
    assert (config["access.token.claim"], config["id.token.claim"], config["userinfo.token.claim"]) == (
        "true",
        "false",
        "false",
    )


def test_the_claude_fallback_is_public_with_exact_redirects_and_consent(realm: dict[str, Any]) -> None:
    claude = _client(realm, "baton-claude")
    assert claude["publicClient"] is True
    assert sorted(claude["redirectUris"]) == [
        "https://claude.ai/api/mcp/auth_callback",
        "https://claude.com/api/mcp/auth_callback",
    ]
    assert claude["consentRequired"] is True
    assert "Continue only if you started this from your own account." in claude["attributes"]["consent.screen.text"]


def test_a_client_that_redirects_to_a_third_partys_page_asks_for_consent(realm: dict[str, Any]) -> None:
    """VS Code's redirect is vscode.dev, a page of a third party: the person confirms the connector there (D486); the
    loopback-only clients do not ask."""
    consent = {client["clientId"]: client["consentRequired"] for client in realm["clients"]}
    assert consent["baton-vscode"] is True
    assert (consent["baton-claude-code"], consent["baton-codex"]) == (False, False)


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
    audience = next(mapper for mapper in mcp["protocolMappers"] if mapper["protocolMapper"] == "oidc-audience-mapper")
    assert audience["config"]["included.custom.audience"] == "${BATON_PUBLIC_URL}/mcp"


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
