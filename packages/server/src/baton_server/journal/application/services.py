"""Journal use cases: query, verify, export, checkpoints and the external sink, retention and erasure (R9)."""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from baton_server.journal.application.ports import (
    ChainReader,
    ChainSummary,
    CheckpointSink,
    CheckpointStore,
    EntryQuery,
    RetentionGateway,
    TextStore,
)
from baton_server.journal.domain.entries import Entry
from baton_server.journal.domain.verification import (
    Checkpoint,
    CheckpointReason,
    VerificationResult,
    checkpoint_due,
    sink_unreadable,
    verify_chain,
)
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, NotFound
from baton_server.shared.kernel.events import ChainKind
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, Scope

log = logging.getLogger(__name__)

SINK_LAG_ALERT = dt.timedelta(hours=2)


def require_journal_reader(principal: Principal) -> None:
    if not principal.has_scope(Scope.JOURNAL_READ):
        raise Forbidden("The journal:read scope is required.")


def can_read_texts(principal: Principal) -> bool:
    """Exports include texts only with ``journal:export`` for readers who may see texts (C-BE-28)."""
    return principal.has_scope(Scope.JOURNAL_EXPORT) and principal.org_role in (OrgRole.ADMIN, OrgRole.AUDITOR)


@dataclass(frozen=True, slots=True)
class SinkState:
    healthy: bool
    stale_chains: tuple[uuid.UUID, ...]
    failed_writes: int


class CheckpointWriter:
    """Writes checkpoints to the database and the external sink, retrying failed sink writes (C-BE-27)."""

    def __init__(self, store: CheckpointStore, sink: CheckpointSink, clock: DatabaseClock) -> None:
        self._store = store
        self._sink = sink
        self._clock = clock
        self.failed_writes = 0
        self._unwritten: dict[uuid.UUID, Checkpoint] = {}

    async def write(self, summary: ChainSummary, reason: CheckpointReason, org_id: uuid.UUID) -> Checkpoint:
        previous = await self._store.latest(org_id, summary.id)
        checkpoint = Checkpoint(
            org_id=org_id,
            id=uuid7(),
            chain_id=summary.id,
            chain_kind=summary.ref.kind,
            reason=reason,
            first_seq=summary.head.first_retained_seq,
            first_prev_hash=summary.head.retained_prev_hash,
            last_seq=summary.head.seq,
            last_hash=summary.head.hash,
            issued_at=await self._clock.now(),
            prev_checkpoint=previous.digest if previous is not None else None,
        )
        await self._store.add(checkpoint)
        await self._push(checkpoint)
        return checkpoint

    async def _push(self, checkpoint: Checkpoint) -> None:
        try:
            reference = await self._sink.write(checkpoint)
        except OSError:
            self.failed_writes += 1
            self._unwritten[checkpoint.id] = checkpoint
            log.warning("checkpoint sink write failed", extra={"checkpoint": str(checkpoint.id)})
            return
        self._unwritten.pop(checkpoint.id, None)
        await self._store.record_sink(checkpoint.org_id, checkpoint.id, reference)

    async def retry_unwritten(self) -> int:
        """Retry every checkpoint whose sink write failed; returns how many are still unwritten."""
        for checkpoint in list(self._unwritten.values()):
            await self._push(checkpoint)
        return len(self._unwritten)

    def pending(self) -> Sequence[Checkpoint]:
        return tuple(self._unwritten.values())


