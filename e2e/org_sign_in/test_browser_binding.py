"""A sign-in finishes only in the browser that started it (D502): ``consoleLogin``, ``startMyIdentityLink`` and
``testIdentityProvider`` set the login cookie, and ``/auth/callback`` goes on only with it. A link's and a provider
test's callback also need the starter's own console session. A refused callback lands on
``/sign-in?problem=expired-token`` and signs in, links and records nobody.

Each scenario is an attack on a real server, Keycloak and PostgreSQL: Ben keeps the callback URL, or the provider's
authorization URL, of a sign-in he started in his own browser, and Ana's browser completes it. In two of them he also
copies his login cookie into Ana's browser, so only the console-session check stands in the way.
"""

from __future__ import annotations

from http.cookiejar import Cookie
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx
import pytest

from e2e.harness.console import SESSION_COOKIES, own_browser
from e2e.harness.keycloak import decode_jwt_claims, plant_cookie
from e2e.org_sign_in.conftest import BrokerDeployment
from e2e.org_sign_in.realms import EmulationRealm, provider_sign_in
from e2e.org_sign_in.test_connector_broker import _authorize, _tokens
from e2e.org_sign_in.txt_dns import TxtServer
from e2e.org_sign_in.world import (
    Organization,
    OrgConsole,
    OrgMember,
    account_of,
    add_provider,
    entra_on,
    entra_settings,
    entries,
    follow_link,
    send_links,
    start_test,
)

REFUSED = "expired-token"
LOGIN_COOKIES = ("baton_login", "__Host-baton_login")


def kept_callback(server_url: str, realm: EmulationRealm, username: str, **login: str) -> str:
    """Ben, in a browser of his own, starts a sign-in, signs in at ``realm`` as himself, and keeps the callback URL
    (his code and state) instead of following it."""
    with own_browser() as client:
        return kept_callback_in(client, server_url, realm, username, **login)


def kept_callback_in(client: httpx.Client, server_url: str, realm: EmulationRealm, username: str, **login: str) -> str:
    """``kept_callback`` in ``client``, which keeps the sign-in's login cookie."""
    start = client.get(f"{server_url}/auth/login", params=login)
    assert start.status_code == 302, start.text[:300]
    authorization_url = urljoin(str(start.url), start.headers["location"])
    assert authorization_url.startswith(f"{realm.issuer}/"), authorization_url.split("?")[0]
    arrival = provider_sign_in(client, authorization_url, realm.person(username), stop_at=f"{server_url}/auth/callback")
    return arrival.url


def login_cookie(client: httpx.Client) -> Cookie | None:
    """The login cookie ``client`` holds: the browser secret of the sign-in it started last."""
    return next((cookie for cookie in client.cookies.jar if cookie.name in LOGIN_COOKIES), None)


def copy_login_cookie(source: httpx.Client, target: OrgConsole) -> None:
    """Ben plants the login cookie of his own browser in ``target``'s, as it is: same name, host and path."""
    cookie = login_cookie(source)
    assert cookie is not None, "the start set no login cookie"
    plant_cookie(target.client, cookie)


def opened(console: OrgConsole, url: str) -> str:
    """The browser opens ``url`` (a callback); answers where the callback sent it."""
    landing = console.client.get(url)
    assert landing.status_code in {302, 303}, f"/auth/callback answered {landing.status_code}: {landing.text[:300]}"
    return landing.headers.get("location", "")


def problem(location: str) -> str | None:
    parts = urlsplit(location)
    return parse_qs(parts.query).get("problem", [None])[0] if parts.path == "/sign-in" else None


def session_cookies(console: OrgConsole) -> dict[str, str]:
    return {cookie.name: str(cookie.value) for cookie in console.client.cookies.jar if cookie.name in SESSION_COOKIES}


def started_link(organization: Organization, key: str, operator: EmulationRealm) -> tuple[str, OrgConsole]:
    """``key`` follows the link the admin sent: signs in the old way with it and starts it. Answers the provider's
    authorization URL, which ``key`` does not follow, and ``key``'s browser, which holds the link's login cookie."""
    member = organization.members[key]
    link = send_links(organization, key)[key]
    browser = OrgConsole(organization.server_url)
    assert browser.sign_in(operator, member.person, link=str(link["id"])).signed_in
    started = browser.api.call("startMyIdentityLink", path={"linkId": str(link["id"])}).expect(200).json()
    return str(started["authorization_url"]), browser


