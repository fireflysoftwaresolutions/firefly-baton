"""A session's two interval reads at each of its events (``SqlIntervals.around``: the interval that starts at or before
the event, and the next one), at a live event of a session of 100,000 intervals, on PostgreSQL 17 as ``baton_app``.

Both reads walk ``active_intervals_session_start_ix`` ``(org_id, session_id, lower(period))`` in order, with no sort,
and the interval before the event is the first one read. Without the index each read took the session's intervals
whole and sorted them. Under the tenant policy the bound on ``lower(period)`` is a filter, not an index condition
(``lower`` is not leakproof), so the read of the next interval still passes every interval of the session.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import event
from sqlalchemy.engine import Engine

from baton_server.ledger.adapters.persistence.ledger import SqlIntervals
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.conftest import Organization, create_organization
from packages.server.tests.integration.units import in_unit, slice_of

pytestmark = pytest.mark.asyncio(loop_scope="module")

INTERVALS = 100_000
T0 = dt.datetime(2026, 11, 2, 9, 0, tzinfo=dt.UTC)
SEED = """
INSERT INTO baton.sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id)
VALUES ($1, $2, $3, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes', $4);
"""
INTERVAL_ROWS = """
INSERT INTO baton.active_intervals (org_id, id, session_id, member_id, agent_id, period, last_event_at)
SELECT $1, gen_random_uuid(), $2, $3, $4,
       tstzrange($5::timestamptz + make_interval(mins => 10 * g), $5::timestamptz + make_interval(mins => 10 * g + 6)),
       $5::timestamptz + make_interval(mins => 10 * g + 1)
  FROM generate_series(0, $6::integer - 1) g
"""

intervals = SqlIntervals()


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def session(baton: Any) -> tuple[Organization, uuid.UUID]:
    """One session of Ana's with 100,000 intervals of 6 minutes, one every 10 minutes from ``T0``."""
    org = await create_organization(baton)
    session_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(SEED, org.id, session_id, org.agent_id, org.member_id)
        await connection.execute(
            INTERVAL_ROWS, org.id, session_id, org.member_id, org.agent_id, T0, INTERVALS, timeout=600
        )
    async with baton.connect() as connection:
        await connection.execute("VACUUM ANALYZE baton.active_intervals", timeout=600)
    return org, session_id


@contextlib.contextmanager
def captured() -> Iterator[list[tuple[str, tuple[Any, ...]]]]:
    """Every statement sent while the block runs, with its arguments, as the asyncpg driver gets them."""
    sent: list[tuple[str, tuple[Any, ...]]] = []

    def record(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) -> None:
        sent.append((statement, tuple(parameters or ())))

    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield sent
    finally:
        event.remove(Engine, "before_cursor_execute", record)


def walk(node: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = [node]
    for child in node.get("Plans", []):
        nodes.extend(walk(child))
    return nodes


async def intervals_read(baton: Any, org_id: uuid.UUID, sql: str, arguments: tuple[Any, ...]) -> tuple[int, list[str]]:
    """The rows of ``active_intervals`` and the entries of its indexes the statement reads, rows a filter removed
    included, from its ``EXPLAIN (ANALYZE)`` as ``baton_app`` with its arguments; and the plan's nodes."""
    async with baton.transaction("baton_app", org_id, journaled=False) as connection:
        indexes = {
            row["indexname"]
            for row in await connection.fetch(
                "SELECT indexname FROM pg_catalog.pg_indexes "
                "WHERE schemaname = 'baton' AND tablename = 'active_intervals'"
            )
        }
        document = json.loads(await connection.fetchval(f"EXPLAIN (ANALYZE, FORMAT JSON) {sql}", *arguments))
    nodes = walk(document[0]["Plan"])
    read = sum(
        (node["Actual Rows"] + node.get("Rows Removed by Filter", 0) + node.get("Rows Removed by Index Recheck", 0))
        * node["Actual Loops"]
        for node in nodes
        if node.get("Relation Name") == "active_intervals" or node.get("Index Name") in indexes
    )
    described = [f"{node['Node Type']} {node.get('Index Name') or node.get('Relation Name') or ''}" for node in nodes]
    return int(read), [*described, f"{document[0]['Execution Time']:.3f} ms"]


@pytest_asyncio.fixture(loop_scope="module")
async def ledger(baton: Any) -> AsyncIterator[None]:
    async with slice_of(baton, SqlIntervals, pool_size=2):
        yield


async def test_the_interval_reads_of_a_live_event_follow_the_session_start_index_with_no_sort(
    baton: Any, session: tuple[Organization, uuid.UUID], ledger: None, record_property: Any
) -> None:
    """An event 3 minutes into the session's last interval: the reads answer that interval and none after it; both
    follow the index with no sort, and the interval before the event is the one row the first read takes."""
    org, session_id = session
    last = T0 + dt.timedelta(minutes=10 * (INTERVALS - 1))
    with captured() as sent:
        current, following = await in_unit(
            TransactionSettings(org.id, org.member_id, "ledger"),
            lambda: intervals.around(org.id, session_id, last + dt.timedelta(minutes=3)),
        )
    reads = [
        await intervals_read(baton, org.id, sql, arguments)
        for sql, arguments in sent
        if "FROM baton.active_intervals" in sql
    ]
    record_property("plans", reads)  # the junit report carries the plans and their times

    assert current is not None
    assert (current.start, following) == (last, None)
    assert [("Index Scan active_intervals_session_start_ix" in nodes, "Sort " in nodes) for _, nodes in reads] == [
        (True, False),
        (True, False),
    ], reads
    assert reads[0][0] == 1, reads
