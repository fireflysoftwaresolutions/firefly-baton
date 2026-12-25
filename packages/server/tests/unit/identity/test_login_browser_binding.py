"""A sign-in goes on only in the browser that started it (login CSRF): the callback requires the attempt's login
cookie, and a link's or a provider test's callback also requires the console session of the attempt's member.

Each test plays the attack the red team proved: an attacker starts a sign-in, keeps the callback (or the provider
URL) and has it opened in another person's browser."""

from __future__ import annotations

import uuid
from typing import Any, cast

import pytest

from baton_server.identity.application.handlers import CompleteConsoleLoginHandler
from baton_server.identity.application.messages import CompleteConsoleLogin
from baton_server.identity.application.org_sign_in import ProviderSignedIn, ProviderSignIn
from baton_server.identity.application.provider_tests import ProviderTestCallbacks
from baton_server.identity.application.views import SignedInView, TestedView
from baton_server.identity.domain.console import ConsoleSession, LoginAttempt, LoginPurpose, secret_hash
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus
from baton_server.shared.kernel.errors import Unauthorized
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.identity.fakes import ConsoleSessions, Organizations, deployment_identity
from packages.server.tests.unit.identity.test_console_login import ISSUER, ORG, World
from packages.server.tests.unit.shared.clock import START

ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e01")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e02")
PROVIDER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e03")
TARGET = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e04")


class Signs:
    """The organization provider's callback steps; ``completed`` names what signed in or linked."""

    def __init__(self) -> None:
        self.completed: list[str] = []

    async def under_way(self, attempt: LoginAttempt) -> Any:
        return attempt

    async def exchange(self, under_way: Any, code: str, iss: str | None) -> dict[str, Any]:
        return {"sub": "oid-of-whoever-signed-in"}

    async def _signed(self, kind: str, member_id: uuid.UUID) -> ProviderSignedIn:
        self.completed.append(kind)
        session, cookie, csrf = ConsoleSession.open(
            org_id=ORG,
            session_id=uuid.uuid4(),
            member_id=member_id,
            baton_session_id=uuid.uuid4(),
            now=START,
            auth_time=START,
        )
        return ProviderSignedIn(session, cookie, csrf, "/", None)

    async def complete_link(self, under_way: LoginAttempt, claims: Any, *, replaces: uuid.UUID | None) -> Any:
        assert under_way.member_id is not None
        return await self._signed("link", under_way.member_id)

    async def complete(self, under_way: LoginAttempt, claims: Any, *, replaces: uuid.UUID | None) -> Any:
        return await self._signed("sign_in", BEN)

    async def record_refusal(self, attempt: LoginAttempt, refused: Any, org_id: uuid.UUID | None) -> None:
        return None


class ProviderTests:
    """A provider test's callback steps; ``recorded`` keeps the claims each recorded result kept."""

    def __init__(self) -> None:
        self.recorded: list[Any] = []

    async def under_way(self, attempt: LoginAttempt) -> Any:
        return attempt

    async def exchange(self, under_way: Any, code: str, iss: str | None) -> dict[str, Any]:
        return {"email": "ana@acme.example"}

    async def record(self, under_way: LoginAttempt, claims: Any, failure: Any) -> uuid.UUID:
        self.recorded.append(claims)
        return under_way.target_id or uuid.uuid4()


def _handler(
    world: World, signs: Signs | None = None, tests: ProviderTests | None = None
) -> CompleteConsoleLoginHandler:
    return CompleteConsoleLoginHandler(
        world.service,
        Organizations(world.state),
        ConsoleSessions(world.state),
        provider_tests=cast("ProviderTestCallbacks", tests),
        provider_sign_in=cast("ProviderSignIn", signs),
    )


