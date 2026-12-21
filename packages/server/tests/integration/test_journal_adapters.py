"""The journal context's PostgreSQL adapters against its ports, through the unit of work, on the real schema."""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.core.config import Config
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.data.relational.sqlalchemy.transaction_manager import SqlAlchemyTransactionManager
from pyfly.data.transaction import TransactionTemplate

from baton_server.journal.adapters.persistence import (
    PostgresChainReader,
    PostgresCheckpointStore,
    PostgresJournalPort,
    PostgresRetentionGateway,
    PostgresTextStore,
    PostgresTextWriter,
)
from baton_server.journal.application.ports import EntryQuery
from baton_server.journal.domain.entries import ClientInfo, Entry, JournalPath, StoredText, recompute_hash, seal
from baton_server.journal.domain.verification import Checkpoint, CheckpointReason
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.events import ChainKind, ChainRef, DomainEvent, TextField
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from baton_server.shared.persistence.settings import TransactionSettingsCustomizer
from baton_server.shared.persistence.unit_of_work import PostgresUnitOfWork

port = PostgresJournalPort()
reader = PostgresChainReader()
clock = PostgresDatabaseClock()


@pytest.fixture
async def unit_of_work(baton: Any) -> AsyncIterator[PostgresUnitOfWork]:
    config = Config(
        {"pyfly": {"data": {"relational": {"url": baton.url("baton_app", driver="asyncpg"), "pool": {"size": 4}}}}}
    )
    registry = DataSourceRegistry(config)
    registry.add_customizer(TransactionSettingsCustomizer())
    yield PostgresUnitOfWork(TransactionTemplate(SqlAlchemyTransactionManager(registry.primary)))
    await registry.close()


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "journal")


async def append_one(org: Any, chain: ChainRef, event: DomainEvent, *, paths: tuple[JournalPath, ...] = ()) -> Entry:
    chain_id = await port.chain_id(org.id, chain)
    head = await port.lock_head(org.id, chain_id)
    entry = seal(
        head=head,
        org_id=org.id,
        entry_id=uuid.uuid4(),
        event=event,
        recorded_at=await clock.now(),
        project_id=org.project_id if chain.kind is ChainKind.PROJECT else None,
        attribution=Attribution(
            org.id, TrustLevel.DEVICE_HOOK, member_id=org.member_id, agent_id=org.agent_id, device_id=org.device_id
        ),
        text_ids=[uuid.uuid4() for _ in event.texts],
        client=ClientInfo(seq=7, time=dt.datetime(2026, 12, 21, 9, 30, tzinfo=dt.UTC), outage=True),
        paths=paths,
    )
    await port.append([entry])
    return entry


def claim_granted(n: int, *, reason: str | None = None, author: uuid.UUID | None = None) -> DomainEvent:
    texts = (TextField("reason", reason, author),) if reason else ()
    return DomainEvent("claim.granted", "claim", uuid.uuid4(), {"mode": "exclusive", "n": n, "at": None}, texts)