def read_test(admin: OrgMember, provider: dict[str, Any], started: dict[str, Any]) -> dict[str, Any]:
    """The provider test as its admin reads it (``getIdentityProviderTest``)."""
    path = {"providerId": str(provider["id"]), "testId": str(started["id"])}
    result: dict[str, Any] = admin.api.call("getIdentityProviderTest", path=path).expect(200).json()
    return result


def me(member: OrgMember) -> str:
    return str(member.api.call("getMe").expect(200).json()["member"]["id"])


# -- login CSRF --------------------------------------------------------------------------------------------------


@pytest.mark.criteria("AB-75")
def test_a_deployment_callback_opened_in_another_browser_signs_nobody_in(
    acme_org: Organization, operator_realm: EmulationRealm
) -> None:
    """Ben keeps the callback of his own sign-in at the deployment provider; Ana's signed-in browser opens it and
    stays Ana's."""
    ana = acme_org.members["ana"]
    planted = kept_callback(acme_org.server_url, operator_realm, "ben")
    cookies_before = session_cookies(ana.console)

    landing = opened(ana.console, planted)

    assert problem(landing) == REFUSED, landing
    assert session_cookies(ana.console) == cookies_before
    assert me(ana) == ana.id


@pytest.mark.criteria("AB-75")
def test_a_callback_refused_in_another_browser_is_used_up_for_its_starter_too(
    acme_org: Organization, operator_realm: EmulationRealm
) -> None:
    """Ana's browser opens Ben's kept callback and is refused. The refusal used Ben's sign-in up: his own browser,
    which holds its login cookie, opening the same callback is refused too, gets no session, and loses the cookie."""
    ana = acme_org.members["ana"]
    with own_browser() as ben_browser:
        planted = kept_callback_in(ben_browser, acme_org.server_url, operator_realm, "ben")
        assert problem(opened(ana.console, planted)) == REFUSED

        landing = ben_browser.get(planted)

        held = {cookie.name for cookie in ben_browser.cookies.jar}
    assert (landing.status_code, problem(landing.headers.get("location", ""))) == (302, REFUSED), landing.text[:300]
    assert held.isdisjoint(SESSION_COOKIES), sorted(held)
    assert held.isdisjoint(LOGIN_COOKIES), sorted(held)


