"""The live stream's reading side: notifications on the LISTEN connection, a reconnect after the connection is
lost, and reads of one organization's events under the tenant policy."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.core.config import Config
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.data.relational.sqlalchemy.transaction_manager import SqlAlchemyTransactionManager
from pyfly.data.transaction import TransactionTemplate

from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.live import LiveEvent, LiveEventWriter
from baton_server.shared.persistence.live_source import RECONNECTED, PostgresLiveSource, asyncpg_dsn
from baton_server.shared.persistence.notify import Channel
from baton_server.shared.persistence.settings import TransactionSettingsCustomizer
from baton_server.shared.persistence.unit_of_work import PostgresUnitOfWork


@pytest.fixture
async def unit_of_work(baton: Any) -> AsyncIterator[PostgresUnitOfWork]:
    config = Config(
        {"pyfly": {"data": {"relational": {"url": baton.url("baton_app", driver="asyncpg"), "pool": {"size": 3}}}}}
    )
    registry = DataSourceRegistry(config)
    registry.add_customizer(TransactionSettingsCustomizer())
    yield PostgresUnitOfWork(TransactionTemplate(SqlAlchemyTransactionManager(registry.primary)))
    await registry.close()


@pytest.fixture
def source(baton: Any, unit_of_work: PostgresUnitOfWork) -> PostgresLiveSource:
    return PostgresLiveSource(baton.url("baton_app", driver="asyncpg"), unit_of_work, reconnect_delays=(0.05,))


async def publish(unit_of_work: PostgresUnitOfWork, org: Any, kind: str) -> None:
    writer = LiveEventWriter(unit_of_work)
    await unit_of_work.run(
        TransactionSettings(org.id, org.member_id, "live"),
        lambda: writer.append(LiveEvent(org.id, None, "org:", kind, {"kind": kind})),
    )


async def next_item(stream: AsyncIterator[tuple[str, str]]) -> tuple[str, str]:
    return await asyncio.wait_for(anext(stream), timeout=5)


async def wait_until_listening(baton: Any) -> None:
    async with baton.connect() as observer:
        for _ in range(5000):
            if await observer.fetchval("SELECT count(*) FROM pg_stat_activity WHERE query LIKE 'LISTEN %'"):
                return
    raise AssertionError("the live source never started listening")


async def test_committed_events_are_announced_and_read_for_their_organization_only(
    baton: Any, unit_of_work: PostgresUnitOfWork, source: PostgresLiveSource, organization: Any, other_organization: Any
) -> None:
    stream = source.listen([Channel.LIVE])
    first = asyncio.ensure_future(next_item(stream))
    await wait_until_listening(baton)
    await publish(unit_of_work, organization, "claim.granted")
    await publish(unit_of_work, other_organization, "claim.released")
    channel, payload = await first
    org_id, live_id = payload.split(":")
    assert (channel, org_id) == ("baton_live", str(organization.id))
    rows = await source.events_after(organization.id, int(live_id) - 1)
    other_rows = await source.events_after(other_organization.id, 0)
    await stream.aclose()
    assert [(row.type, row.event) for row in rows] == [("claim.granted", {"kind": "claim.granted"})]
    assert [row.type for row in other_rows] == ["claim.released"]


async def test_a_lost_connection_is_reopened_and_says_so(
    baton: Any, unit_of_work: PostgresUnitOfWork, source: PostgresLiveSource, organization: Any
) -> None:
    stream = source.listen([Channel.LIVE])
    pending = asyncio.ensure_future(next_item(stream))
    await wait_until_listening(baton)
    async with baton.connect() as admin:
        await admin.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE query LIKE 'LISTEN %'")
    assert await pending == RECONNECTED
    following = asyncio.ensure_future(next_item(stream))
    await wait_until_listening(baton)
    await publish(unit_of_work, organization, "after.reconnect")
    channel, payload = await following
    with contextlib.suppress(Exception):
        await stream.aclose()
    assert channel == "baton_live"
    assert payload.startswith(str(organization.id))


def test_the_source_takes_the_datasource_url_and_refuses_unknown_channels() -> None:
    assert asyncpg_dsn("postgresql+asyncpg://app:secret@db:5432/baton") == "postgresql://app:secret@db:5432/baton"
    with pytest.raises(ValueError, match="PostgreSQL URL"):
        asyncpg_dsn("mysql+asyncmy://db/baton")


async def test_listening_to_an_unknown_channel_is_refused(source: PostgresLiveSource) -> None:
    with pytest.raises(ValueError, match="baton_other"):
        await anext(source.listen(["baton_other"]))
