"""The journal context's repositories against its ports, in units of a started pyfly context, on the real schema."""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.journal.adapters.persistence import (
    ChainRepository,
    CheckpointRepository,
    JournalRepository,
    RetentionRepository,
    TextRepository,
)
from baton_server.journal.adapters.persistence.positions import SqlPositions
from baton_server.journal.application.api import TextWriter
from baton_server.journal.application.ports import (
    ChainReader,
    CheckpointStore,
    EntryQuery,
    JournalPort,
    RetentionGateway,
    TextStore,
)
from baton_server.journal.domain.entries import ClientInfo, Entry, JournalPath, StoredText, recompute_hash, seal
from baton_server.journal.domain.verification import Checkpoint, CheckpointReason
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.events import ChainKind, ChainRef, DomainEvent, TextField
from baton_server.shared.kernel.pagination import Cursor, PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence import positions
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.units import in_unit, slice_of

REPOSITORIES = (JournalRepository, ChainRepository, TextRepository, CheckpointRepository, RetentionRepository)

port = JournalRepository()
reader = ChainRepository()
clock = PostgresDatabaseClock()


@pytest.fixture
async def journal(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, PostgresDatabaseClock, pool_size=4) as context:
        yield context


async def test_the_context_binds_every_journal_port_to_its_repository(journal: ApplicationContext) -> None:
    bound = {
        port_type: type(journal.get_bean(port_type))
        for port_type in (JournalPort, ChainReader, TextWriter, TextStore, CheckpointStore, RetentionGateway)
    }
    assert bound == {
        JournalPort: JournalRepository,
        ChainReader: ChainRepository,
        TextWriter: TextRepository,
        TextStore: TextRepository,
        CheckpointStore: CheckpointRepository,
        RetentionGateway: RetentionRepository,
    }
    assert isinstance(journal.get_bean(DatabaseClock), PostgresDatabaseClock)


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "journal")


async def append_one(
    org: Any,
    chain: ChainRef,
    event: DomainEvent,
    *,
    paths: tuple[JournalPath, ...] = (),
    member_id: uuid.UUID | None = None,
    trust: TrustLevel = TrustLevel.DEVICE_HOOK,
    session_id: uuid.UUID | None = None,
) -> Entry:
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
            org.id,
            trust,
            member_id=member_id or org.member_id,
            agent_id=org.agent_id,
            device_id=org.device_id,
            session_id=session_id,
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


async def test_a_chain_is_created_once_with_its_genesis_head(journal: ApplicationContext, organization: Any) -> None:
    async def work() -> tuple[uuid.UUID, uuid.UUID, Any]:
        first = await port.chain_id(organization.id, ChainRef.project(organization.project_id))
        again = await port.chain_id(organization.id, ChainRef.project(organization.project_id))
        return first, again, await port.lock_head(organization.id, first)

    first, again, head = await in_unit(settings(organization), work)
    assert first == again
    assert (head.seq, head.hash, head.first_retained_seq) == (0, "0" * 64, 1)


async def test_many_new_project_chains_on_one_connection_are_each_created(
    journal: ApplicationContext, baton: Any, organization: Any
) -> None:
    """An import creates a chain per project in one unit: past five runs of the same prepared insert PostgreSQL may
    plan it generically, and its conflict target must still name the partial unique index of project chains."""
    projects = [uuid.uuid4() for _ in range(8)]
    async with baton.transaction("baton_app", organization.id) as connection:
        for n, project in enumerate(projects):
            await connection.execute(
                "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Survey', $4)",
                organization.id,
                project,
                f"{organization.slug}/survey-{n}",
                organization.team_id,
            )

    async def work() -> list[uuid.UUID]:
        return [await port.chain_id(organization.id, ChainRef.project(project)) for project in projects]

    created = await in_unit(settings(organization), work)
    again = await in_unit(settings(organization), work)

    assert len(set(created)) == 8
    assert again == created