async def _started(world: World) -> tuple[str, str]:
    """A deployment provider sign-in of the member ``sub-ana`` names, started in that person's browser: its state and
    its login cookie."""
    member = Member(
        org_id=ORG,
        id=ANA,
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
    started = await world.service.start("/board")
    state = started.location.split("state=")[1].split("&")[0]
    world.provider.claims = world.claims(world.attempts.rows[state].nonce)
    return state, started.browser


def _session_of(world: World, member_id: uuid.UUID) -> str:
    """A live console session of ``member_id`` in this browser: its cookie."""
    session, cookie, _ = ConsoleSession.open(
        org_id=ORG,
        session_id=uuid.uuid4(),
        member_id=member_id,
        baton_session_id=uuid.uuid4(),
        now=START,
        auth_time=START,
    )
    world.state.console[session.id] = session
    return cookie


async def _bound(world: World, purpose: LoginPurpose, member_id: uuid.UUID) -> LoginAttempt:
    """An organization provider's link or test attempt of ``member_id``, started in their browser."""
    attempt = LoginAttempt.start(
        return_to=None,
        now=START,
        purpose=purpose,
        org_id=ORG,
        provider_id=PROVIDER,
        member_id=member_id,
        target_id=TARGET,
    )
    await world.attempts.put(attempt)
    return attempt


async def test_a_callback_opened_in_another_browser_signs_nobody_in_and_uses_the_attempt_up() -> None:
    world = World()
    state, attackers_cookie = await _started(world)
    handler = _handler(world)

    with pytest.raises(Unauthorized):
        await handler.do_handle(CompleteConsoleLogin("req-1", "code-1", state, browser=None))

    assert world.state.console == {}
    assert state not in world.attempts.rows
    with pytest.raises(Unauthorized):
        await handler.do_handle(CompleteConsoleLogin("req-2", "code-1", state, browser=attackers_cookie))


async def test_the_login_cookie_of_another_sign_in_does_not_open_this_one() -> None:
    world = World()
    state, _ = await _started(world)
    victims = await world.service.start("/")

    with pytest.raises(Unauthorized):
        await _handler(world).do_handle(CompleteConsoleLogin("req-1", "code-1", state, browser=victims.browser))

    assert world.state.console == {}


async def test_the_browser_that_started_the_sign_in_signs_in() -> None:
    world = World()
    state, cookie = await _started(world)

    signed = await _handler(world).do_handle(CompleteConsoleLogin("req-1", "code-1", state, browser=cookie))

    assert isinstance(signed, SignedInView)
    (session,) = world.state.console.values()
    assert session.session_hash == secret_hash(signed.cookie)


async def test_a_provider_error_without_the_login_cookie_leaves_the_attempt_alone() -> None:
    world = World()
    state, cookie = await _started(world)
    handler = _handler(world)

    with pytest.raises(Unauthorized):
        await handler.do_handle(CompleteConsoleLogin("req-1", "", state, browser=None, error="access_denied"))

    assert state in world.attempts.rows
    signed = await handler.do_handle(CompleteConsoleLogin("req-2", "code-1", state, browser=cookie))
    assert isinstance(signed, SignedInView)


async def test_a_link_url_completed_in_another_persons_browser_links_nobody() -> None:
    world = World()
    signs = Signs()
    attempt = await _bound(world, LoginPurpose.LINK, BEN)
    anas_session = _session_of(world, ANA)

    with pytest.raises(Unauthorized):
        await _handler(world, signs).do_handle(
            CompleteConsoleLogin("req-1", "code-1", attempt.state, browser=None, replaces_cookie=anas_session)
        )
    assert signs.completed == []


async def test_a_link_completes_only_in_its_own_members_console_session() -> None:
    world = World()
    signs = Signs()
    handler = _handler(world, signs)
    taken = await _bound(world, LoginPurpose.LINK, BEN)
    command = CompleteConsoleLogin(
        "req-1", "code-1", taken.state, browser=taken.browser_secret, replaces_cookie=_session_of(world, ANA)
    )

    with pytest.raises(Unauthorized):
        await handler.do_handle(command)
    assert signs.completed == []

    own = await _bound(world, LoginPurpose.LINK, BEN)
    signed = await handler.do_handle(
        CompleteConsoleLogin(
            "req-3", "code-1", own.state, browser=own.browser_secret, replaces_cookie=_session_of(world, BEN)
        )
    )
    assert isinstance(signed, SignedInView)
    assert signs.completed == ["link"]


async def test_a_provider_test_records_only_for_the_admin_who_started_it() -> None:
    world = World()
    tests = ProviderTests()
    handler = _handler(world, tests=tests)
    elsewhere = await _bound(world, LoginPurpose.TEST, BEN)

    with pytest.raises(Unauthorized):
        await handler.do_handle(CompleteConsoleLogin("req-1", "code-1", elsewhere.state, browser=None))
    shared = await _bound(world, LoginPurpose.TEST, BEN)
    with pytest.raises(Unauthorized):
        await handler.do_handle(
            CompleteConsoleLogin(
                "req-2", "code-1", shared.state, browser=shared.browser_secret, replaces_cookie=_session_of(world, ANA)
            )
        )
    assert tests.recorded == []

    own = await _bound(world, LoginPurpose.TEST, BEN)
    tested = await handler.do_handle(
        CompleteConsoleLogin(
            "req-3", "code-1", own.state, browser=own.browser_secret, replaces_cookie=_session_of(world, BEN)
        )
    )
    assert isinstance(tested, TestedView)
    assert tests.recorded == [{"email": "ana@acme.example"}]


async def test_a_link_does_not_complete_in_an_ended_console_session_of_its_own_member() -> None:
    world = World()
    signs = Signs()
    attempt = await _bound(world, LoginPurpose.LINK, BEN)
    bens_cookie = _session_of(world, BEN)
    (bens_session,) = world.state.console.values()
    bens_session.end(START)

    with pytest.raises(Unauthorized):
        await _handler(world, signs).do_handle(
            CompleteConsoleLogin(
                "req-1", "code-1", attempt.state, browser=attempt.browser_secret, replaces_cookie=bens_cookie
            )
        )
    assert signs.completed == []


def test_an_attempt_stored_before_browser_binding_matches_no_browser() -> None:
    """An attempt kept before ``console_login_attempts.browser_hash`` existed has none: no login cookie opens it."""
    stored = LoginAttempt("state-1", "nonce-1", "verifier-1", "/board", START)
    cookie = LoginAttempt.start(return_to="/board", now=START).browser_secret

    assert stored.browser_hash is None
    assert not stored.started_in(cookie)
