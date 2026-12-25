"""The login cookie over HTTP: ``/auth/login`` binds the sign-in to the browser that started it, and
``/auth/callback`` goes on only with that cookie (login CSRF), through pyfly's controllers and buses."""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

import pytest
from pyfly.testing import PyFlyTestClient
from pyfly.testing.client import TestResponse

from baton_server.configuration import BatonProperties
from baton_server.identity.adapters.web.auth import AuthController
from baton_server.identity.application.console_login import ConsoleLoginService
from baton_server.identity.application.handlers import CompleteConsoleLoginHandler, StartConsoleLoginHandler
from baton_server.identity.application.ports import ConsoleSessionStore, OrganizationRepository, PendingSignInStore
from baton_server.identity.domain.console import secret_hash
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.identity.fakes import ConsoleSessions, Organizations, deployment_identity
from packages.server.tests.unit.identity.test_console_login import ISSUER, ORG
from packages.server.tests.unit.identity.test_console_login import World as SignInWorld
from packages.server.tests.unit.shared.clock import START
from packages.server.tests.web.support import web_client

_COOKIE = re.compile(r"(?:^|, )([A-Za-z_][\w-]*)=([^;]*)((?:;[^,]*(?:, \d\d [A-Z][a-z]{2} [^;]*)?)*)")


@dataclass
class Browser:
    client: PyFlyTestClient
    world: SignInWorld


async def _browser(public_url: str) -> AsyncIterator[Browser]:
    """Ana is an active member of Acme, the deployment's one organization, served at ``public_url``; her deployment
    provider identity is linked, as the backfill of ``member_identities`` links it."""
    world = SignInWorld()
    member = Member(
        org_id=ORG,
        id=uuid.uuid4(),
        kind=MemberKind.PERSON,
        status=MemberStatus.ACTIVE,
        org_role=OrgRole.MEMBER,
        display_name="Ana",
        created_at=START,
        email="ana@example.org",
        oidc_issuer=ISSUER,
        oidc_subject="sub-ana",
    )
    world.state.members[member.id] = member
    linked = deployment_identity(member)
    world.state.identities[linked.id] = linked
    overrides = {
        ConsoleLoginService: world.service,
        OrganizationRepository: Organizations(world.state),
        ConsoleSessionStore: ConsoleSessions(world.state),
        PendingSignInStore: world.pending,
        BatonProperties: BatonProperties.model_validate({"profile": "test", "public_url": public_url}),
    }
    beans = (AuthController, StartConsoleLoginHandler, CompleteConsoleLoginHandler)
    async with web_client(*beans, callers={}, overrides=overrides) as client:
        yield Browser(client, world)


@pytest.fixture
async def browser() -> AsyncIterator[Browser]:
    async for started in _browser("http://127.0.0.1:8080"):
        yield started


@pytest.fixture
async def https_browser() -> AsyncIterator[Browser]:
    async for started in _browser("https://baton.example.org"):
        yield started


def _cookies(response: TestResponse) -> dict[str, tuple[str, str]]:
    header = response.headers.get("set-cookie", "")
    return {name: (value, flags) for name, value, flags in _COOKIE.findall(header)}


def assert_only_the_login_cookie_cleared(response: TestResponse) -> None:
    """A refused callback opens no session: the one cookie it sets is the login cookie's deletion."""
    cookies = _cookies(response)
    assert list(cookies) == ["baton_login"], cookies
    assert "Max-Age=0" in cookies["baton_login"][1]


def _login(browser: Browser) -> tuple[str, TestResponse]:
    """Start a sign-in and sign in at the provider: the state of the callback URL, and ``/auth/login``'s answer."""
    response = browser.client.get("/auth/login?return_to=/board", follow_redirects=False)
    assert response.status_code == 302, response.body
    state = parse_qs(urlsplit(response.headers["location"]).query)["state"][0]
    browser.world.provider.claims = browser.world.claims(browser.world.attempts.rows[state].nonce)
    return state, response


def test_login_sets_an_http_only_lax_cookie_whose_hash_the_attempt_keeps(browser: Browser) -> None:
    state, response = _login(browser)

    secret, flags = _cookies(response)["baton_login"]
    assert "HttpOnly" in flags
    assert "SameSite=lax" in flags
    assert "Path=/" in flags
    assert "Max-Age=600" in flags
    assert browser.world.attempts.rows[state].browser_hash == secret_hash(secret)


def test_a_callback_url_opened_in_another_browser_opens_no_session(browser: Browser) -> None:
    state, _ = _login(browser)

    # Another browser: its own cookies only, none of them the login cookie of this sign-in.
    landing = browser.client.get(
        f"/auth/callback?code=c1&state={state}", headers={"Cookie": "baton_session=x"}, follow_redirects=False
    )

    assert landing.status_code == 302
    assert landing.headers["location"] == "/sign-in?problem=expired-token"
    assert "baton_session" not in _cookies(landing)
    assert browser.world.state.console == {}
    assert state not in browser.world.attempts.rows


def test_the_starting_browser_signs_in_and_its_login_cookie_is_cleared(browser: Browser) -> None:
    state, _ = _login(browser)

    landing = browser.client.get(f"/auth/callback?code=c1&state={state}", follow_redirects=False)

    assert landing.status_code == 302
    assert landing.headers["location"] == "/board"
    cookies = _cookies(landing)
    (session,) = browser.world.state.console.values()
    assert session.session_hash == secret_hash(cookies["baton_session"][0])
    assert "Max-Age=0" in cookies["baton_login"][1]


def test_a_refused_callback_clears_the_login_cookie(browser: Browser) -> None:
    _login(browser)

    landing = browser.client.get("/auth/callback?code=c1&state=forged-state", follow_redirects=False)

    assert landing.headers["location"] == "/sign-in?problem=expired-token"
    assert_only_the_login_cookie_cleared(landing)


def test_on_an_https_origin_the_login_cookie_is_secure_under_the_host_prefix_and_the_callback_reads_it(
    https_browser: Browser,
) -> None:
    state, response = _login(https_browser)

    cookies = _cookies(response)
    secret, flags = cookies["__Host-baton_login"]
    assert "Secure" in flags
    assert "Path=/" in flags
    assert "baton_login" not in cookies
    assert https_browser.world.attempts.rows[state].browser_hash == secret_hash(secret)

    # The test client sends no Secure cookie over plain HTTP, so the browser's cookie goes in by hand.
    landing = https_browser.client.get(
        f"/auth/callback?code=c1&state={state}",
        headers={"Cookie": f"__Host-baton_login={secret}"},
        follow_redirects=False,
    )

    assert landing.headers["location"] == "/board"
    (session,) = https_browser.world.state.console.values()
    assert session.session_hash == secret_hash(_cookies(landing)["__Host-baton_session"][0])