async def test_appended_entries_read_back_with_the_content_their_hash_was_computed_from(
    journal: ApplicationContext, organization: Any
) -> None:
    chain = ChainRef.organization(organization.id)
    path = JournalPath(organization.source_id, "src/App.py", "src/app.py", "edited")

    async def work() -> list[Entry]:
        return [
            await append_one(organization, chain, claim_granted(1, reason="refund refactor"), paths=(path,)),
            await append_one(organization, chain, claim_granted(2)),
        ]

    written = await in_unit(settings(organization), work)

    async def read() -> tuple[Any, Any, list[Any]]:
        stored = await reader.entry(organization.id, written[0].id)
        head = await reader.head(organization.id, written[0].chain_id)
        walked = [
            item async for item in reader.walk(organization.id, written[0].chain_id, written[0].seq, written[1].seq)
        ]
        return stored, head, walked

    stored, head, walked = await in_unit(settings(organization), read, read_only=True, snapshot=True)
    assert stored is not None
    assert stored.content() == written[0].content()
    # the organization's chain already holds the entry its creation was journaled with
    assert written[1].seq == written[0].seq + 1
    assert (head.seq, head.hash) == (written[1].seq, written[1].hash)
    assert [item.seq for item in walked] == [written[0].seq, written[1].seq]
    for item in walked:
        assert recompute_hash(item.content, item.prev_hash) == item.hash
    assert walked[1].prev_hash == walked[0].hash


async def test_the_texts_of_an_entry_are_stored_beside_it_and_readable_until_erased(
    journal: ApplicationContext, organization: Any
) -> None:
    chain = ChainRef.organization(organization.id)
    entry = await in_unit(
        settings(organization),
        lambda: append_one(organization, chain, claim_granted(3, reason="why", author=organization.member_id)),
    )
    text_id = entry.text_refs[0][1]
    texts = TextRepository()
    before = await in_unit(settings(organization), lambda: texts.bodies(organization.id, [text_id]))
    erased = await in_unit(
        settings(organization), lambda: RetentionRepository().erase_texts(organization.id, organization.member_id)
    )
    after = await in_unit(settings(organization), lambda: texts.bodies(organization.id, [text_id]))
    assert (before[text_id].body, before[text_id].erased) == ("why", False)
    assert erased >= 1
    assert (after[text_id].body, after[text_id].erased) == (None, True)


async def test_a_text_written_on_its_own_is_found_by_id(journal: ApplicationContext, organization: Any) -> None:
    stored = StoredText.commit(uuid.uuid4(), TextField("note", "a note", organization.member_id))

    async def work() -> Any:
        await TextRepository().add(organization.id, stored)
        return await TextRepository().bodies(organization.id, [stored.id, uuid.uuid4()])

    found = await in_unit(settings(organization), work)
    assert list(found) == [stored.id]
    assert (found[stored.id].field, found[stored.id].body, found[stored.id].author_member_id) == (
        "note",
        "a note",
        organization.member_id,
    )


async def test_entries_list_newest_first_with_filters_and_a_cursor(
    journal: ApplicationContext, organization: Any
) -> None:
    chain = ChainRef.project(organization.project_id)
    path = JournalPath(organization.source_id, "docs/readme.md", "docs/readme.md", "edited")

    # four commands, so four transaction times
    written = [
        await in_unit(
            settings(organization),
            lambda n=n: append_one(organization, chain, claim_granted(n), paths=(path,) if n == 2 else ()),
        )
        for n in range(4)
    ]
    query = EntryQuery(project_id=organization.project_id)
    first = await in_unit(settings(organization), lambda: reader.entries(organization.id, query, PageRequest(limit=3)))
    second = await in_unit(
        settings(organization), lambda: reader.entries(organization.id, query, PageRequest.of(3, first.next_cursor))
    )
    by_path = await in_unit(
        settings(organization),
        lambda: reader.entries(
            organization.id, EntryQuery(path_key="docs/readme.md", source_id=organization.source_id), PageRequest()
        ),
    )
    by_type = await in_unit(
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
    journal: ApplicationContext, organization: Any
) -> None:
    chain = ChainRef.organization(organization.id)
    await in_unit(settings(organization), lambda: port.chain_id(organization.id, chain))
    await asyncio.gather(
        *(
            in_unit(settings(organization), lambda n=n: append_one(organization, chain, claim_granted(n)))
            for n in range(12)
        )
    )

    async def head_and_seqs() -> tuple[Any, list[int]]:
        chain_id = await port.chain_id(organization.id, chain)
        walked = [item.seq async for item in reader.walk(organization.id, chain_id, 1, 1000)]
        return await reader.head(organization.id, chain_id), walked

    head, seqs = await in_unit(settings(organization), head_and_seqs, read_only=True, snapshot=True)
    assert seqs == list(range(1, head.seq + 1))
    assert head.seq >= 12


