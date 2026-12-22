"""The import store's savepoint undoes everything its block wrote to the unit: the rows (the database's savepoint),
the live events the block's journal entries buffered and the journal position they asked for, so a refused record,
and a dry run, announce nothing that was rolled back and do not end their unit with a position no entry has."""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import Any, cast

import pytest
from pyfly.data import transactional
from sqlalchemy.ext.asyncio import AsyncSession

from baton_server.shared.persistence.imports import SqlImports
from baton_server.shared.persistence.live import LiveEvent, LiveEventRepository, LiveEventWriter
from baton_server.shared.persistence.positions import journaled, will_commit_position
from packages.server.tests.unit.devkit.fakes import ORG
from packages.server.tests.unit.shared.transactions import memory_transactions


class NestedSession:
    """The part of a session the savepoint and the journal position use: ``begin_nested`` rolls back when its block
    raises; ``execute`` records each statement (``baton_commit_position()`` among them) and answers position 7."""

    def __init__(self) -> None:
        self.rolled_back = 0
        self.statements: list[str] = []

    async def execute(self, statement: object, *args: object) -> Any:
        self.statements.append(str(statement))
        return Positioned()

    @contextlib.asynccontextmanager
    async def begin_nested(self) -> AsyncIterator[None]:
        try:
            yield
        except Exception:
            self.rolled_back += 1
            raise


class Positioned:
    def scalar_one(self) -> int:
        return 7


class WrittenEvents:
    def __init__(self) -> None:
        self.written: list[LiveEvent] = []

    async def write_all(self, events: Sequence[LiveEvent]) -> dict[uuid.UUID, int]:
        self.written.extend(events)
        return {ORG: len(self.written)}


def event(kind: str) -> LiveEvent:
    return LiveEvent(ORG, None, "org:", kind, {"id": kind})


async def refused(store: SqlImports, block: Callable[[], Awaitable[None]]) -> None:
    """Run ``block`` in a savepoint, then refuse: the savepoint rolls back."""

    async def refusing() -> None:
        async with store.savepoint():
            await block()
            raise ValueError("refused")

    with pytest.raises(ValueError, match="refused"):
        await refusing()


async def test_a_rolled_back_savepoint_drops_the_live_events_its_block_buffered() -> None:
    events = WrittenEvents()
    writer = LiveEventWriter(cast(LiveEventRepository, events))
    session = NestedSession()
    store = SqlImports(session=cast(AsyncSession, session))

    @transactional
    async def batch() -> None:
        await writer.append(event("before"))

        async def block() -> None:
            await writer.append(event("refused"))
            async with store.savepoint():
                await writer.append(event("refused, nested"))

        await refused(store, block)
        async with store.savepoint():
            await writer.append(event("applied"))

    with memory_transactions():
        await batch()
    assert session.rolled_back == 1
    assert [e.type for e in events.written] == ["before", "applied"]


async def test_a_rolled_back_savepoint_takes_back_the_journal_position_its_entries_asked_for() -> None:
    session = NestedSession()
    store = SqlImports(session=cast(AsyncSession, session))
    seen: list[bool] = []

    async def journal() -> None:
        journaled(cast(AsyncSession, session))

    @transactional
    async def dry_run_batch() -> None:
        await refused(store, journal)
        seen.append(will_commit_position())

    with memory_transactions():
        await dry_run_batch()
    assert seen == [False]
    assert not any("baton_commit_position" in statement for statement in session.statements)


async def test_a_position_asked_for_before_the_savepoint_stays_after_its_rollback() -> None:
    session = NestedSession()
    store = SqlImports(session=cast(AsyncSession, session))

    async def journal() -> None:
        journaled(cast(AsyncSession, session))

    @transactional
    async def batch() -> None:
        await journal()
        await refused(store, journal)

    with memory_transactions():
        await batch()
    assert sum("baton_commit_position" in statement for statement in session.statements) == 1
