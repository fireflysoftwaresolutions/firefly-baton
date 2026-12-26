"""In-memory journal ports with the database's guards: gapless sequences, compare-and-swap heads, no updates."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import AsyncIterator, Collection, Mapping, Sequence
from typing import Any

from baton_server.identity.domain.history import HistoryOperation, permit_history_read
from baton_server.journal.application.ports import (
    ChainSummary,
    EntryQuery,
    RetentionResult,
    SessionSubject,
    TextView,
)
from baton_server.journal.application.services import JournalService
from baton_server.journal.domain.entries import ChainHead, Entry, StoredText
from baton_server.journal.domain.verification import Checkpoint, StoredEntryForVerification
from baton_server.shared.kernel.events import ChainRef
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest, page_of
from baton_server.shared.kernel.principal import Principal


class MemoryJournal:
    """JournalPort, ChainReader, TextStore, TextWriter, CheckpointStore and RetentionGateway in one object."""

    def __init__(self) -> None:
        self.chain_refs: dict[uuid.UUID, ChainRef] = {}
        self.chain_ids: dict[tuple[uuid.UUID, ChainRef], uuid.UUID] = {}
        self.heads: dict[uuid.UUID, ChainHead] = {}
        self.entries_by_chain: dict[uuid.UUID, list[Entry]] = {}
        self.texts: dict[uuid.UUID, StoredText] = {}
        self.erased: set[uuid.UUID] = set()
        self.checkpoints: list[Checkpoint] = []
        self.sink_refs: dict[uuid.UUID, str] = {}
        self.lock_order: list[uuid.UUID] = []
        self.checkpoint_locks: list[uuid.UUID] = []
        self.hold = False
        self.retention = 13
        self.organization_ids: list[uuid.UUID] = []
        self.created_at = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)

    # JournalPort
    async def chain_id(self, org_id: uuid.UUID, chain: ChainRef) -> uuid.UUID:
        key = (org_id, chain)
        if key not in self.chain_ids:
            chain_id = uuid.uuid4()
            self.chain_ids[key] = chain_id
            self.chain_refs[chain_id] = chain
            self.heads[chain_id] = ChainHead(chain_id, 0, "0" * 64)
            self.entries_by_chain[chain_id] = []
        return self.chain_ids[key]

    async def lock_head(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> ChainHead:
        self.lock_order.append(chain_id)
        return self.heads[chain_id]

    async def append(self, entries: Sequence[Entry]) -> None:
        for entry in entries:
            head = self.heads[entry.chain_id]
            if entry.seq != head.seq + 1 or entry.prev_hash != head.hash:
                raise RuntimeError("40001: the chain guard refused the append")
            self.heads[entry.chain_id] = dataclasses.replace(head, seq=entry.seq, hash=entry.hash)
            self.entries_by_chain[entry.chain_id].append(entry)
            for text in entry.texts:
                self.texts[text.id] = text

    # TextWriter
    async def add(self, org_id: uuid.UUID, text: StoredText) -> None:
        self.texts[text.id] = text

    # TextStore
    async def bodies(self, org_id: uuid.UUID, text_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, TextView]:
        return {
            text_id: TextView(
                text_id,
                self.texts[text_id].field,
                None if text_id in self.erased else self.texts[text_id].body,
                self.texts[text_id].author_member_id,
                text_id in self.erased,
            )
            for text_id in text_ids
            if text_id in self.texts
        }

    # ChainReader
    def summary(self, chain_id: uuid.UUID) -> ChainSummary:
        return ChainSummary(chain_id, self.chain_refs[chain_id], self.heads[chain_id], self.created_at)

    async def chains(self, org_id: uuid.UUID, page: PageRequest, *, position: int | None = None) -> Page[ChainSummary]:
        """Chains of the present: the memory journal keeps no history, so ``position`` reads the same."""
        ordered = sorted(self.chain_refs)
        if page.after is not None:
            after = page.after.id
            ordered = [chain_id for chain_id in ordered if after is not None and chain_id > after]
        rows = [self.summary(chain_id) for chain_id in ordered[: page.limit + 1]]
        return page_of(rows, page, lambda row: Cursor(None, row.id))

    async def chain(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, *, position: int | None = None
    ) -> ChainSummary | None:
        return self.summary(chain_id) if chain_id in self.chain_refs else None

    async def head(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> ChainHead | None:
        return self.heads.get(chain_id)

    async def entry(self, org_id: uuid.UUID, entry_id: uuid.UUID, *, position: int | None = None) -> Entry | None:
        """The entry of the present: the memory journal keeps no history, so ``position`` reads the same."""
        for entries in self.entries_by_chain.values():
            for entry in entries:
                if entry.id == entry_id:
                    return entry
        return None

    async def entries(
        self, org_id: uuid.UUID, query: EntryQuery, page: PageRequest, *, position: int | None = None
    ) -> Page[Entry]:
        rows = [
            entry
            for entries in self.entries_by_chain.values()
            for entry in entries
            if (query.subject_id is None or entry.subject_id == query.subject_id)
            and (query.chain_id is None or entry.chain_id == query.chain_id)
            and (query.member_id is None or entry.attribution.member_id == query.member_id)
            and (query.member_ids is None or entry.attribution.member_id in query.member_ids)
            and (query.session_id is None or entry.attribution.session_id == query.session_id)
        ]  # readable_projects is left to the service's own check, as the database's filter is not written yet
        rows.sort(key=lambda entry: (entry.recorded_at, entry.id), reverse=True)
        return page_of(rows[: page.limit + 1], page, lambda row: Cursor(None, row.id))

    async def sessions_that_wrote(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], since: dt.datetime, *, position: int | None = None
    ) -> frozenset[uuid.UUID]:
        """The memory journal keeps no history, so ``position`` reads the same."""
        return frozenset(
            session_id
            for entries in self.entries_by_chain.values()
            for entry in entries
            if (session_id := entry.attribution.session_id) is not None
            and session_id in session_ids
            and entry.recorded_at >= since
            and entry.subject_type != "session"
        )

    async def walk(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, from_seq: int, to_seq: int
    ) -> AsyncIterator[StoredEntryForVerification]:
        for entry in self.entries_by_chain[chain_id]:
            if from_seq <= entry.seq <= to_seq:
                yield StoredEntryForVerification(entry.seq, entry.content(), entry.prev_hash, entry.hash)

    async def export(self, org_id: uuid.UUID, chain_id: uuid.UUID, from_seq: int, to_seq: int) -> AsyncIterator[Entry]:
        for entry in self.entries_by_chain[chain_id]:
            if from_seq <= entry.seq <= to_seq:
                yield entry

    async def changed_chains(self, org_id: uuid.UUID, since: dt.datetime) -> Sequence[uuid.UUID]:
        return [
            chain_id
            for chain_id, entries in self.entries_by_chain.items()
            if any(entry.recorded_at >= since for entry in entries)
        ]

    # CheckpointStore
    async def latest(self, org_id: uuid.UUID, chain_id: uuid.UUID, *, position: int | None = None) -> Checkpoint | None:
        mine = [checkpoint for checkpoint in self.checkpoints if checkpoint.chain_id == chain_id]
        return max(mine, key=lambda checkpoint: (checkpoint.last_seq, checkpoint.issued_at)) if mine else None

    async def list(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, page: PageRequest, *, position: int | None = None
    ) -> Page[Checkpoint]:
        """Checkpoints of the present: the memory journal keeps no history, so ``position`` reads the same."""
        mine = [checkpoint for checkpoint in self.checkpoints if checkpoint.chain_id == chain_id]
        return page_of(mine[: page.limit + 1], page, lambda row: Cursor(None, row.id))

    async def record_sink(self, org_id: uuid.UUID, checkpoint_id: uuid.UUID, sink_ref: str) -> None:
        self.sink_refs.setdefault(checkpoint_id, sink_ref)

    async def add_checkpoint(self, checkpoint: Checkpoint) -> None:
        self.checkpoints.append(checkpoint)

    async def lock_chain(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> ChainHead:
        """One writer at a time, as the repository's lock: the memory journal has no concurrent units."""
        self.checkpoint_locks.append(chain_id)
        return self.heads[chain_id]

    async def stale_chains(self, org_id: uuid.UUID, *, before: dt.datetime) -> Sequence[uuid.UUID]:
        """As the repository's statement: the first entry past the newest checkpoint with a sink reference."""
        stale: list[uuid.UUID] = []
        for chain_id in sorted(self.entries_by_chain):
            written = [
                checkpoint.last_seq
                for checkpoint in self.checkpoints
                if checkpoint.chain_id == chain_id and checkpoint.id in self.sink_refs
            ]
            covered = max(written, default=0)
            waiting = next((entry for entry in self.entries_by_chain[chain_id] if entry.seq > covered), None)
            if waiting is not None and waiting.recorded_at < before:
                stale.append(chain_id)
        return stale

    # RetentionGateway
    async def apply_retention(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, *, before: dt.datetime, checkpoint: Checkpoint
    ) -> RetentionResult:
        entries = self.entries_by_chain[chain_id]
        old = [entry for entry in entries if entry.recorded_at < before]
        if not old:
            return RetentionResult(0, self.heads[chain_id].first_retained_seq - 1)
        last_removed = old[-1]
        self.entries_by_chain[chain_id] = [entry for entry in entries if entry.seq > last_removed.seq]
        head = self.heads[chain_id]
        self.heads[chain_id] = dataclasses.replace(
            head, first_retained_seq=last_removed.seq + 1, retained_prev_hash=last_removed.hash
        )
        return RetentionResult(len(old), last_removed.seq)

    async def erase_texts(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        mine = [text_id for text_id, text in self.texts.items() if text.author_member_id == member_id]
        self.erased.update(mine)
        return len(mine)

    async def legal_hold(self, org_id: uuid.UUID) -> bool:
        return self.hold

    async def retention_months(self, org_id: uuid.UUID) -> int:
        return self.retention

    async def organizations(self) -> list[uuid.UUID]:
        return list(self.organization_ids)


class CheckpointStoreView:
    """The CheckpointStore face of MemoryJournal (``add`` is taken by the TextWriter face)."""

    def __init__(self, journal: MemoryJournal) -> None:
        self._journal = journal

    async def add(self, checkpoint: Checkpoint) -> None:
        await self._journal.add_checkpoint(checkpoint)

    async def latest(self, org_id: uuid.UUID, chain_id: uuid.UUID, *, position: int | None = None) -> Checkpoint | None:
        return await self._journal.latest(org_id, chain_id, position=position)

    async def list(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, page: PageRequest, *, position: int | None = None
    ) -> Page[Checkpoint]:
        return await self._journal.list(org_id, chain_id, page, position=position)

    async def record_sink(self, org_id: uuid.UUID, checkpoint_id: uuid.UUID, sink_ref: str) -> None:
        await self._journal.record_sink(org_id, checkpoint_id, sink_ref)

    async def lock_chain(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> ChainHead:
        return await self._journal.lock_chain(org_id, chain_id)

    async def stale_chains(self, org_id: uuid.UUID, *, before: dt.datetime) -> Sequence[uuid.UUID]:
        return await self._journal.stale_chains(org_id, before=before)


class MemorySink:
    def __init__(self) -> None:
        self.written: dict[str, Checkpoint] = {}
        self.fail = False

    async def write(self, checkpoint: Checkpoint) -> str:
        if self.fail:
            raise OSError("sink unreachable")
        name = checkpoint.sink_name
        if name in self.written:
            raise FileExistsError(name)
        self.written[name] = checkpoint
        return f"memory:{name}"

    async def read_all(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> Sequence[Checkpoint]:
        mine = [checkpoint for checkpoint in self.written.values() if checkpoint.chain_id == chain_id]
        return sorted(mine, key=lambda checkpoint: checkpoint.last_seq)

    async def healthy(self) -> bool:
        return not self.fail


class MemoryReaders:
    """``Readers``: the projects each member may see, the case-sensitive ones, and work items by human id."""

    def __init__(self) -> None:
        self.projects: dict[uuid.UUID | None, frozenset[uuid.UUID]] = {}
        self.items: dict[str, uuid.UUID] = {}
        self.case_sensitive_projects: set[uuid.UUID] = set()

    async def visible_projects(self, principal: Principal) -> frozenset[uuid.UUID]:
        return self.projects.get(principal.member_id, frozenset())

    async def item_id(self, org_id: uuid.UUID, human_id: str) -> uuid.UUID | None:
        return self.items.get(human_id)

    async def case_sensitive(self, org_id: uuid.UUID, project_id: uuid.UUID) -> bool:
        return project_id in self.case_sensitive_projects


class MemorySubjects:
    """``HistorySubjects`` with identity's D51 rule: another member's history needs the admin or auditor role and a
    reason of 10 to 500 characters; each permitted read is recorded."""

    def __init__(self) -> None:
        self.agents: dict[uuid.UUID, uuid.UUID] = {}
        self.devices: dict[uuid.UUID, uuid.UUID] = {}
        self.sessions: dict[uuid.UUID, SessionSubject] = {}
        self.permitted: list[tuple[uuid.UUID, uuid.UUID, tuple[str, ...], str]] = []

    async def agent_member(self, org_id: uuid.UUID, agent_id: uuid.UUID) -> uuid.UUID | None:
        return self.agents.get(agent_id)

    async def device_member(self, org_id: uuid.UUID, device_id: uuid.UUID) -> uuid.UUID | None:
        return self.devices.get(device_id)

    async def session_subject(self, principal: Principal, session_id: uuid.UUID) -> SessionSubject | None:
        return self.sessions.get(session_id)

    async def permit_history_read(
        self, principal: Principal, *, subject_member_id: uuid.UUID, filters: Sequence[str], reason_header: str | None
    ) -> None:
        read = permit_history_read(
            reader_role=principal.org_role,
            reader_member_id=principal.member_id,
            subject_member_id=subject_member_id,
            operation=HistoryOperation.LIST_JOURNAL_ENTRIES,
            filters=filters,
            reason_header=reason_header,
        )
        reader = principal.member_id or uuid.UUID(int=0)
        self.permitted.append((reader, read.subject_member_id, read.filters, read.reason))


async def exported(
    service: JournalService,
    principal: Principal,
    chain_id: uuid.UUID,
    from_seq: int | None = None,
    to_seq: int | None = None,
) -> list[Mapping[str, Any]]:
    """An export's lines: its checkpoint, then its lines, as ``ExportJournalHandler`` runs them in two units."""
    checkpoint = await service.export_checkpoint(principal, chain_id)
    return [line async for line in await service.export_lines(principal, checkpoint, from_seq, to_seq)]
