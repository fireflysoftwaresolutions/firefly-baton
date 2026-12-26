"""Advisory locks: the park key, claim scopes in ascending key order, the dependency lock, the live lock, the
decision time and the database clock, in units of a started pyfly context (no retry, so a deadlock would show).
"""

from __future__ import annotations

import asyncio
import random
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext
from sqlalchemy import text

from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from baton_server.shared.persistence.locks import lock_dependencies, lock_live, lock_park, lock_scopes
from baton_server.shared.persistence.retryable import sqlstate
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.units import in_unit, slice_of


@pytest.fixture
async def data(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, pool_size=25) as context:
        yield context


async def run(settings: TransactionSettings, work: Any) -> Any:
    return await in_unit(settings, work, retried=False)


async def execute(sql: str, **values: Any) -> Any:
    async with unit_session() as session:
        return (await session.execute(text(sql), values)).scalar()


async def test_scope_keys_are_the_keys_the_claims_table_accepts(data: ApplicationContext, organization: Any) -> None:
    scopes = [f"path:{organization.source_id}", "named:deploy:prod", f"item:{uuid.uuid4()}"]

    async def work() -> tuple[dict[str, int], dict[str, int]]:
        async with unit_session() as session:
            locked = await lock_scopes(session, organization.id, scopes)
            rows = await session.execute(
                text(
                    "SELECT s, hashtextextended('baton:claim-scope:' || :org || ':' || s, 0) "
                    "FROM unnest(CAST(:s AS text[])) s"
                ),
                {"org": str(organization.id), "s": scopes},
            )
        return locked.keys, {row[0]: row[1] for row in rows}

    keys, expected = await run(TransactionSettings.system(organization.id, "t"), work)
    assert keys == expected


async def test_a_scope_stays_locked_until_its_transaction_ends(
    baton: Any, data: ApplicationContext, organization: Any
) -> None:
    scope = f"path:{organization.source_id}"
    observed: dict[str, bool] = {}

    async def work() -> int:
        async with unit_session() as session:
            locked = await lock_scopes(session, organization.id, [scope])
        key = locked.keys[scope]
        async with baton.connect("baton_app") as other:
            observed["during"] = await other.fetchval("SELECT pg_try_advisory_xact_lock($1)", key)
        return key

    key = await run(TransactionSettings.system(organization.id, "t"), work)
    async with baton.connect("baton_app") as other:
        observed["after"] = await other.fetchval("SELECT pg_try_advisory_xact_lock($1)", key)
    assert observed == {"during": False, "after": True}


async def test_requests_naming_scopes_in_any_order_never_deadlock(data: ApplicationContext, organization: Any) -> None:
    scopes = [f"named:pair:{organization.id}:{n}" for n in range(6)]
    failures: list[str | None] = []

    async def request(order: list[str]) -> None:
        async def work() -> None:
            async with unit_session() as session:
                await lock_scopes(session, organization.id, order)
            await execute("SELECT pg_sleep(0.001)")

        try:
            await run(TransactionSettings.system(organization.id, "pair"), work)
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
    baton: Any, data: ApplicationContext, organization: Any
) -> None:
    scope = f"named:decision:{organization.id}"
    first_holds = asyncio.Event()
    release = asyncio.Event()
    times: dict[str, Any] = {}

    async def holder() -> None:
        async with unit_session() as session:
            await lock_scopes(session, organization.id, [scope])
        first_holds.set()
        await release.wait()
        times["released"] = await execute("SELECT clock_timestamp()")

    async def waiter() -> None:
        times["started"] = await PostgresDatabaseClock().now()
        async with unit_session() as session:
            locked = await lock_scopes(session, organization.id, [scope])
        times["decided"] = locked.decided_at
        times["clock"] = await PostgresDatabaseClock().decision_time()

    settings = TransactionSettings.system(organization.id, "decision")
    holding = asyncio.create_task(run(settings, holder))
    await first_holds.wait()
    waiting = asyncio.create_task(run(settings, waiter))
    await blocked_on_an_advisory_lock(baton)
    release.set()
    await asyncio.gather(holding, waiting)
    assert times["started"] < times["released"] <= times["decided"] <= times["clock"]


async def test_the_park_key_of_a_member_and_project_is_held_until_the_transaction_ends(
    baton: Any, data: ApplicationContext, organization: Any
) -> None:
    key_sql = "SELECT pg_try_advisory_xact_lock(hashtextextended('baton:park:' || $1 || ':' || $2 || ':' || $3, 0))"
    ids = (str(organization.id), str(organization.member_id), str(organization.project_id))

    async def work() -> list[bool]:
        async with unit_session() as session:
            await lock_park(session, organization.id, organization.member_id, organization.project_id)
        async with baton.connect("baton_app") as other:
            return [
                await other.fetchval(key_sql, *ids),
                await other.fetchval(key_sql, ids[0], ids[1], str(uuid.uuid4())),  # another project: free
            ]

    assert await run(TransactionSettings.system(organization.id, "t"), work) == [False, True]
    async with baton.connect("baton_app") as other:
        assert await other.fetchval(key_sql, *ids) is True


async def test_the_dependency_and_live_locks_are_held_on_their_keys(
    baton: Any, data: ApplicationContext, organization: Any
) -> None:
    async def work() -> list[bool]:
        async with unit_session() as session:
            await lock_dependencies(session, organization.id)
            await lock_live(session)
        async with baton.connect("baton_app") as other:
            return [
                await other.fetchval(
                    "SELECT pg_try_advisory_xact_lock(hashtextextended('baton:deps:' || $1, 0))", str(organization.id)
                ),
                await other.fetchval("SELECT pg_try_advisory_xact_lock(hashtextextended('baton:live', 0))"),
            ]

    assert await run(TransactionSettings.system(organization.id, "t"), work) == [False, False]


async def test_the_clock_reads_transaction_time_and_the_moving_clock(
    data: ApplicationContext, organization: Any
) -> None:
    clock = PostgresDatabaseClock()

    async def work() -> tuple[Any, Any, Any, Any]:
        first_now, first_decision = await clock.now(), await clock.decision_time()
        await execute("SELECT pg_sleep(0.01)")
        return first_now, await clock.now(), first_decision, await clock.decision_time()

    now_a, now_b, decided_a, decided_b = await run(TransactionSettings.system(organization.id, "t"), work)
    assert now_a == now_b
    assert now_a.tzinfo is not None
    assert decided_a < decided_b