async def test_checkpoints_are_stored_listed_and_record_their_sink_once(
    journal: ApplicationContext, organization: Any
) -> None:
    chain = ChainRef.organization(organization.id)
    entry = await in_unit(settings(organization), lambda: append_one(organization, chain, claim_granted(9)))
    store = CheckpointRepository()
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

    latest, page = await in_unit(settings(organization), work)
    assert latest == checkpoints[1]
    assert [checkpoint.id for checkpoint in page.items] == [checkpoints[1].id]
    assert page.next_cursor is not None
    with pytest.raises(Exception, match="no sink to record"):
        await in_unit(settings(organization), lambda: store.record_sink(organization.id, checkpoints[1].id, "again"))


async def test_retention_removes_nothing_newer_than_its_cutoff_and_reports_the_prefix(
    journal: ApplicationContext, organization: Any
) -> None:
    chain = ChainRef.organization(organization.id)
    entry = await in_unit(settings(organization), lambda: append_one(organization, chain, claim_granted(5)))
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
    gateway = RetentionRepository()

    async def work() -> Any:
        await CheckpointRepository().add(checkpoint)
        return await gateway.apply_retention(
            organization.id, entry.chain_id, before=entry.recorded_at - dt.timedelta(days=400), checkpoint=checkpoint
        )

    result = await in_unit(settings(organization), work)
    assert (result.removed, result.through_seq) == (0, 0)
    assert await in_unit(settings(organization), lambda: gateway.legal_hold(organization.id)) is False


async def test_a_limited_reader_reads_the_projects_it_may_see_and_its_own_entries_and_trust_filters(
    journal: ApplicationContext, organization: Any
) -> None:
    colleague = uuid.uuid4()
    project, org_chain = ChainRef.project(organization.project_id), ChainRef.organization(organization.id)

    in_project, own, others = [  # three commands, so three transaction times
        await in_unit(settings(organization), lambda write=write: write())
        for write in (
            lambda: append_one(organization, project, claim_granted(1), member_id=colleague),
            lambda: append_one(organization, org_chain, claim_granted(2)),  # the reader's own, in no project
            lambda: append_one(
                organization, org_chain, claim_granted(3), member_id=colleague, trust=TrustLevel.CONSOLE
            ),
        )
    ]

    async def listed(**query: Any) -> list[uuid.UUID]:
        found = await in_unit(
            settings(organization),
            lambda: reader.entries(organization.id, EntryQuery(**query), PageRequest(limit=100)),
        )
        return [entry.id for entry in found.items if entry.id in (in_project.id, own.id, others.id)]

    me = organization.member_id
    assert await listed(readable_projects=frozenset({organization.project_id}), readable_member=me) == [
        own.id,
        in_project.id,
    ]
    assert await listed(readable_projects=frozenset(), readable_member=me) == [own.id]
    assert await listed(readable_projects=frozenset()) == []
    assert await listed() == [others.id, own.id, in_project.id]
    assert await listed(trust=TrustLevel.CONSOLE.value) == [others.id]


async def head_position(org: Any) -> int:
    async def read() -> int:
        async with unit_session() as session:
            return await positions.head(session, org.id)

    return await in_unit(settings(org), read, read_only=True)