class JournalService:
    def __init__(
        self,
        reader: ChainReader,
        texts: TextStore,
        checkpoints: CheckpointStore,
        sink: CheckpointSink,
        retention: RetentionGateway,
        writer: CheckpointWriter,
        clock: DatabaseClock,
    ) -> None:
        self._reader = reader
        self._texts = texts
        self._checkpoints = checkpoints
        self._sink = sink
        self._retention = retention
        self._writer = writer
        self._clock = clock

    async def list_entries(self, principal: Principal, query: EntryQuery, page: PageRequest) -> Page[Entry]:
        require_journal_reader(principal)
        return await self._reader.entries(principal.org_id, query, page)

    async def get_entry(self, principal: Principal, entry_id: uuid.UUID) -> Entry:
        require_journal_reader(principal)
        entry = await self._reader.entry(principal.org_id, entry_id)
        if entry is None:
            raise NotFound("journal entry")
        return entry

    async def list_chains(self, principal: Principal, page: PageRequest) -> Page[ChainSummary]:
        require_journal_reader(principal)
        return await self._reader.chains(principal.org_id, page)

    async def list_checkpoints(self, principal: Principal, chain_id: uuid.UUID, page: PageRequest) -> Page[Checkpoint]:
        require_journal_reader(principal)
        if await self._reader.chain(principal.org_id, chain_id) is None:
            raise NotFound("chain")
        return await self._checkpoints.list(principal.org_id, chain_id, page)

    async def verify(self, principal: Principal, chain_id: uuid.UUID) -> VerificationResult:
        """In one REPEATABLE READ snapshot (the caller's unit of work), against the sink's checkpoints."""
        require_journal_reader(principal)
        return await self.verify_chain(principal.org_id, chain_id)

    async def verify_chain(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> VerificationResult:
        head = await self._reader.head(org_id, chain_id)
        if head is None:
            raise NotFound("chain")
        try:
            external = await self._sink.read_all(org_id, chain_id)
        except OSError:
            return sink_unreadable(head)
        walk = self._reader.walk(org_id, chain_id, head.first_retained_seq, head.seq)
        result = await verify_chain(head, walk, external)
        return await self._with_database_ids(org_id, chain_id, result, external)

    async def _with_database_ids(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, result: VerificationResult, external: Sequence[Checkpoint]
    ) -> VerificationResult:
        """A sink body holds no checkpoint id: name the database checkpoint with the same digest instead."""
        wanted = {checkpoint.id: checkpoint.digest for checkpoint in external}
        if result.anchored_by not in wanted and result.at_checkpoint not in wanted:
            return result
        ids: dict[str, uuid.UUID] = {}
        page = PageRequest(limit=500)
        while True:
            chunk = await self._checkpoints.list(org_id, chain_id, page)
            ids.update({checkpoint.digest: checkpoint.id for checkpoint in chunk.items})
            if chunk.next_cursor is None:
                break
            page = PageRequest.of(500, chunk.next_cursor)

        def mapped(value: uuid.UUID | None) -> uuid.UUID | None:
            if value is None or value not in wanted:
                return value
            return ids.get(wanted[value], value)

        import dataclasses

        return dataclasses.replace(
            result, anchored_by=mapped(result.anchored_by), at_checkpoint=mapped(result.at_checkpoint)
        )

    async def export(
        self, principal: Principal, chain_id: uuid.UUID, from_seq: int | None, to_seq: int | None
    ) -> AsyncIterator[Mapping[str, Any]]:
        """The NDJSON lines of contracts/events.md: a header, one line per entry, one per checkpoint in range."""
        if not principal.has_scope(Scope.JOURNAL_EXPORT):
            raise Forbidden("The journal:export scope is required.")
        summary = await self._reader.chain(principal.org_id, chain_id)
        if summary is None:
            raise NotFound("chain")
        first = max(from_seq or summary.head.first_retained_seq, summary.head.first_retained_seq)
        last = min(to_seq or summary.head.seq, summary.head.seq)
        with_texts = can_read_texts(principal)
        checkpoint = await self._writer.write(summary, CheckpointReason.EXPORT, principal.org_id)
        return self._export_lines(principal.org_id, chain_id, first, last, with_texts, checkpoint)

    async def _export_lines(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, first: int, last: int, with_texts: bool, latest: Checkpoint
    ) -> AsyncIterator[Mapping[str, Any]]:
        yield {
            "format": "baton-journal-export",
            "v": 1,
            "org": str(org_id),
            "chain": str(chain_id),
            "from_seq": first,
            "to_seq": last,
        }
        async for entry in self._reader.export(org_id, chain_id, first, last):
            line: dict[str, Any] = {"entry": entry.content(), "prev_hash": entry.prev_hash, "hash": entry.hash}
            if with_texts and entry.text_refs:
                bodies = await self._texts.bodies(org_id, [text_id for _, text_id, _ in entry.text_refs])
                line["texts"] = {
                    str(text_id): (bodies[text_id].body if text_id in bodies else None)
                    for _, text_id, _ in entry.text_refs
                }
            yield line
        for checkpoint in await self._sink.read_all(org_id, chain_id):
            if first <= checkpoint.last_seq <= last or checkpoint.id == latest.id:
                yield {"checkpoint": checkpoint.body(), "digest": checkpoint.digest}

    async def run_checkpoints(self, org_id: uuid.UUID, since: dt.datetime) -> list[Checkpoint]:
        """The hourly job: a checkpoint for each chain that changed, or that grew by 10,000 entries."""
        written: list[Checkpoint] = []
        changed = set(await self._reader.changed_chains(org_id, since))
        page = PageRequest(limit=500)
        while True:
            chains = await self._reader.chains(org_id, page)
            for summary in chains.items:
                latest = await self._checkpoints.latest(org_id, summary.id)
                reason = checkpoint_due(
                    head_seq=summary.head.seq,
                    last_checkpoint_seq=latest.last_seq if latest else 0,
                    changed_since_hour=summary.id in changed,
                )
                if reason is not None:
                    written.append(await self._writer.write(summary, reason, org_id))
            if chains.next_cursor is None:
                break
            page = PageRequest.of(500, chains.next_cursor)
        await self._writer.retry_unwritten()
        return written

    async def sink_state(self, org_id: uuid.UUID) -> SinkState:
        """Readiness and the lag alert: the newest external checkpoint of a changed chain older than 2 hours."""
        now = await self._clock.now()
        stale: list[uuid.UUID] = []
        for chain_id in await self._reader.changed_chains(org_id, now - SINK_LAG_ALERT):
            external = await self._sink.read_all(org_id, chain_id)
            newest = max((checkpoint.issued_at for checkpoint in external), default=None)
            if newest is None or now - newest > SINK_LAG_ALERT:
                stale.append(chain_id)
        healthy = await self._sink.healthy() and not self._writer.pending()
        return SinkState(healthy, tuple(stale), self._writer.failed_writes)

    async def apply_retention(self, org_id: uuid.UUID, retention_months: int) -> list[tuple[uuid.UUID, int]]:
        """Remove entries older than the retention period from the oldest end, each chain after a checkpoint.

        Nothing is removed under a legal hold. A chain keeps verifying because the verifier starts at
        ``first_retained_seq`` with the retention checkpoint's ``first_prev_hash`` (AC-49).
        """
        if await self._retention.legal_hold(org_id):
            return []
        now = await self._clock.now()
        before = _months_before(now, retention_months)
        removed: list[tuple[uuid.UUID, int]] = []
        page = PageRequest(limit=500)
        while True:
            chains = await self._reader.chains(org_id, page)
            for summary in chains.items:
                checkpoint = await self._writer.write(summary, CheckpointReason.RETENTION, org_id)
                result = await self._retention.apply_retention(org_id, summary.id, before=before, checkpoint=checkpoint)
                if result.removed:
                    removed.append((summary.id, result.removed))
            if chains.next_cursor is None:
                break
            page = PageRequest.of(500, chains.next_cursor)
        return removed

    async def erase_member_texts(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """Erasure deletes bodies and salts only; every commitment, and so every hash, stays (AC-45)."""
        return await self._retention.erase_texts(org_id, member_id)


def _months_before(moment: dt.datetime, months: int) -> dt.datetime:
    year, month = moment.year, moment.month - months
    while month <= 0:
        month += 12
        year -= 1
    day = min(moment.day, 28)
    return moment.replace(year=year, month=month, day=day)


def chain_kind_of(summary: ChainSummary) -> ChainKind:
    return summary.ref.kind
