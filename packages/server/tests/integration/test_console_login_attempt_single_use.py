"""A refused console callback uses its login attempt up on PostgreSQL (C-BE-03, login CSRF).

The callback takes the attempt in a resolver unit that commits, and checks it (expiry, a broker handle, the
browser's login cookie) only after that: pyfly's transaction template rolls a unit back on any exception, so a
refusal raised in the taking unit would bring the deleted row back and leave the attempt usable. An in-memory store
cannot roll back, so only the real store proves it."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest

from baton_server.identity.adapters.persistence.identity import SqlLoginAttempts
from baton_server.identity.application.handlers import CompleteConsoleLoginHandler
from baton_server.identity.application.messages import CompleteConsoleLogin
from baton_server.identity.domain.broker import broker_request
from baton_server.identity.domain.console import LOGIN_LIFETIME, LoginAttempt, LoginPurpose
from baton_server.shared.kernel.errors import Unauthorized
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.units import in_unit, slice_of
from packages.server.tests.unit.identity.fakes import ConsoleSessions, Organizations
from packages.server.tests.unit.identity.test_broker import KEYCLOAK, _params
from packages.server.tests.unit.identity.test_console_login import World
from packages.server.tests.unit.shared.clock import START

RESOLVER = TransactionSettings.resolver("login-attempt-single-use")


@pytest.fixture
async def attempts(baton: Any) -> AsyncIterator[SqlLoginAttempts]:
    async with slice_of(baton, SqlLoginAttempts, pool_size=2):
        yield SqlLoginAttempts()


async def _stored(baton: Any, state: str) -> int:
    async with baton.connect() as connection:
        return await connection.fetchval(
            "SELECT count(*) FROM baton.console_login_attempts WHERE state_hash = $1",
            hashlib.sha256(state.encode()).digest(),
        )


def _handler(world: World) -> CompleteConsoleLoginHandler:
    return CompleteConsoleLoginHandler(world.service, Organizations(world.state), ConsoleSessions(world.state))


async def _started(world: World) -> tuple[str, str]:
    """A deployment provider sign-in started in the person's browser and stored in PostgreSQL: its state and its
    login cookie."""
    started = await in_unit(RESOLVER, lambda: world.service.start("/board"), journal=False)
    return started.location.split("state=")[1].split("&")[0], started.browser


async def _another_browser(world: World) -> str:
    """The login cookie of another sign-in: a well-formed secret that is not this attempt's."""
    other = await in_unit(RESOLVER, lambda: world.service.start("/"), journal=False)
    return other.browser


Refusal = Callable[[World, SqlLoginAttempts], Awaitable[CompleteConsoleLogin]]


async def _wrong_cookie(world: World, store: SqlLoginAttempts) -> CompleteConsoleLogin:
    state, _ = await _started(world)
    return CompleteConsoleLogin("req-1", "code-1", state, browser=await _another_browser(world))


async def _no_cookie(world: World, store: SqlLoginAttempts) -> CompleteConsoleLogin:
    state, _ = await _started(world)
    return CompleteConsoleLogin("req-1", "code-1", state, browser=None)


async def _provider_error_with_a_wrong_cookie(world: World, store: SqlLoginAttempts) -> CompleteConsoleLogin:
    state, _ = await _started(world)
    return CompleteConsoleLogin("req-1", "", state, browser=await _another_browser(world), error="access_denied")


async def _expired(world: World, store: SqlLoginAttempts) -> CompleteConsoleLogin:
    state, own_cookie = await _started(world)
    world.clock.advance(seconds=LOGIN_LIFETIME.total_seconds() + 1)
    return CompleteConsoleLogin("req-1", "code-1", state, browser=own_cookie)


async def _broker_handle(world: World, store: SqlLoginAttempts) -> CompleteConsoleLogin:
    request, _ = broker_request(_params(), redirect_uri=KEYCLOAK)
    attempt = LoginAttempt.start(
        return_to="/auth/broker/authorize", now=START, purpose=LoginPurpose.BROKER, broker_request=request
    )
    await in_unit(RESOLVER, lambda: store.put(attempt), journal=False)
    return CompleteConsoleLogin("req-1", "code-1", attempt.state, browser=attempt.state)


@pytest.mark.parametrize(
    "refusal",
    [_wrong_cookie, _no_cookie, _provider_error_with_a_wrong_cookie, _expired, _broker_handle],
    ids=["another-browsers-cookie", "no-login-cookie", "provider-error-another-cookie", "expired", "broker-handle"],
)
async def test_a_refused_callback_leaves_no_attempt_behind(
    baton: Any, attempts: SqlLoginAttempts, refusal: Refusal
) -> None:
    world = World(attempts=attempts)
    command = await refusal(world, attempts)
    assert await _stored(baton, command.state) == 1

    with pytest.raises(Unauthorized):
        await _handler(world).do_handle(command)

    assert await _stored(baton, command.state) == 0
