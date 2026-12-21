"""Journal use cases: query, verify, export, checkpoints and the external sink, retention and erasure (R9).

Every read checks the ``journal:read`` scope (``journal:export`` for an export) and then what the caller may see
(journal.domain.access): admins and auditors read the whole organization, anyone else the projects they may see and
their own entries. A ``listJournalEntries`` filter that names another member's history (their member, agent,
device or session) passes the D51 gate first, which refuses or records ``access.member_history_read`` in a unit of
its own before anything is read (ADR 0025).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import logging
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pyfly.container import service

from baton_protocol.problems import ProblemType
from baton_server.journal.application.ports import (
    ChainReader,
    ChainSummary,
    CheckpointSink,
    CheckpointStore,
    EntryQuery,
    HistorySubjects,
    Readers,
    RetentionGateway,
    TextStore,
)
from baton_server.journal.domain.access import Reader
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
from baton_server.shared.kernel.events import ChainKind, ChainRef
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


CHAIN_SCAN_PAGE = 500
"""Chains read per round trip when a project's chain is looked up by its project."""


@dataclass(frozen=True, slots=True)
class SinkState:
    healthy: bool
    stale_chains: tuple[uuid.UUID, ...]
    failed_writes: int


@service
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


@service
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
        *,
        subjects: HistorySubjects | None = None,
        readers: Readers | None = None,
    ) -> None:
        self._reader = reader
        self._texts = texts
        self._checkpoints = checkpoints
        self._sink = sink
        self._retention = retention
        self._writer = writer
        self._clock = clock
        self._subjects = subjects
        self._readers = readers

    async def reader_of(self, principal: Principal) -> Reader:
        """What the caller may read; without a project directory a reader sees only their own entries. A token
        limited to some projects (a delegation) reads those projects only, whatever its member's role."""
        limited = principal.project_ids is not None
        role = None if limited else principal.org_role
        whole = Reader.of(principal.member_id, role, frozenset())
        if whole.whole_organization:
            return whole
        if self._readers is None:
            return whole
        projects = await self._readers.visible_projects(principal)
        if principal.project_ids is not None:
            projects = projects & principal.project_ids
        return Reader.of(principal.member_id, role, projects)

    async def item_id(self, org_id: uuid.UUID, human_id: str) -> uuid.UUID | None:
        return await self._readers.item_id(org_id, human_id) if self._readers is not None else None

    async def list_entries(
        self,
        principal: Principal,
        query: EntryQuery,
        page: PageRequest,
        *,
        filters: Sequence[str] = (),
        reason_header: str | None = None,
    ) -> Page[Entry]:
        """Newest first. ``filters`` names every filter of the request (recorded with a history read)."""
        require_journal_reader(principal)
        await self._permit_history(principal, query, filters, reason_header)
        reader = await self.reader_of(principal)
        scoped = dataclasses.replace(
            query,
            readable_projects=None if reader.whole_organization else reader.projects,
            readable_member=None if reader.whole_organization else principal.member_id,
        )
        found = await self._reader.entries(principal.org_id, scoped, page)
        # The repository applies the same limits; checking each row again keeps a reader inside them whatever the
        # query did (a page may then hold fewer rows than its limit, with a cursor to the next one).
        kept = [
            entry
            for entry in found.items
            if reader.sees_entry(project_id=entry.project_id, member_id=entry.attribution.member_id)
            and (query.trust is None or entry.attribution.trust.value == query.trust)
        ]
        return Page(kept, found.next_cursor)

    async def _permit_history(
        self, principal: Principal, query: EntryQuery, filters: Sequence[str], reason_header: str | None
    ) -> None:
        """D51: every other member a member, agent, device or session filter names passes the gate."""
        named: set[uuid.UUID] = set()
        if query.member_id is not None:
            named.add(query.member_id)
        if query.agent_id is not None or query.device_id is not None or query.session_id is not None:
            subjects = self._subjects
            if subjects is None:
                raise RuntimeError("the journal was built without its history gate")
            if query.agent_id is not None:
                member = await subjects.agent_member(principal.org_id, query.agent_id)
                if member is not None:
                    named.add(member)
            if query.device_id is not None:
                member = await subjects.device_member(principal.org_id, query.device_id)
                if member is not None:
                    named.add(member)
            if query.session_id is not None:
                session = await subjects.session_subject(principal, query.session_id)
                if session is not None and session.member_id is not None and not session.listable:
                    named.add(session.member_id)
        others = sorted(member for member in named if member != principal.member_id)
        if not others:
            return
        if self._subjects is None:
            raise RuntimeError("the journal was built without its history gate")
        for member in others:
            await self._subjects.permit_history_read(
                principal, subject_member_id=member, filters=filters, reason_header=reason_header
            )

    async def get_entry(self, principal: Principal, entry_id: uuid.UUID) -> Entry:
        require_journal_reader(principal)
        entry = await self._reader.entry(principal.org_id, entry_id)
        reader = await self.reader_of(principal)
        if entry is None or not reader.sees_entry(project_id=entry.project_id, member_id=entry.attribution.member_id):
            raise NotFound("journal entry")
        return entry

    async def list_chains(self, principal: Principal, page: PageRequest) -> Page[ChainSummary]:
        require_journal_reader(principal)
        reader = await self.reader_of(principal)
        found = await self._reader.chains(principal.org_id, page)
        return Page([chain for chain in found.items if reader.sees_chain(chain.ref)], found.next_cursor)

    async def latest_checkpoints(
        self, org_id: uuid.UUID, chain_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, Checkpoint]:
        found: dict[uuid.UUID, Checkpoint] = {}
        for chain_id in chain_ids:
            latest = await self._checkpoints.latest(org_id, chain_id)
            if latest is not None:
                found[chain_id] = latest
        return found

    async def visible_chain(self, principal: Principal, chain_id: uuid.UUID) -> ChainSummary:
        """The chain, or 404 when it is unknown or the caller may not see it."""
        require_journal_reader(principal)
        summary = await self._reader.chain(principal.org_id, chain_id)
        if summary is None or not (await self.reader_of(principal)).sees_chain(summary.ref):
            raise NotFound("chain")
        return summary

    async def project_chain(self, principal: Principal, project_id: uuid.UUID) -> ChainSummary:
        """The project's chain, or 404 when the project has none or the caller may not see it."""
        require_journal_reader(principal)
        if not (await self.reader_of(principal)).sees_chain(ChainRef.project(project_id)):
            raise NotFound("chain")
        page = PageRequest(limit=CHAIN_SCAN_PAGE)
        while True:
            chains = await self._reader.chains(principal.org_id, page)
            for summary in chains.items:
                if summary.ref == ChainRef.project(project_id):
                    return summary
            if chains.next_cursor is None:
                raise NotFound("chain")
            page = PageRequest.of(CHAIN_SCAN_PAGE, chains.next_cursor)

    async def list_checkpoints(self, principal: Principal, chain_id: uuid.UUID, page: PageRequest) -> Page[Checkpoint]:
        await self.visible_chain(principal, chain_id)
        return await self._checkpoints.list(principal.org_id, chain_id, page)

    async def verify(
        self, principal: Principal, chain_id: uuid.UUID, *, to_seq: int | None = None
    ) -> VerificationResult:
        """In one REPEATABLE READ snapshot (the caller's unit of work), against the sink's checkpoints. The walk
        always starts at the first retained entry, whose link the retention checkpoint anchors; ``to_seq`` ends it
        early (a prefix)."""
        await self.visible_chain(principal, chain_id)
        return await self.verify_chain(principal.org_id, chain_id, to_seq=to_seq)

    async def verify_chain(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, *, to_seq: int | None = None
    ) -> VerificationResult:
        head = await self._reader.head(org_id, chain_id)
        if head is None:
            raise NotFound("chain")
        try:
            external = await self._sink.read_all(org_id, chain_id)
        except OSError:
            return sink_unreadable(head)
        last = head.seq if to_seq is None else min(to_seq, head.seq)
        walk = self._reader.walk(org_id, chain_id, head.first_retained_seq, last)
        result = await verify_chain(head, walk, external, through_seq=to_seq)
        return await self._with_database_ids(org_id, chain_id, result, external)

    async def now(self) -> dt.datetime:
        return await self._clock.now()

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

        return dataclasses.replace(
            result, anchored_by=mapped(result.anchored_by), at_checkpoint=mapped(result.at_checkpoint)
        )

    async def export(
        self,
        principal: Principal,
        chain_id: uuid.UUID,
        from_seq: int | None,
        to_seq: int | None,
        *,
        since: dt.datetime | None = None,
        until: dt.datetime | None = None,
    ) -> AsyncIterator[Mapping[str, Any]]:
        """The NDJSON lines of contracts/events.md: a header, one line per entry, one per checkpoint in range.

        A project chain goes to the project's readers, the organization's and initiatives' chains to admins and
        auditors only. Texts travel only with ``journal:export`` for an admin or auditor; an erased text is null
        (C-BE-28, ADR 0016). ``since`` and ``until`` keep the entries recorded in ``[since, until)``."""
        if not principal.has_scope(Scope.JOURNAL_EXPORT):
            raise Forbidden("The journal:export scope is required.", slug=ProblemType.INSUFFICIENT_SCOPE)
        summary = await self._reader.chain(principal.org_id, chain_id)
        reader = await self.reader_of(principal)
        if summary is None or not reader.sees_chain(summary.ref):
            raise NotFound("chain")
        if not reader.exports_chain(summary.ref):
            raise Forbidden("This chain is exported to admins and auditors only.")
        first = max(from_seq or summary.head.first_retained_seq, summary.head.first_retained_seq)
        last = min(to_seq or summary.head.seq, summary.head.seq)
        with_texts = can_read_texts(principal) and reader.reads_texts
        checkpoint = await self._writer.write(summary, CheckpointReason.EXPORT, principal.org_id)
        return self._export_lines(principal.org_id, chain_id, first, last, with_texts, checkpoint, since, until)

    async def _export_lines(
        self,
        org_id: uuid.UUID,
        chain_id: uuid.UUID,
        first: int,
        last: int,
        with_texts: bool,
        latest: Checkpoint,
        since: dt.datetime | None = None,
        until: dt.datetime | None = None,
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
            if (since is not None and entry.recorded_at < since) or (until is not None and entry.recorded_at >= until):
                continue
            line: dict[str, Any] = {"entry": entry.content(), "prev_hash": entry.prev_hash, "hash": entry.hash}
            if with_texts and entry.text_refs:
                bodies = await self._texts.bodies(org_id, [text_id for _, text_id, _ in entry.text_refs])
                line["texts"] = {
                    str(text_id): (bodies[text_id].body if text_id in bodies else None)
                    for _, text_id, _ in entry.text_refs
                }
            yield line
        try:
            archived = await self._sink.read_all(org_id, chain_id)
        except OSError:
            # The export is not the auditor's anchor: they verify against the sink with their own credentials
            # (contracts/events.md, "Verification"). Without a readable sink it carries the database's checkpoints.
            log.warning("checkpoint sink unreadable; the export carries the stored checkpoints")
            archived = await self._stored_checkpoints(org_id, chain_id)
        for checkpoint in archived:
            if first <= checkpoint.last_seq <= last or checkpoint.digest == latest.digest:
                yield {"checkpoint": checkpoint.body(), "digest": checkpoint.digest}

    async def _stored_checkpoints(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> list[Checkpoint]:
        stored: list[Checkpoint] = []
        page = PageRequest(limit=CHAIN_SCAN_PAGE)
        while True:
            chunk = await self._checkpoints.list(org_id, chain_id, page)
            stored.extend(chunk.items)
            if chunk.next_cursor is None:
                return sorted(stored, key=lambda checkpoint: (checkpoint.last_seq, checkpoint.issued_at))
            page = PageRequest.of(CHAIN_SCAN_PAGE, chunk.next_cursor)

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
