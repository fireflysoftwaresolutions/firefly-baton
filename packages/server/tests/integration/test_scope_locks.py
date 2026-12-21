"""Advisory locks: claim scopes in ascending key order, the dependency lock, the live lock, the decision time and
the database clock.
"""

from __future__ import annotations

import asyncio
import random
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.core.config import Config
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.data.relational.sqlalchemy.transaction_manager import SqlAlchemyTransactionManager
from pyfly.data.transaction import TransactionTemplate
from sqlalchemy import text

from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from baton_server.shared.persistence.locks import ScopeLocks
from baton_server.shared.persistence.retry import RetryPolicy, sqlstate
from baton_server.shared.persistence.session import ambient_session
from baton_server.shared.persistence.settings import TransactionSettingsCustomizer
from baton_server.shared.persistence.unit_of_work import PostgresUnitOfWork


@pytest.fixture
async def unit_of_work(baton: Any) -> AsyncIterator[PostgresUnitOfWork]:
    config = Config(
        {"pyfly": {"data": {"relational": {"url": baton.url("baton_app", driver="asyncpg"), "pool": {"size": 25}}}}}
    )
    registry = DataSourceRegistry(config)
    registry.add_customizer(TransactionSettingsCustomizer())
    yield PostgresUnitOfWork(
        TransactionTemplate(SqlAlchemyTransactionManager(registry.primary)), retry=RetryPolicy(delays=())
    )
    await registry.close()


async def test_scope_keys_are_the_keys_the_claims_table_accepts(
    unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    scopes = [f"path:{organization.source_id}", "named:deploy:prod", f"item:{uuid.uuid4()}"]

    async def work() -> tuple[dict[str, int], dict[str, int]]:
        locked = await ScopeLocks().lock(organization.id, scopes)
        rows = await ambient_session().execute(
            text(
                "SELECT s, hashtextextended('baton:claim-scope:' || :org || ':' || s, 0) "
                "FROM unnest(CAST(:s AS text[])) s"
            ),
            {"org": str(organization.id), "s": scopes},
        )
        return locked.keys, {row[0]: row[1] for row in rows}

    keys, expected = await unit_of_work.run(TransactionSettings.system(organization.id, "t"), work)
    assert keys == expected


async def test_a_scope_stays_locked_until_its_transaction_ends(
    baton: Any, unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    scope = f"path:{organization.source_id}"
    observed: dict[str, bool] = {}

    async def work() -> int:
        locked = await ScopeLocks().lock(organization.id, [scope])
        key = locked.keys[scope]
        async with baton.connect("baton_app") as other:
            observed["during"] = await other.fetchval("SELECT pg_try_advisory_xact_lock($1)", key)
        return key

    key = await unit_of_work.run(TransactionSettings.system(organization.id, "t"), work)
    async with baton.connect("baton_app") as other:
        observed["after"] = await other.fetchval("SELECT pg_try_advisory_xact_lock($1)", key)
    assert observed == {"during": False, "after": True}


async def test_requests_naming_scopes_in_any_order_never_deadlock(
    unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    scopes = [f"named:pair:{organization.id}:{n}" for n in range(6)]
    failures: list[str | None] = []

    async def request(order: list[str]) -> None:
        async def work() -> None:
            await ScopeLocks().lock(organization.id, order)
            await ambient_session().execute(text("SELECT pg_sleep(0.001)"))

        try:
            await unit_of_work.run(TransactionSettings.system(organization.id, "pair"), work)
        except Exception as error:
            failures.append(sqlstate(error))

    rng = random.Random(11)  # noqa: S311 - seeded test data, not a secret
    orders = [rng.sample(scopes, len(scopes)) for _ in range(200)]
    for start in range(0, len(orders), 20):
        await asyncio.gather(*(request(order) for order in orders[start : start + 20]))
    assert failures == []


async def blocked_on_an_advisory_lock(baton: Any) -> None:
    """Return once some transaction waits for an advisory lock (each poll is one round trip)."""
    async with baton.connect() as observer:
        for _ in range(5000):
            if await observer.fetchval("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"):
                return
    raise AssertionError("no transaction ever waited for the scope lock")


async def test_the_decision_time_is_read_after_the_locks_are_held(
    baton: Any, unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    scope = f"named:decision:{organization.id}"
    first_holds = asyncio.Event()
    release = asyncio.Event()
    times: dict[str, Any] = {}

    async def holder() -> None:
        await ScopeLocks().lock(organization.id, [scope])
        first_holds.set()
        await release.wait()
        times["released"] = (await ambient_session().execute(text("SELECT clock_timestamp()"))).scalar()

    async def waiter() -> None:
        times["started"] = await PostgresDatabaseClock().now()
        locked = await ScopeLocks().lock(organization.id, [scope])
        times["decided"] = locked.decided_at
        times["clock"] = await PostgresDatabaseClock().decision_time()

    settings = TransactionSettings.system(organization.id, "decision")
    holding = asyncio.create_task(unit_of_work.run(settings, holder))
    await first_holds.wait()
    waiting = asyncio.create_task(unit_of_work.run(settings, waiter))
    await blocked_on_an_advisory_lock(baton)
    release.set()
    await asyncio.gather(holding, waiting)
    assert times["started"] < times["released"] <= times["decided"] <= times["clock"]


async def test_the_dependency_and_live_locks_are_held_on_their_keys(
    baton: Any, unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    async def work() -> list[bool]:
        await ScopeLocks().lock_dependencies(organization.id)
        await ScopeLocks().lock_live()
        async with baton.connect("baton_app") as other:
            return [
                await other.fetchval(
                    "SELECT pg_try_advisory_xact_lock(hashtextextended('baton:deps:' || $1, 0))", str(organization.id)
                ),
                await other.fetchval("SELECT pg_try_advisory_xact_lock(hashtextextended('baton:live', 0))"),
            ]

    assert await unit_of_work.run(TransactionSettings.system(organization.id, "t"), work) == [False, False]


async def test_the_clock_reads_transaction_time_and_the_moving_clock(
    unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    clock = PostgresDatabaseClock()

    async def work() -> tuple[Any, Any, Any, Any]:
        first_now, first_decision = await clock.now(), await clock.decision_time()
        await ambient_session().execute(text("SELECT pg_sleep(0.01)"))
        return first_now, await clock.now(), first_decision, await clock.decision_time()

    now_a, now_b, decided_a, decided_b = await unit_of_work.run(TransactionSettings.system(organization.id, "t"), work)
    assert now_a == now_b
    assert now_a.tzinfo is not None
    assert decided_a < decided_b