async def test_a_chain_is_created_once_with_its_genesis_head(
    unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    async def work() -> tuple[uuid.UUID, uuid.UUID, Any]:
        first = await port.chain_id(organization.id, ChainRef.project(organization.project_id))
        again = await port.chain_id(organization.id, ChainRef.project(organization.project_id))
        return first, again, await port.lock_head(organization.id, first)

    first, again, head = await unit_of_work.run(settings(organization), work)
    assert first == again
    assert (head.seq, head.hash, head.first_retained_seq) == (0, "0" * 64, 1)


async def test_appended_entries_read_back_with_the_content_their_hash_was_computed_from(
    unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    chain = ChainRef.organization(organization.id)
    path = JournalPath(organization.source_id, "src/App.py", "src/app.py", "edited")

    async def work() -> list[Entry]:
        return [
            await append_one(organization, chain, claim_granted(1, reason="refund refactor"), paths=(path,)),
            await append_one(organization, chain, claim_granted(2)),
        ]

    written = await unit_of_work.run(settings(organization), work)

    async def read() -> tuple[Any, Any, list[Any]]:
        stored = await reader.entry(organization.id, written[0].id)
        head = await reader.head(organization.id, written[0].chain_id)
        walked = [item async for item in reader.walk(organization.id, written[0].chain_id, 1, 2)]
        return stored, head, walked

    stored, head, walked = await unit_of_work.run(settings(organization), read, read_only=True, snapshot=True)
    assert stored is not None
    assert stored.content() == written[0].content()
    assert (head.seq, head.hash) == (2, written[1].hash)
    assert [item.seq for item in walked] == [1, 2]
    for item in walked:
        assert recompute_hash(item.content, item.prev_hash) == item.hash
    assert walked[1].prev_hash == walked[0].hash


async def test_the_texts_of_an_entry_are_stored_beside_it_and_readable_until_erased(
    unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    chain = ChainRef.organization(organization.id)
    entry = await unit_of_work.run(
        settings(organization),
        lambda: append_one(organization, chain, claim_granted(3, reason="why", author=organization.member_id)),
    )
    text_id = entry.text_refs[0][1]
    texts = PostgresTextStore()
    before = await unit_of_work.run(settings(organization), lambda: texts.bodies(organization.id, [text_id]))
    erased = await unit_of_work.run(
        settings(organization), lambda: PostgresRetentionGateway().erase_texts(organization.id, organization.member_id)
    )
    after = await unit_of_work.run(settings(organization), lambda: texts.bodies(organization.id, [text_id]))
    assert (before[text_id].body, before[text_id].erased) == ("why", False)
    assert erased >= 1
    assert (after[text_id].body, after[text_id].erased) == (None, True)


async def test_a_text_written_on_its_own_is_found_by_id(unit_of_work: PostgresUnitOfWork, organization: Any) -> None:
    stored = StoredText.commit(uuid.uuid4(), TextField("note", "a note", organization.member_id))

    async def work() -> Any:
        await PostgresTextWriter().add(organization.id, stored)
        return await PostgresTextStore().bodies(organization.id, [stored.id, uuid.uuid4()])

    found = await unit_of_work.run(settings(organization), work)
    assert list(found) == [stored.id]
    assert (found[stored.id].field, found[stored.id].body, found[stored.id].author_member_id) == (
        "note",
        "a note",
        organization.member_id,
    )


async def test_entries_list_newest_first_with_filters_and_a_cursor(
    unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    chain = ChainRef.project(organization.project_id)
    path = JournalPath(organization.source_id, "docs/readme.md", "docs/readme.md", "edited")

    # four commands, so four transaction times
    written = [
        await unit_of_work.run(
            settings(organization),
            lambda n=n: append_one(organization, chain, claim_granted(n), paths=(path,) if n == 2 else ()),
        )
        for n in range(4)
    ]
    query = EntryQuery(project_id=organization.project_id)
    first = await unit_of_work.run(
        settings(organization), lambda: reader.entries(organization.id, query, PageRequest(limit=3))
    )
    second = await unit_of_work.run(
        settings(organization), lambda: reader.entries(organization.id, query, PageRequest.of(3, first.next_cursor))
    )
    by_path = await unit_of_work.run(
        settings(organization),
        lambda: reader.entries(
            organization.id, EntryQuery(path_key="docs/readme.md", source_id=organization.source_id), PageRequest()
        ),
    )
    by_type = await unit_of_work.run(
        settings(organization),
        lambda: reader.entries(
            organization.id, EntryQuery(project_id=organization.project_id, type_prefixes=("item",)), PageRequest()
        ),
    )
    assert [entry.id for entry in first.items] == [entry.id for entry in reversed(written)][:3]
    assert [entry.id for entry in second.items] == [written[0].id]
    assert second.next_cursor is None
    assert [entry.id for entry in by_path.items] == [written[2].id]
    assert by_type.items == []


async def test_concurrent_appends_to_one_chain_take_turns_on_the_head(
    unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    chain = ChainRef.organization(organization.id)
    await unit_of_work.run(settings(organization), lambda: port.chain_id(organization.id, chain))
    await asyncio.gather(
        *(
            unit_of_work.run(settings(organization), lambda n=n: append_one(organization, chain, claim_granted(n)))
            for n in range(12)
        )
    )

    async def head_and_seqs() -> tuple[Any, list[int]]:
        chain_id = await port.chain_id(organization.id, chain)
        walked = [item.seq async for item in reader.walk(organization.id, chain_id, 1, 1000)]
        return await reader.head(organization.id, chain_id), walked

    head, seqs = await unit_of_work.run(settings(organization), head_and_seqs, read_only=True, snapshot=True)
    assert seqs == list(range(1, head.seq + 1))
    assert head.seq >= 12


async def test_checkpoints_are_stored_listed_and_record_their_sink_once(
    unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    chain = ChainRef.organization(organization.id)
    entry = await unit_of_work.run(settings(organization), lambda: append_one(organization, chain, claim_granted(9)))
    store = PostgresCheckpointStore()
    checkpoints = [
        Checkpoint(
            organization.id,
            uuid.uuid4(),
            entry.chain_id,
            ChainKind.ORGANIZATION,
            CheckpointReason.HOURLY,
            1,
            "0" * 64,
            last,
            entry.hash,
            dt.datetime(2026, 12, 21, 10, last, tzinfo=dt.UTC),
            None,
        )
        for last in (1, 2)
    ]

    async def work() -> tuple[Any, Any]:
        for checkpoint in checkpoints:
            await store.add(checkpoint)
        await store.record_sink(organization.id, checkpoints[1].id, f"{entry.chain_id}/2.json")
        return await store.latest(organization.id, entry.chain_id), await store.list(
            organization.id, entry.chain_id, PageRequest(limit=1)
        )

    latest, page = await unit_of_work.run(settings(organization), work)
    assert latest == checkpoints[1]
    assert [checkpoint.id for checkpoint in page.items] == [checkpoints[1].id]
    assert page.next_cursor is not None
    with pytest.raises(Exception, match="no sink to record"):
        await unit_of_work.run(
            settings(organization), lambda: store.record_sink(organization.id, checkpoints[1].id, "again")
        )


async def test_retention_removes_nothing_newer_than_its_cutoff_and_reports_the_prefix(
    unit_of_work: PostgresUnitOfWork, organization: Any
) -> None:
    chain = ChainRef.organization(organization.id)
    entry = await unit_of_work.run(settings(organization), lambda: append_one(organization, chain, claim_granted(5)))
    checkpoint = Checkpoint(
        organization.id,
        uuid.uuid4(),
        entry.chain_id,
        ChainKind.ORGANIZATION,
        CheckpointReason.RETENTION,
        1,
        "0" * 64,
        entry.seq,
        entry.hash,
        dt.datetime(2026, 12, 21, tzinfo=dt.UTC),
        None,
    )
    gateway = PostgresRetentionGateway()

    async def work() -> Any:
        await PostgresCheckpointStore().add(checkpoint)
        return await gateway.apply_retention(
            organization.id, entry.chain_id, before=entry.recorded_at - dt.timedelta(days=400), checkpoint=checkpoint
        )

    result = await unit_of_work.run(settings(organization), work)
    assert (result.removed, result.through_seq) == (0, 0)
    assert await unit_of_work.run(settings(organization), lambda: gateway.legal_hold(organization.id)) is False
