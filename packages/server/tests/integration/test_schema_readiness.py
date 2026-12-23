"""Readiness while the database's migrations are behind the code (ADR 0037 decision 1), on a database of its own in
the integration suite's PostgreSQL 17: down below the code's revision, up at it and above it, and down when the
database does not answer within a second."""

import time
from collections.abc import Callable

import pytest

from baton_server.shared.persistence.schema_readiness import SCHEMA_REVISION, SchemaReadiness
from packages.server.tests.integration.conftest import BatonDatabase
from packages.server.tests.integration.units import slice_of

BEFORE, AFTER = f"{int(SCHEMA_REVISION) - 1:04d}", f"{int(SCHEMA_REVISION) + 1:04d}"


@pytest.fixture
def database(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    return database_factory("baton_schema")


async def test_readiness_is_down_while_the_migrations_are_behind_the_code_and_up_at_or_past_it(
    database: BatonDatabase,
) -> None:
    seen = {}
    async with slice_of(database, SchemaReadiness, pool_size=2) as context:
        readiness = context.get_bean(SchemaReadiness)
        for revision in (SCHEMA_REVISION, BEFORE, AFTER):
            async with database.connect() as superuser:
                await superuser.execute("UPDATE baton.alembic_version SET version_num = $1", revision)
            seen[revision] = await readiness.health()
    assert (seen[SCHEMA_REVISION].status, seen[SCHEMA_REVISION].details["database"]) == ("UP", SCHEMA_REVISION)
    assert (seen[BEFORE].status, seen[BEFORE].details["database"], seen[BEFORE].details["code"]) == (
        "DOWN",
        BEFORE,
        SCHEMA_REVISION,
    )
    assert seen[AFTER].status == "UP"


async def test_readiness_is_down_when_the_database_does_not_answer_within_a_second(database: BatonDatabase) -> None:
    """pyfly runs the health checks one after another and gives none a timeout: a read that hangs would hold its
    pool connection, and every probe behind it, until the database answered."""
    async with slice_of(database, SchemaReadiness, pool_size=2) as context:
        readiness = context.get_bean(SchemaReadiness)
        async with database.connect() as superuser, superuser.transaction():
            # the read waits on this lock until the runtime role's lock_timeout of 2 s
            await superuser.execute("LOCK TABLE baton.alembic_version IN ACCESS EXCLUSIVE MODE")
            started = time.monotonic()
            health = await readiness.health()
            waited = time.monotonic() - started
    assert (health.status, health.details) == (
        "DOWN",
        {"reason": "the database did not answer within 1 s", "code": SCHEMA_REVISION},
    )
    assert waited < 1.9  # the probe answered at its own timeout, before the lock timeout would have
