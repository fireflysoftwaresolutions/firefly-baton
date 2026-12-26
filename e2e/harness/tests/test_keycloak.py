"""Sign-ins through Keycloak's real login form give the suite real tokens, and only for the right password."""

from __future__ import annotations

import json
import secrets

import httpx
import pytest
from hypothesis import given
from hypothesis import strategies as st

from e2e.harness.keycloak import Keycloak, Person, placeholder_names, realm_with_values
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


def test_a_sign_in_through_another_realm_passes_its_form_and_the_consent_screen(
    keycloak_server: Keycloak, realm: str, ana: Person
) -> None:
    """A realm that sends its sign-ins to another one, as the baton realm sends them to baton's broker: the walk
    signs the person in wherever the form appears and accepts the consent screen of the realm that issues the code."""
    front = keycloak_server.create_realm({"realm": f"front-{secrets.token_hex(3)}", "enabled": True})
    home_secret = secrets.token_urlsafe(24)
    keycloak_server.create_client(
        realm,
        {
            "clientId": "front-broker",
            "publicClient": False,
            "secret": home_secret,
            "standardFlowEnabled": True,
            "redirectUris": [f"{keycloak_server.issuer(front)}/broker/home/endpoint"],
        },
    )
    # Keycloak calls the home realm's token endpoint itself, at its own address inside the container.
    inside = f"http://localhost:8080/realms/{realm}/protocol/openid-connect"
    with keycloak_server._admin_client() as admin:
        admin.post(
            f"/{front}/identity-provider/instances",
            json={
                "alias": "home",
                "providerId": "oidc",
                "enabled": True,
                "trustEmail": True,
                "config": {
                    "authorizationUrl": f"{keycloak_server.issuer(realm)}/protocol/openid-connect/auth",
                    "tokenUrl": f"{inside}/token",
                    "clientId": "front-broker",
                    "clientSecret": home_secret,
                    "clientAuthMethod": "client_secret_post",
                    "validateSignature": "false",
                    "disableUserInfo": "true",
                    "defaultScope": "openid email profile",
                    "syncMode": "IMPORT",
                },
            },
        ).raise_for_status()
    keycloak_server.create_client(
        front,
        {
            "clientId": "consenting-client",
            "publicClient": True,
            "standardFlowEnabled": True,
            "consentRequired": True,
            "redirectUris": [REDIRECT],
        },
    )
    try:
        tokens = keycloak_server.authorization_code(
            front, client_id="consenting-client", redirect_uri=REDIRECT, person=ana, extra={"kc_idp_hint": "home"}
        )
    finally:
        keycloak_server.delete_realm(front)

    claims = tokens.claims()
    assert (claims["iss"], claims["azp"]) == (keycloak_server.issuer(front), "consenting-client")
    assert claims["sub"] != ana.subject  # the front realm's own user, created from the home realm's sign-in
    assert claims["preferred_username"] == ana.username


def test_the_baton_realm_is_filled_as_kc_sh_import_fills_it() -> None:
    document = json.loads(KEYCLOAK_REALM.read_text(encoding="utf-8"))
    broker_secret = secrets.token_urlsafe(32)

    filled = realm_with_values(
        document,
        "http://127.0.0.1:8123/",
        values={
            "BATON_BROKER_CLIENT_SECRET": broker_secret,
            "BATON_BACK_CHANNEL_URL": "http://host.docker.internal:8123",
        },
    )

    text = json.dumps(filled)
    (provider,) = filled["identityProviders"]
    config = provider["config"]
    resource = next(client for client in filled["clients"] if client["clientId"] == "baton-resource")
    assert "${BATON_" not in text
    assert "${username}" in text  # Keycloak's own message keys stay as they are
    assert "${CLAIM.sub}" in text  # and so does the username mapper's template
    assert config["clientSecret"] == broker_secret
    # The browser and the ID token's issuer use the public URL; Keycloak's own calls use the back channel.
    assert (config["issuer"], config["authorizationUrl"]) == (
        "http://127.0.0.1:8123/auth/broker",
        "http://127.0.0.1:8123/auth/broker/authorize",
    )
    assert (config["tokenUrl"], config["jwksUrl"]) == (
        "http://host.docker.internal:8123/auth/broker/token",
        "http://host.docker.internal:8123/auth/broker/jwks",
    )
    assert len(resource["secret"]) >= 40
    assert resource["secret"] != broker_secret
    assert '"included.custom.audience": "http://127.0.0.1:8123/mcp"' in text


def test_without_a_back_channel_keycloak_calls_the_broker_at_the_public_url() -> None:
    document = {"tokenUrl": "${BATON_BACK_CHANNEL_URL,BATON_PUBLIC_URL}/auth/broker/token"}

    assert realm_with_values(document, "http://127.0.0.1:8123") == {
        "tokenUrl": "http://127.0.0.1:8123/auth/broker/token"
    }


_NAME = st.from_regex(r"\A[A-Z][A-Z0-9_]{0,12}\Z").filter(
    lambda name: name != "BATON_PUBLIC_URL" and not name.endswith("_SECRET")
)
_VALUE = st.text(alphabet=st.sampled_from("abcXYZ019:/._-"), min_size=1, max_size=20)


@given(names=st.lists(_NAME, min_size=1, max_size=4, unique=True), data=st.data())
def test_a_composite_placeholder_takes_the_first_of_its_names_that_has_a_value(
    names: list[str], data: st.DataObject
) -> None:
    given_values = data.draw(st.dictionaries(st.sampled_from(names), _VALUE, min_size=1))
    first = next(name for name in names if name in given_values)

    filled = realm_with_values({"value": "<${" + ",".join(names) + "}>"}, "http://127.0.0.1:1", values=given_values)

    assert filled == {"value": f"<{given_values[first]}>"}
    assert placeholder_names(filled) == set()


def test_a_placeholder_the_harness_cannot_fill_is_an_error() -> None:
    with pytest.raises(ValueError, match="BATON_SOMETHING"):
        realm_with_values({"value": "${BATON_SOMETHING}"}, "http://127.0.0.1:1")
    with pytest.raises(ValueError, match="BATON_FIRST,BATON_SECOND"):
        realm_with_values({"value": "${BATON_FIRST,BATON_SECOND}"}, "http://127.0.0.1:1")


def test_placeholder_names_lists_every_name_of_a_composite_placeholder() -> None:
    document = {"a": ["${BATON_BACK_CHANNEL_URL,BATON_PUBLIC_URL}/token"], "b": {"c": "${BATON_BROKER_CLIENT_SECRET}"}}

    assert placeholder_names(document) == {"BATON_BACK_CHANNEL_URL", "BATON_PUBLIC_URL", "BATON_BROKER_CLIENT_SECRET"}
    assert placeholder_names({"template": "${CLAIM.sub} ${username}"}) == set()


def test_find_person_names_an_existing_account_by_its_exact_username(
    keycloak_server: Keycloak, realm: str, ana: Person
) -> None:
    keycloak_server.create_person(realm, Person("anabel", "Anabel Ruiz", "anabel@acme.example"))
    assert keycloak_server.find_person(realm, "ana") == ana.subject
    assert keycloak_server.find_person(realm, "an") is None  # Keycloak's search matches prefixes; this does not
