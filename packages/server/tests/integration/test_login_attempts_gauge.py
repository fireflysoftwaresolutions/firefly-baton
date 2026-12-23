"""``baton_sign_in_attempts_held`` on PostgreSQL 17: the scheduled count reads the login attempts exactly as the trigger
``console_login_attempts_cap`` counts them, so the gauge shows 1,000 when the next sign-in start is refused, and an
attempt older than 10 minutes counts for neither.

The count is deployment-wide, so the test has a database of its own: other tests write login attempts in the
suite's shared one.
"""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator, Callable

import asyncpg
import pytest
from pyfly.observability.metrics import MetricsRegistry

from baton_server.shared.observability.metrics import SIGN_IN_ATTEMPTS_HELD, BatonMetrics
from baton_server.shared.observability.sign_in import SignInAttemptsGauge
from baton_server.shared.persistence.login_attempts import HeldLoginAttempts
from packages.server.tests.integration.conftest import BatonDatabase
from packages.server.tests.integration.units import slice_of

ATTEMPTS = (
    "INSERT INTO baton.console_login_attempts (state_hash, nonce, code_verifier) "
    "SELECT sha256(convert_to($1 || g, 'UTF8')), repeat('n', 22), repeat('v', 43) FROM generate_series(1, $2) g"
)


@pytest.fixture(scope="module")
def own_database(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    return database_factory("baton_login_attempts")


@pytest.fixture
async def gauge(own_database: BatonDatabase) -> AsyncIterator[SignInAttemptsGauge]:
    async with slice_of(own_database, HeldLoginAttempts, pool_size=2) as context:
        yield SignInAttemptsGauge(context.get_bean(HeldLoginAttempts), BatonMetrics(MetricsRegistry()))
    async with own_database.connect() as connection:
        await connection.execute("DELETE FROM baton.console_login_attempts")


async def test_the_gauge_reads_what_the_cap_counts_up_to_the_attempt_it_refuses(
    own_database: BatonDatabase, gauge: SignInAttemptsGauge
) -> None:
    async with own_database.connect("baton_app") as connection:
        await connection.execute(ATTEMPTS, "ended", 2)
    async with own_database.connect() as connection, connection.transaction():
        await connection.execute(
            "UPDATE baton.console_login_attempts SET created_at = now() - interval '10 minutes 1 second'"
        )
    async with own_database.connect("baton_app") as connection:
        await connection.execute(ATTEMPTS, "held", 1000)
        with pytest.raises(asyncpg.ProgramLimitExceededError, match="too many console sign-in attempts"):
            await connection.execute(
                "INSERT INTO baton.console_login_attempts (state_hash, nonce, code_verifier) "
                "VALUES ($1, repeat('n', 22), repeat('v', 43))",
                hashlib.sha256(b"one more").digest(),
            )

    assert await gauge.count() == 1000
    assert BatonMetrics.sample(SIGN_IN_ATTEMPTS_HELD.name) == 1000.0
