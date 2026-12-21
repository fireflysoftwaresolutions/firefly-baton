"""Sign-ins through Keycloak's real login form give the suite real tokens, and only for the right password."""

from __future__ import annotations

import secrets

import httpx
import pytest

from e2e.harness.keycloak import Keycloak, Person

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
