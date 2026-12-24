"""A chat connector signs in through Keycloak's federated ``baton`` realm, which sends every sign-in to baton's broker
(ADR 0049 decision 13, R61.11): the person signs in exactly as at the console (here through the deployment provider,
the ``operator`` realm), Keycloak creates its user from the broker's ``sub`` with no form of its own, and the
connector's access token carries ``baton_member``, which ``/mcp`` resolves to that member, and no email. A browser
that already holds a console session is not asked to sign in again; a sign-in whose console session cannot be used
ends in ``access_denied``, never in a second sign-in. Any other client at the broker gets its error page.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

import httpx

from e2e.harness.keycloak import decode_jwt_claims, pkce_pair
from e2e.harness.mcp_client import challenge
from e2e.org_sign_in.conftest import BrokerDeployment
from e2e.org_sign_in.realms import EmulationRealm, provider_sign_in
from e2e.org_sign_in.world import Organization, OrgConsole

CLIENT = "baton-claude-code"
REDIRECT = "http://localhost:33418/callback"
SCOPE = "openid baton.read baton.claims"
REDIRECTS = {301, 302, 303, 307, 308}


@dataclass(frozen=True)
class Authorization:
    """Where the connector's authorization request ended: the answer at its redirect, and the URLs the browser
    visited on the way, without their queries."""

    answer: dict[str, list[str]]
    visited: list[str]
    verifier: str
    # The page the browser stopped at instead, when no redirect reached the connector.
    page: httpx.Response | None = None


def _authorize(
    deployment: BrokerDeployment,
    console: OrgConsole,
    realm: EmulationRealm,
    username: str,
    *,
    before_resume: Callable[[], None] | None = None,
) -> Authorization:
    """The connector's authorization request in ``console``'s browser: Keycloak, baton's broker, the console sign-in
    when the browser has no session, the broker's resume, Keycloak's broker endpoint, and the connector's redirect.
    ``before_resume`` runs once, after the console sign-in opened its session and before the broker resumes."""
    verifier, challenge_value = pkce_pair()
    state = secrets.token_urlsafe(16)
    query = {
        "response_type": "code",
        "client_id": CLIENT,
        "redirect_uri": REDIRECT,
        "scope": SCOPE,
        "state": state,
        "code_challenge": challenge_value,
        "code_challenge_method": "S256",
        "login_hint": realm.person(username).email,
    }
    client = console.client
    broker = f"{deployment.server_url}/auth/broker/authorize"
    visited: list[str] = []
    response = client.get(f"{deployment.realm_issuer}/protocol/openid-connect/auth?{urlencode(query)}")
    for _ in range(16):
        location = response.headers.get("location")
        if response.status_code not in REDIRECTS or location is None:
            return Authorization({}, visited, verifier, page=response)
        target = urljoin(str(response.url), location)
        visited.append(target.split("?")[0])
        if target.startswith(REDIRECT):
            answer = parse_qs(urlsplit(target).query)
            assert answer["state"] == [state]
            return Authorization(answer, visited, verifier)
        if target.startswith(realm.issuer + "/"):
            # The console sign-in: the provider's form, then baton's callback, which returns to the broker.
            arrival = provider_sign_in(
                client, target, realm.person(username), stop_at=f"{deployment.server_url}/auth/callback"
            )
            visited.append(arrival.url.split("?")[0])
            response = client.get(arrival.url)
            continue
        if target == broker and before_resume is not None:
            before_resume()
            before_resume = None
        response = client.get(target)
    raise AssertionError(f"the connector sign-in did not end: {visited}")


def _tokens(deployment: BrokerDeployment, authorization: Authorization) -> dict[str, str]:
    assert "code" in authorization.answer, authorization.answer
    answer = httpx.post(
        f"{deployment.realm_issuer}/protocol/openid-connect/token",
        data={
            "grant_type": "authorization_code",
            "code": authorization.answer["code"][0],
            "redirect_uri": REDIRECT,
            "client_id": CLIENT,
            "code_verifier": authorization.verifier,
        },
        timeout=30,
    )
    answer.raise_for_status()
    tokens: dict[str, str] = answer.json()
    return tokens


def test_a_connector_signs_in_through_the_broker_and_acts_as_the_member(
    broker_deployment: BrokerDeployment, broker_acme: Organization, operator_realm: EmulationRealm
) -> None:
    authorization = _authorize(broker_deployment, OrgConsole(broker_deployment.server_url), operator_realm, "ana")

    access_token = _tokens(broker_deployment, authorization)["access_token"]
    claims = decode_jwt_claims(access_token)
    ana = broker_acme.members["ana"]
    assert claims["baton_member"] == ana.id
    audience = claims["aud"] if isinstance(claims["aud"], list) else [claims["aud"]]
    assert f"{broker_deployment.server_url}/mcp" in audience
    # Keycloak's own subject names its user, never the member, and the token carries no email of the person.
    assert claims["sub"] != ana.id
    assert "email" not in claims
    # The person signed in at the broker, and through it at the deployment provider, as at the console.
    assert f"{broker_deployment.server_url}/auth/broker/authorize" in authorization.visited
    assert any(url.startswith(operator_realm.issuer) for url in authorization.visited)
    initialized = challenge(f"{broker_deployment.server_url}/mcp", token=access_token)
    assert initialized.status == 200, initialized.body


def test_a_live_console_session_is_used_without_a_second_sign_in(
    broker_deployment: BrokerDeployment, broker_acme: Organization, operator_realm: EmulationRealm
) -> None:
    outcome, console = broker_acme.sign_in(operator_realm, "ben", route="email")
    assert outcome.signed_in

    authorization = _authorize(broker_deployment, console, operator_realm, "ben")

    assert not any(url.startswith(operator_realm.issuer) for url in authorization.visited)
    claims = decode_jwt_claims(_tokens(broker_deployment, authorization)["access_token"])
    assert claims["baton_member"] == broker_acme.members["ben"].id


def test_a_console_session_that_cannot_be_used_ends_in_access_denied_without_a_second_sign_in(
    broker_deployment: BrokerDeployment, broker_acme: Organization, operator_realm: EmulationRealm
) -> None:
    """Ben signs in at the console for the connector, and the admin deactivates him before the broker resumes: baton
    answers Keycloak ``access_denied``, Keycloak shows its access-denied page, and the browser is never sent to sign
    in again. (Keycloak 26.8 does not pass the denial on to the connector's redirect: no code ever reaches it.)"""
    ben = broker_acme.members["ben"]

    def deactivate_ben() -> None:
        broker_acme.admin.api.call(
            "deactivateMember",
            path={"memberId": ben.id},
            body={"reason": "Ben left Acme while his connector was signing in"},
        ).expect(200)

    authorization = _authorize(
        broker_deployment, OrgConsole(broker_deployment.server_url), operator_realm, "ben", before_resume=deactivate_ben
    )

    endpoint = f"{broker_deployment.realm_issuer}/broker/baton/endpoint"
    assert authorization.visited[-1] == endpoint, authorization.visited
    assert authorization.page is not None
    assert authorization.page.status_code == 400
    assert "Access denied when authenticating with firefly baton" in authorization.page.text
    assert parse_qs(urlsplit(str(authorization.page.url)).query)["error"] == ["access_denied"]
    assert sum(url.startswith(operator_realm.issuer) for url in authorization.visited) == 1, authorization.visited
    assert authorization.visited.count(f"{broker_deployment.server_url}/auth/login") == 1, authorization.visited


def test_another_client_at_the_broker_gets_its_error_page_and_never_a_redirect(
    broker_deployment: BrokerDeployment,
) -> None:
    _, challenge_value = pkce_pair()
    query = {
        "response_type": "code",
        "client_id": CLIENT,
        "redirect_uri": REDIRECT,
        "scope": "openid",
        "state": "s" * 16,
        "nonce": "n" * 16,
        "code_challenge": challenge_value,
        "code_challenge_method": "S256",
    }
    answer = httpx.get(f"{broker_deployment.server_url}/auth/broker/authorize?{urlencode(query)}", timeout=15)
    assert answer.status_code == 400
    assert "location" not in answer.headers


def test_the_broker_publishes_its_keys_and_names_itself_the_issuer(broker_deployment: BrokerDeployment) -> None:
    discovery = httpx.get(f"{broker_deployment.server_url}/auth/broker/.well-known/openid-configuration", timeout=15)
    assert discovery.json()["issuer"] == f"{broker_deployment.server_url}/auth/broker"
    keys = httpx.get(f"{broker_deployment.server_url}/auth/broker/jwks", timeout=15).json()["keys"]
    assert [key["kid"] for key in keys] == ["e2e"]
