"""pyfly's framework tables in schema ``pyfly``: the transactional outbox passes pyfly's own startup check as the
runtime role (``ddl-auto: none``), and the runtime role can write and read an event row.
"""

from __future__ import annotations

import datetime as dt
import secrets
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.core.config import Config
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.data.relational.framework_schema import (
    ensure_tables,
    outbox_consumers,
    outbox_dead_letters,
    outbox_deliveries,
    outbox_events,
)


@pytest.fixture
async def registry(baton: Any) -> AsyncIterator[DataSourceRegistry]:
    config = Config({"pyfly": {"data": {"relational": {"url": baton.url("baton_app", driver="asyncpg")}}}})
    registry = DataSourceRegistry(config)
    yield registry
    await registry.close()


async def test_the_outbox_tables_pass_pyflys_startup_check(registry: DataSourceRegistry) -> None:
    await ensure_tables(
        registry.primary, outbox_events, outbox_deliveries, outbox_consumers, outbox_dead_letters, create=False
    )


async def test_the_outbox_indexes_carry_the_names_pyfly_declares(baton: Any) -> None:
    """pyfly's startup check looks indexes up by their declared names and warns for each one it misses."""
    tables = (outbox_events, outbox_deliveries, outbox_consumers, outbox_dead_letters)
    declared = {str(index.name) for table in tables for index in table.indexes}
    async with baton.connect() as connection:
        rows = await connection.fetch(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'pyfly' AND tablename = ANY ($1::text[])",
            [table.name for table in tables],
        )
    assert declared <= {row["indexname"] for row in rows}


async def test_the_runtime_role_writes_and_reads_an_outbox_event(baton: Any) -> None:
    event_id = secrets.token_hex(16)
    async with baton.transaction("baton_app") as connection:
        outbox_id = await connection.fetchval(
            "INSERT INTO pyfly_outbox_events (event_id, destination, event_type, payload, headers, created_at) "
            "VALUES ($1, 'baton', 'io.firefly.baton.test', '{}', '{}', $2) RETURNING id",
            event_id,
            dt.datetime.now(dt.UTC),
        )
        found = await connection.fetchval("SELECT event_id FROM pyfly.pyfly_outbox_events WHERE id = $1", outbox_id)
    assert found == event_id
