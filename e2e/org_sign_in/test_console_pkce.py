"""AC-76, its Keycloak half: people sign in to the console through Keycloak with the authorization code flow and
PKCE (R17.1). Its strategy row keeps the criterion open until the firefly id release check passes.

The deployment's provider is the ``operator`` realm, the one the compose stack mounts (deploy/keycloak/
realm-operator.json), whose confidential ``baton-console`` client requires S256. baton sends a fresh S256 challenge
on each sign-in and redeems the code with the verifier it kept; Keycloak redeems a code only with the verifier of its
challenge and gives no code to a request without one, so no console session comes from a code without that binding.
The firefly id half is a release check: docs/testing/strategy.md, "Other v1 criteria".
"""

from __future__ import annotations

import re
from collections.abc import Callable
from urllib.parse import parse_qs, parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx
import pytest

from e2e.harness.console import own_browser
from e2e.harness.keycloak import pkce_pair
from e2e.org_sign_in.realms import Arrival, EmulationRealm, provider_sign_in
from e2e.org_sign_in.world import Organization

_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")  # base64url of a SHA-256, no padding (RFC 7636 section 4.2)
_CHALLENGE_PARAMETERS = frozenset({"code_challenge", "code_challenge_method"})


def _query(url: str) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


def with_challenge(challenge: str) -> Callable[[str], str]:
    """The browser swaps the challenge in baton's authorization request for ``challenge``, as an attacker in the
    middle who holds its own verifier would."""

    def rewrite(url: str) -> str:
        changed, count = re.subn(r"([?&]code_challenge=)[^&]+", rf"\g<1>{challenge}", url)
        assert count == 1, url
        return changed

    return rewrite


def without_challenge(url: str) -> str:
    """baton's authorization request with no PKCE parameters, as a client that does not bind its code would send."""
    parts = urlsplit(url)
    query = parse_qsl(parts.query)
    kept = [(key, value) for key, value in query if key not in _CHALLENGE_PARAMETERS]
    assert len(kept) == len(query) - 2, url
    return urlunsplit(parts._replace(query=urlencode(kept)))


def kept_arrival(
    organization: Organization, realm: EmulationRealm, username: str, rewrite: Callable[[str], str]
) -> tuple[str, Arrival]:
    """A browser starts a console sign-in, ``rewrite`` changes baton's authorization request, ``username`` signs in at
    ``realm``, and the browser keeps where Keycloak sent it back instead of following it to baton: the authorization
    URL it followed and the arrival at ``/auth/callback``."""
    with own_browser() as client:
        start = client.get(f"{organization.server_url}/auth/login")
        assert start.status_code == 302, start.text[:300]
        authorization_url = rewrite(urljoin(str(start.url), start.headers["location"]))
        assert authorization_url.startswith(f"{realm.issuer}/"), authorization_url.split("?")[0]
        callback = f"{organization.server_url}/auth/callback"
        return authorization_url, provider_sign_in(client, authorization_url, realm.person(username), stop_at=callback)


def redeemed(realm: EmulationRealm, authorization_url: str, arrival: Arrival, verifier: str | None) -> httpx.Response:
    """The code of ``arrival`` redeemed at the realm's token endpoint as baton's client, with ``verifier`` or none."""
    data = {
        "grant_type": "authorization_code",
        "code": arrival.query["code"],
        "redirect_uri": _query(authorization_url)["redirect_uri"],
        "client_id": realm.client_id,
        "client_secret": realm.client_secret,
    }
    if verifier is not None:
        data["code_verifier"] = verifier
    return httpx.post(f"{realm.issuer}/protocol/openid-connect/token", data=data, timeout=30)


@pytest.mark.criteria("AC-76")
def test_ana_signs_in_to_the_console_through_keycloak_with_a_fresh_s256_challenge(
    acme_org: Organization, operator_realm: EmulationRealm
) -> None:
    first, console = acme_org.sign_in(operator_realm, "ana")
    second, _ = acme_org.sign_in(operator_realm, "ana")

    assert first.signed_in, first.landing
    assert second.signed_in, second.landing
    sent = _query(first.provider_url)
    assert (sent["response_type"], sent["code_challenge_method"]) == ("code", "S256")
    assert _CHALLENGE.fullmatch(sent["code_challenge"]), sent["code_challenge"]
    assert _query(second.provider_url)["code_challenge"] != sent["code_challenge"]
    me = console.api.call("getMe").expect(200).json()["member"]
    assert me["id"] == acme_org.members["ana"].id


@pytest.mark.criteria("AC-76")
def test_keycloak_redeems_a_console_code_only_with_the_verifier_of_its_challenge(
    acme_org: Organization, operator_realm: EmulationRealm
) -> None:
    """Each code is bound to a challenge whose verifier the test holds; a code is spent by any redemption, so each
    case has its own sign-in."""
    answers: dict[str, httpx.Response] = {}
    for case in ("its verifier", "another verifier", "no verifier"):
        verifier, challenge = pkce_pair()
        authorization_url, arrival = kept_arrival(acme_org, operator_realm, "ana", with_challenge(challenge))
        sent = {"its verifier": verifier, "another verifier": pkce_pair()[0], "no verifier": None}[case]
        answers[case] = redeemed(operator_realm, authorization_url, arrival, sent)

    assert answers["its verifier"].status_code == 200, answers["its verifier"].text[:300]
    assert "id_token" in answers["its verifier"].json()
    for case in ("another verifier", "no verifier"):
        assert answers[case].status_code == 400, f"{case}: {answers[case].text[:300]}"
        assert answers[case].json()["error"] == "invalid_grant", case


@pytest.mark.criteria("AC-76")
def test_a_code_bound_to_a_challenge_baton_did_not_send_signs_nobody_in(
    acme_org: Organization, operator_realm: EmulationRealm
) -> None:
    """baton redeems the code with the verifier of the challenge it sent; Keycloak bound this code to another one."""
    _, challenge = pkce_pair()

    outcome, console = acme_org.sign_in(operator_realm, "ana", rewrite=with_challenge(challenge))

    assert not outcome.signed_in, outcome.landing
    assert outcome.problem is not None, outcome.landing
    assert console.client.get(f"{acme_org.server_url}/v1/me").status_code == 401


@pytest.mark.criteria("AC-76")
def test_keycloak_gives_no_code_to_a_console_sign_in_without_a_challenge(
    acme_org: Organization, operator_realm: EmulationRealm
) -> None:
    _, arrival = kept_arrival(acme_org, operator_realm, "ana", without_challenge)
    outcome, _ = acme_org.sign_in(operator_realm, "ana", rewrite=without_challenge)

    assert "code" not in arrival.query, arrival.url
    assert arrival.query.get("error") == "invalid_request", arrival.url
    assert not outcome.signed_in, outcome.landing
    assert outcome.problem is not None, outcome.landing
