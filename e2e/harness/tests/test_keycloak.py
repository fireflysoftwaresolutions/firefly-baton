"""Sign-ins through Keycloak's real login form give the suite real tokens, and only for the right password."""

from __future__ import annotations

import json
import secrets

import httpx
import pytest

from e2e.harness.keycloak import Keycloak, Person, realm_with_values
from e2e.harness.paths import KEYCLOAK_REALM

REDIRECT = "http://127.0.0.1:9/callback"


@pytest.fixture(scope="module")
def realm(keycloak_server: Keycloak) -> str:
    name = keycloak_server.create_realm({"realm": f"harness-{secrets.token_hex(3)}", "enabled": True})
    for client_id in ("reference-client", "another-client"):
        keycloak_server.create_client(
            name,
            {
                "clientId": client_id,
                "publicClient": True,
                "standardFlowEnabled": True,
                "redirectUris": [REDIRECT],
                "attributes": {"pkce.code.challenge.method": "S256"},
            },
        )
    keycloak_server.create_client(
        name,
        {
            "clientId": "confidential-client",
            "publicClient": False,
            "standardFlowEnabled": True,
            "redirectUris": [REDIRECT],
        },
    )
    return name


@pytest.fixture(scope="module")
def ana(keycloak_server: Keycloak, realm: str) -> Person:
    return keycloak_server.create_person(realm, Person("ana", "Ana María López", "ana@acme.example"))


def test_a_pkce_sign_in_issues_a_token_for_that_person_and_client(
    keycloak_server: Keycloak, realm: str, ana: Person
) -> None:
    tokens = keycloak_server.authorization_code(realm, client_id="reference-client", redirect_uri=REDIRECT, person=ana)
    claims = tokens.claims()
    assert (claims["sub"], claims["azp"], claims["iss"]) == (
        ana.subject,
        "reference-client",
        keycloak_server.issuer(realm),
    )


def test_a_wrong_password_never_reaches_the_redirect(keycloak_server: Keycloak, realm: str, ana: Person) -> None:
    impostor = Person(ana.username, ana.display_name, ana.email, password=secrets.token_urlsafe(12))
    with pytest.raises(AssertionError, match="did not return"):
        keycloak_server.authorization_code(realm, client_id="reference-client", redirect_uri=REDIRECT, person=impostor)


def test_tokens_of_two_clients_name_different_parties(keycloak_server: Keycloak, realm: str, ana: Person) -> None:
    first = keycloak_server.authorization_code(realm, client_id="reference-client", redirect_uri=REDIRECT, person=ana)
    second = keycloak_server.authorization_code(realm, client_id="another-client", redirect_uri=REDIRECT, person=ana)
    assert (first.claims()["azp"], second.claims()["azp"]) == ("reference-client", "another-client")


def test_a_confidential_client_exchanges_its_code_only_with_its_secret(
    keycloak_server: Keycloak, realm: str, ana: Person
) -> None:
    secret = keycloak_server.regenerate_secret(realm, "confidential-client")
    tokens = keycloak_server.authorization_code(
        realm, client_id="confidential-client", redirect_uri=REDIRECT, person=ana, client_secret=secret
    )
    assert tokens.claims()["azp"] == "confidential-client"
    with pytest.raises(httpx.HTTPStatusError):
        keycloak_server.authorization_code(
            realm,
            client_id="confidential-client",
            redirect_uri=REDIRECT,
            person=ana,
            client_secret=secrets.token_urlsafe(12),
        )


def test_the_baton_realm_is_filled_as_kc_sh_import_fills_it() -> None:
    document = json.loads(KEYCLOAK_REALM.read_text(encoding="utf-8"))

    filled = realm_with_values(document, "http://127.0.0.1:8123/")

    text = json.dumps(filled)
    console = next(client for client in filled["clients"] if client["clientId"] == "baton-console")
    resource = next(client for client in filled["clients"] if client["clientId"] == "baton-resource")
    assert "${BATON_" not in text
    assert "${username}" in text  # Keycloak's own message keys stay as they are
    assert console["redirectUris"] == ["http://127.0.0.1:8123/auth/callback"]
    assert len(console["secret"]) >= 40
    assert resource["secret"] not in (console["secret"], "")
    assert '"included.custom.audience": "http://127.0.0.1:8123/mcp"' in text


def test_a_placeholder_the_harness_cannot_fill_is_an_error() -> None:
    with pytest.raises(ValueError, match="BATON_SOMETHING"):
        realm_with_values({"value": "${BATON_SOMETHING}"}, "http://127.0.0.1:1")


def test_find_person_names_an_existing_account_by_its_exact_username(
    keycloak_server: Keycloak, realm: str, ana: Person
) -> None:
    keycloak_server.create_person(realm, Person("anabel", "Anabel Ruiz", "anabel@acme.example"))
    assert keycloak_server.find_person(realm, "ana") == ana.subject
    assert keycloak_server.find_person(realm, "an") is None  # Keycloak's search matches prefixes; this does not