@pytest.mark.criteria("AB-75")
def test_an_entra_callback_opened_in_another_browser_signs_nobody_in(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    """The same through Acme's Entra ID, where Ben's identity is linked: the callback of his Entra sign-in, opened in
    Ana's browser, leaves her browser Ana's."""
    entra_on(acme_org, entra_acme_realm, dns)
    ben, ana = acme_org.members["ben"], acme_org.members["ana"]
    assert follow_link(acme_org, "ben", send_links(acme_org, "ben")["ben"], entra_acme_realm).signed_in
    planted = kept_callback(
        acme_org.server_url,
        entra_acme_realm,
        account_of(entra_acme_realm, ben.person.email),
        login_hint=ben.person.email,
    )
    cookies_before = session_cookies(ana.console)

    landing = opened(ana.console, planted)

    assert problem(landing) == REFUSED, landing
    assert session_cookies(ana.console) == cookies_before
    assert me(ana) == ana.id


@pytest.mark.criteria("AB-75")
def test_a_planted_callback_gives_the_victims_connector_no_token_of_the_attackers_member(
    broker_deployment: BrokerDeployment, broker_acme: Organization, operator_realm: EmulationRealm
) -> None:
    """The chain: Ana's browser opens Ben's kept callback, then Ana connects Claude Code in that browser. Before the
    fix her browser held Ben's session, so the broker gave her connector a token of Ben's member without asking her
    to sign in. Her connector's token is hers."""
    ana = broker_acme.members["ana"]
    opened(ana.console, kept_callback(broker_deployment.server_url, operator_realm, "ben"))

    authorization = _authorize(broker_deployment, ana.console, operator_realm, "ana")

    claims = decode_jwt_claims(_tokens(broker_deployment, authorization)["access_token"])
    assert claims["baton_member"] == ana.id


# -- identity-link CSRF ------------------------------------------------------------------------------------------


@pytest.mark.criteria("AB-76")
def test_a_link_url_completed_in_another_persons_browser_links_nobody(
    acme_org: Organization, entra_acme_realm: EmulationRealm, operator_realm: EmulationRealm, dns: TxtServer
) -> None:
    """Ben starts the link the admin sent him and sends the provider's authorization URL to Ana, who signs in at
    Entra ID as herself in her own browser. Nobody is linked, and her browser stays Ana's."""
    entra_on(acme_org, entra_acme_realm, dns)
    ana = acme_org.members["ana"]
    authorization_url, _ = started_link(acme_org, "ben", operator_realm)
    ben_before, ana_before = acme_org.links_of("ben"), acme_org.links_of("ana")

    outcome = ana.console.through_provider(
        entra_acme_realm, entra_acme_realm.person(account_of(entra_acme_realm, ana.person.email)), authorization_url
    )

    assert outcome.problem == REFUSED, outcome.landing
    assert acme_org.links_of("ben") == ben_before
    assert acme_org.links_of("ana") == ana_before
    assert me(ana) == ana.id


@pytest.mark.criteria("AB-76")
def test_a_link_url_completed_with_the_starters_login_cookie_in_another_persons_browser_links_nobody(
    acme_org: Organization, entra_acme_realm: EmulationRealm, operator_realm: EmulationRealm, dns: TxtServer
) -> None:
    """Ben also copies his link's login cookie into Ana's browser, so the callback comes from the browser the link
    names. Her console session is Ana's, not Ben's: nobody is linked and nothing is journaled as linked."""
    entra_on(acme_org, entra_acme_realm, dns)
    omar, ana = acme_org.admin, acme_org.members["ana"]
    authorization_url, ben_browser = started_link(acme_org, "ben", operator_realm)
    copy_login_cookie(ben_browser.client, ana.console)
    ben_before, ana_before = acme_org.links_of("ben"), acme_org.links_of("ana")
    seen = {entry["id"] for entry in entries(omar.api)}

    outcome = ana.console.through_provider(
        entra_acme_realm, entra_acme_realm.person(account_of(entra_acme_realm, ana.person.email)), authorization_url
    )

    assert outcome.problem == REFUSED, outcome.landing
    assert (acme_org.links_of("ben"), acme_org.links_of("ana")) == (ben_before, ana_before)
    assert "member.identity_linked" not in [entry["type"] for entry in entries(omar.api) if entry["id"] not in seen]
    assert me(ana) == ana.id


# -- the provider test -------------------------------------------------------------------------------------------


@pytest.mark.criteria("AB-76")
def test_a_provider_test_completed_in_another_persons_browser_records_nothing(
    acme_org: Organization, entra_acme_realm: EmulationRealm
) -> None:
    """Omar starts a test of Acme's Entra ID and Ana completes its authorization URL in her own browser: the test
    keeps waiting for a sign-in, with nothing of Ana's in it."""
    omar, ana = acme_org.admin, acme_org.members["ana"]
    provider = add_provider(omar, **entra_settings(entra_acme_realm))
    started = start_test(omar, provider)
    seen = {entry["id"] for entry in entries(omar.api)}

    outcome = ana.console.through_provider(
        entra_acme_realm, entra_acme_realm.person("ana@acme.example"), str(started["authorization_url"])
    )

    result = read_test(omar, provider, started)
    assert outcome.problem == REFUSED, outcome.landing
    assert (result["state"], result.get("arrived")) == ("waiting_for_sign_in", None)
    assert "identity_provider.tested" not in [entry["type"] for entry in entries(omar.api) if entry["id"] not in seen]


@pytest.mark.criteria("AB-76")
def test_a_provider_test_completed_with_the_admins_login_cookie_in_another_persons_browser_records_nothing(
    acme_org: Organization, entra_acme_realm: EmulationRealm
) -> None:
    """Omar's test's login cookie is copied into Ana's browser too: her console session is not Omar's, so the test
    still keeps waiting for a sign-in, with nothing of Ana's in it."""
    omar, ana = acme_org.admin, acme_org.members["ana"]
    provider = add_provider(omar, **entra_settings(entra_acme_realm))
    started = start_test(omar, provider)
    copy_login_cookie(omar.console.client, ana.console)
    seen = {entry["id"] for entry in entries(omar.api)}

    outcome = ana.console.through_provider(
        entra_acme_realm, entra_acme_realm.person("ana@acme.example"), str(started["authorization_url"])
    )

    result = read_test(omar, provider, started)
    assert outcome.problem == REFUSED, outcome.landing
    assert (result["state"], result.get("arrived")) == ("waiting_for_sign_in", None)
    assert "identity_provider.tested" not in [entry["type"] for entry in entries(omar.api) if entry["id"] not in seen]