async def test_as_of_a_position_reads_entries_heads_and_checkpoints_as_they_were(
    journal: ApplicationContext, organization: Any
) -> None:
    chain = ChainRef.project(organization.project_id)
    first = await in_unit(settings(organization), lambda: append_one(organization, chain, claim_granted(1)))
    at_first = await head_position(organization)
    second = await in_unit(settings(organization), lambda: append_one(organization, chain, claim_granted(2)))
    store = CheckpointRepository()

    def checkpoint(entry: Entry, issued_at: dt.datetime) -> Checkpoint:
        return Checkpoint(
            organization.id,
            uuid.uuid4(),
            entry.chain_id,
            ChainKind.PROJECT,
            CheckpointReason.HOURLY,
            1,
            "0" * 64,
            entry.seq,
            entry.hash,
            issued_at,
            None,
        )

    covering_first = checkpoint(first, first.recorded_at)
    covering_second = checkpoint(second, first.recorded_at)  # covers an entry the chain did not have then
    issued_later = checkpoint(first, first.recorded_at + dt.timedelta(days=1))

    async def add() -> None:
        for made in (covering_first, covering_second, issued_later):
            await store.add(made)

    await in_unit(settings(organization), add)
    query = EntryQuery(project_id=organization.project_id)

    async def read(position: int | None) -> tuple[Any, ...]:
        entries = await reader.entries(organization.id, query, PageRequest(limit=10), position=position)
        chain_now = await reader.chain(organization.id, first.chain_id, position=position)
        chains = await reader.chains(organization.id, PageRequest(limit=100), position=position)
        listed = await store.list(organization.id, first.chain_id, PageRequest(limit=10), position=position)
        return (
            [entry.id for entry in entries.items],
            chain_now.head.seq if chain_now is not None else None,
            {summary.id: summary.head.seq for summary in chains.items}.get(first.chain_id),
            {checkpoint.id for checkpoint in listed.items},
        )

    then = await in_unit(settings(organization), lambda: read(at_first), read_only=True, snapshot=True)
    now = await in_unit(settings(organization), lambda: read(None), read_only=True, snapshot=True)
    assert then == ([first.id], first.seq, first.seq, {covering_first.id})
    assert now == (
        [second.id, first.id],
        second.seq,
        second.seq,
        {covering_first.id, covering_second.id, issued_later.id},
    )
    before_any = await in_unit(settings(organization), lambda: read(0), read_only=True, snapshot=True)
    assert before_any == ([], None, None, set())


async def test_the_extent_answers_the_head_and_the_oldest_kept_position_with_its_time(
    baton: Any, journal: ApplicationContext, organization: Any
) -> None:
    chain = ChainRef.project(organization.project_id)
    await in_unit(settings(organization), lambda: append_one(organization, chain, claim_granted(1)))
    extent = await in_unit(settings(organization), lambda: SqlPositions().extent(organization.id), read_only=True)
    async with baton.connect() as connection:
        expected = await connection.fetchrow(
            "SELECT max(position) AS head, min(position) AS oldest, "
            "(SELECT committed_at FROM baton.journal_transactions WHERE org_id = $1 ORDER BY position LIMIT 1) AS at "
            "FROM baton.journal_transactions WHERE org_id = $1",
            organization.id,
        )
    assert (extent.head, extent.oldest, extent.oldest_committed_at) == (
        expected["head"],
        expected["oldest"],
        expected["at"],
    )
    assert extent.head > extent.oldest >= 1  # the organization's creation and the entry are two positions
    empty = await in_unit(settings(organization), lambda: SqlPositions().extent(uuid.uuid4()), read_only=True)
    assert (empty.head, empty.oldest, empty.oldest_committed_at) == (0, 0, None)


# -- the commit-position order of listJournalEntries -------------------------------------------------------------
LABEL_ENTRY = (
    "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, "
    "trust, payload, prev_hash, hash) VALUES ($1, $2, $3, now(), $4, 'label.created', 'label', $5, 'console', '{}', "
    "$6, sha256(convert_to($5, 'UTF8')))"
)


async def new_chain(baton: Any, org: Any) -> uuid.UUID:
    """A chain of its own (an initiative's), so concurrent writers never wait on one head."""
    chain, initiative = uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.initiatives (org_id, id, slug, name) VALUES ($1, $2, $3, 'Survey of grid operators')",
            org.id,
            initiative,
            f"survey-{initiative.hex[:8]}",
        )
        await connection.execute(
            "INSERT INTO baton.journal_chains (org_id, id, kind, initiative_id) VALUES ($1, $2, 'initiative', $3)",
            org.id,
            chain,
            initiative,
        )
    return chain


async def label_entry(connection: Any, org: Any, chain: uuid.UUID) -> uuid.UUID:
    """One label entry at the head of ``chain``, in the connection's open transaction; its id."""
    head = await connection.fetchrow("SELECT seq, hash FROM baton.baton_journal_lock_head($1)", chain)
    entry_id, seq = uuid.uuid4(), int(head["seq"]) + 1
    await connection.execute(LABEL_ENTRY, org.id, chain, seq, entry_id, f"{chain}:{seq}", head["hash"])
    return entry_id


async def labels(org: Any, page: PageRequest, **query: Any) -> Any:
    return await in_unit(
        settings(org), lambda: reader.entries(org.id, EntryQuery(subject_type="label", **query), page), read_only=True
    )


async def test_entries_list_in_commit_order_when_a_transaction_that_began_first_commits_last(
    baton: Any, journal: ApplicationContext, organization: Any
) -> None:
    first_chain, second_chain = await new_chain(baton, organization), await new_chain(baton, organization)
    async with baton.connect("baton_app") as early, baton.connect("baton_app") as late:
        began = early.transaction()
        await began.start()
        await early.execute("SELECT set_config('baton.org_id', $1, true)", str(organization.id))
        began_first = await label_entry(early, organization, first_chain)
        async with late.transaction():
            await late.execute("SELECT set_config('baton.org_id', $1, true)", str(organization.id))
            began_last = await label_entry(late, organization, second_chain)
            committed_first = await late.fetchval("SELECT baton.baton_commit_position()")
        committed_last = await early.fetchval("SELECT baton.baton_commit_position()")
        await began.commit()
    assert committed_last > committed_first
    found = await labels(organization, PageRequest(limit=10))
    times = {entry.id: entry.recorded_at for entry in found.items}
    assert times[began_first] < times[began_last]  # recorded in the other order
    assert [entry.id for entry in found.items] == [began_first, began_last]
    assert found.next_cursor is None


async def test_a_cursor_walks_the_positions_one_by_one_then_the_entries_without_a_position(
    baton: Any, journal: ApplicationContext, organization: Any
) -> None:
    chain = await new_chain(baton, organization)
    written = []
    for _ in range(3):  # three commands: three positions, newest last
        async with baton.transaction("baton_app", organization.id) as connection:
            written.append(await label_entry(connection, organization, chain))
    async with baton.transaction("baton_app", organization.id) as connection:  # one command, two entries
        two = [await label_entry(connection, organization, chain) for _ in range(2)]
    legacy_chain = await new_chain(baton, organization)
    async with baton.connect() as connection, connection.transaction():
        # rows written before positions existed: no transaction, recorded by the oldest kept position
        await connection.execute("SET LOCAL session_replication_role = replica")
        oldest = await connection.fetchval(
            "SELECT committed_at FROM baton.journal_transactions WHERE org_id = $1 ORDER BY position LIMIT 1",
            organization.id,
        )
        legacy = []
        for seq in (1, 2):
            entry_id = uuid.uuid4()
            await connection.execute(
                "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, "
                "subject_id, trust, payload, prev_hash, hash, txn_id) VALUES ($1, $2, $3, $4, $5, 'label.created', "
                "'label', 'legacy', 'imported', '{}', $6, $6, NULL)",
                organization.id,
                legacy_chain,
                seq,
                oldest,
                entry_id,
                bytes(32),
            )
            legacy.append(entry_id)
    walked: list[uuid.UUID] = []
    page = await labels(organization, PageRequest(limit=2))
    pages = 1
    walked.extend(entry.id for entry in page.items)
    while page.next_cursor is not None:
        page = await labels(organization, PageRequest.of(2, page.next_cursor))
        walked.extend(entry.id for entry in page.items)
        pages += 1
    # one transaction's entries newest sequence first; positions newest first; then the rows without a position
    assert walked == [two[1], two[0], written[2], written[1], written[0], legacy[1], legacy[0]]
    assert pages == 4
    everything = await labels(organization, PageRequest(limit=500))
    assert [entry.id for entry in everything.items] == walked


async def test_as_of_a_position_lists_the_entries_whose_position_history_retention_removed(
    baton: Any, journal: ApplicationContext, organization: Any
) -> None:
    """History retention removes old ``journal_transactions`` rows while the chain keeps its entries: those entries
    were recorded before the oldest kept position, so they existed at every moment as_of can still read."""
    chain = await new_chain(baton, organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        kept = await label_entry(connection, organization, chain)
    at_kept = await head_position(organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        later = await label_entry(connection, organization, chain)
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        oldest = await connection.fetchval(
            "SELECT committed_at FROM baton.journal_transactions WHERE org_id = $1 ORDER BY position LIMIT 1",
            organization.id,
        )
        unpositioned = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, "
            "subject_id, trust, payload, prev_hash, hash, txn_id) VALUES ($1, $2, 1, $3, $4, 'label.created', "
            "'label', 'retained', 'imported', '{}', $5, $5, NULL)",
            organization.id,
            await new_chain(baton, organization),
            oldest,
            unpositioned,
            bytes(32),
        )

    async def listed(position: int | None) -> list[uuid.UUID]:
        page = await reader.entries(
            organization.id, EntryQuery(subject_type="label"), PageRequest(limit=50), position=position
        )
        return [entry.id for entry in page.items]

    then = await in_unit(settings(organization), lambda: listed(at_kept), read_only=True, snapshot=True)
    now = await in_unit(settings(organization), lambda: listed(None), read_only=True, snapshot=True)
    assert now == [later, kept, unpositioned]
    assert then == [kept, unpositioned]


async def test_an_entry_read_as_of_a_position_existed_only_once_its_transaction_committed(
    baton: Any, journal: ApplicationContext, organization: Any
) -> None:
    chain = await new_chain(baton, organization)
    before = await head_position(organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        written = await label_entry(connection, organization, chain)
    after = await head_position(organization)

    async def read(position: int | None) -> uuid.UUID | None:
        found = await reader.entry(organization.id, written, position=position)
        return found.id if found is not None else None

    found = [
        await in_unit(settings(organization), lambda p=p: read(p), read_only=True, snapshot=True)
        for p in (before, after, None)
    ]
    assert found == [None, written, written]


async def test_an_entry_cursor_of_another_form_is_refused(journal: ApplicationContext, organization: Any) -> None:
    by_time = Cursor(("2026-12-21T09:00:00+00:00",), uuid.uuid4()).encode()
    with pytest.raises(ValidationFailed, match="cursor"):
        await labels(organization, PageRequest.of(10, by_time))


async def test_the_sessions_that_wrote_since_a_time_are_those_an_entry_names_about_something_else(
    baton: Any, journal: ApplicationContext, organization: Any
) -> None:
    """An entry about the session itself (its start, a heartbeat) is no write; as of a position, the entries
    committed by then count, and those without a kept position counted at every moment."""
    chain = ChainRef.project(organization.project_id)
    earlier, wrote, only_itself, retained, silent = (uuid.uuid4() for _ in range(5))
    await in_unit(settings(organization), lambda: append_one(organization, chain, claim_granted(1), session_id=earlier))
    since = await in_unit(settings(organization), clock.now, read_only=True)
    before_the_writes = await head_position(organization)
    await in_unit(settings(organization), lambda: append_one(organization, chain, claim_granted(2), session_id=wrote))
    about_itself = DomainEvent("session.heartbeat", "session", only_itself, {})
    await in_unit(settings(organization), lambda: append_one(organization, chain, about_itself, session_id=only_itself))
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        await connection.execute(
            "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, "
            "subject_id, trust, payload, prev_hash, hash, txn_id, session_id) VALUES ($1, $2, 1, now(), $3, "
            "'label.created', 'label', 'retained', 'imported', '{}', $4, $4, NULL, $5)",
            organization.id,
            await new_chain(baton, organization),
            uuid.uuid4(),
            bytes(32),
            retained,
        )
    asked = [earlier, wrote, only_itself, retained, silent]

    async def read(position: int | None) -> frozenset[uuid.UUID]:
        return await reader.sessions_that_wrote(organization.id, asked, since, position=position)

    now = await in_unit(settings(organization), lambda: read(None), read_only=True, snapshot=True)
    then = await in_unit(settings(organization), lambda: read(before_the_writes), read_only=True, snapshot=True)
    assert now == {wrote, retained}
    assert then == {retained}
