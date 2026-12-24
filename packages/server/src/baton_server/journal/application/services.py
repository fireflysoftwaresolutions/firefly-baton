"""Journal use cases: query, verify, export, checkpoints and the external sink, retention and erasure (R9).

Every read checks the ``journal:read`` scope (``journal:export`` for an export) and then what the caller may see
(journal.domain.access): admins and auditors read the whole organization, anyone else the projects they may see and
their own entries. A ``listJournalEntries`` filter that names another member's history (their member, agent,
device or session) passes the D51 gate first, which refuses or records ``access.member_history_read`` in a unit of
its own before anything is read (ADR 0025).

The checkpoint pass and retention run a page of chains per call, so their jobs (``jobs.py``) keep each unit short;
failed sink writes and verifications that do not verify are counted in ``shared.observability.metrics``.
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
from baton_server.journal.application.api import Journal
from baton_server.journal.application.ports import (
    AsOf,
    ChainReader,
    ChainSummary,
    CheckpointSink,
    CheckpointStore,
    EntryQuery,
    HistorySubjects,
    Readers,
    RetentionGateway,
    RetentionResult,
    TextStore,
)
from baton_server.journal.domain.access import Reader
from baton_server.journal.domain.entries import Entry
from baton_server.journal.domain.paths import PathKeys, path_keys
from baton_server.journal.domain.verification import (
    Checkpoint,
    CheckpointReason,
    Failure,
    VerificationResult,
    checkpoint_due,
    sink_unreadable,
    verify_chain,
)
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, NotFound
from baton_server.shared.kernel.events import ChainKind, ChainRef, DomainEvent
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, Scope
from baton_server.shared.observability.metrics import BatonMetrics

log = logging.getLogger(__name__)

SINK_LAG_ALERT = dt.timedelta(hours=2)
"""An entry that has waited longer than this for a checkpoint written to the sink makes its chain stale."""
CHECKPOINT_PAGE = 100
"""Chains per unit of the checkpoint pass: each due chain is one insert and one sink write (with its fsync)."""
RETENTION_PAGE = 50
"""Chains per unit of retention: each is a checkpoint and the removal of a prefix."""
ISSUED_AFTER = dt.timedelta(microseconds=1)
"""How much later than the latest checkpoint a checkpoint is issued when the clock reads no later (the body's
times have microseconds)."""


def require_journal_reader(principal: Principal) -> None:
    if not principal.has_scope(Scope.JOURNAL_READ):
        raise Forbidden("The journal:read scope is required.")


def _position(moment: AsOf | None) -> int | None:
    return moment.position if moment is not None else None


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


@dataclass(frozen=True, slots=True)
class ChainPass[T]:
    """One page of a pass over an organization's chains: what it did, and the cursor of the next page."""

    done: list[T]
    next_cursor: str | None


@service
class CheckpointWriter:
    """Writes checkpoints to the database and the external sink, retrying failed sink writes (C-BE-27).

    One writer per chain at a time: each checkpoint names the digest of the latest one, and verification walks them
    in ``last_seq`` then ``issued_at`` order, so two writers that read the same latest checkpoint (an export and the
    hourly job) would fork the checkpoint chain (``checkpoint_chain_broken``). A write therefore runs in a
    ``READ COMMITTED`` unit and takes the chain's checkpoint lock first (``CheckpointStore.lock_chain``); then it
    reads the head and the latest checkpoint as committed after the lock, and covers that head rather than one a
    caller read earlier, so a checkpoint never sorts before the one it follows. Its time is ``clock_timestamp()``
    after the lock (ADR 0035 decision 1), and later than the latest's, so it sorts after a checkpoint of the same
    head too.
    """

    def __init__(
        self,
        store: CheckpointStore,
        sink: CheckpointSink,
        clock: DatabaseClock,
        *,
        metrics: BatonMetrics | None = None,
        journal: Journal | None = None,
    ) -> None:
        self._store = store
        self._sink = sink
        self._clock = clock
        self._metrics = metrics
        self._journal = journal
        self.failed_writes = 0
        self._unwritten: dict[uuid.UUID, Checkpoint] = {}

    async def write(self, summary: ChainSummary, reason: CheckpointReason, org_id: uuid.UUID) -> Checkpoint:
        """A checkpoint of the chain's head as committed now (``summary`` names the chain and its kind)."""
        head = await self._store.lock_chain(org_id, summary.id)
        previous = await self._store.latest(org_id, summary.id)
        issued_at = await self._clock.decision_time()
        if previous is not None and issued_at <= previous.issued_at:  # a database clock that stepped back
            issued_at = previous.issued_at + ISSUED_AFTER
        checkpoint = Checkpoint(
            org_id=org_id,
            id=uuid7(),
            chain_id=summary.id,
            chain_kind=summary.ref.kind,
            reason=reason,
            first_seq=head.first_retained_seq,
            first_prev_hash=head.retained_prev_hash,
            last_seq=head.seq,
            last_hash=head.hash,
            issued_at=issued_at,
            prev_checkpoint=previous.digest if previous is not None else None,
        )
        await self._store.add(checkpoint)
        if self.announces(summary):
            assert self._journal is not None  # noqa: S101 - announces() says so
            written = {"checkpoint": checkpoint.id, "last_seq": checkpoint.last_seq, "reason": reason.value}
            event = DomainEvent("journal.checkpoint_written", "chain", summary.id, written)
            await self._journal.record(org_id, summary.ref, [event], Attribution.system(org_id))
        await self._push(checkpoint)
        return checkpoint

    def announces(self, summary: ChainSummary) -> bool:
        """Whether a checkpoint of the chain is journaled on it: the organization chain's own checkpoints are
        ``journal.checkpoint_written`` entries, every other chain's are rows only (contracts/events.md)."""
        return self._journal is not None and summary.ref.kind is ChainKind.ORGANIZATION

    async def _push(self, checkpoint: Checkpoint) -> None:
        try:
            reference = await self._sink.write(checkpoint)
        except OSError:
            self.failed_writes += 1
            if self._metrics is not None:
                self._metrics.checkpoint_write_failed()
            self._unwritten[checkpoint.id] = checkpoint
            log.warning("checkpoint sink write failed", extra={"checkpoint": str(checkpoint.id)})
            return
        self._unwritten.pop(checkpoint.id, None)
        await self._store.record_sink(checkpoint.org_id, checkpoint.id, reference)

    async def retry_unwritten(self, org_id: uuid.UUID | None = None) -> int:
        """Retry every checkpoint whose sink write failed (only ``org_id``'s when given: the unit has that
        organization bound); returns how many are still unwritten."""
        for checkpoint in list(self._unwritten.values()):
            if org_id is None or checkpoint.org_id == org_id:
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
        metrics: BatonMetrics | None = None,
        journal: Journal | None = None,
    ) -> None:
        self._journal = journal
        self._reader = reader
        self._texts = texts
        self._checkpoints = checkpoints
        self._sink = sink
        self._retention = retention
        self._writer = writer
        self._clock = clock
        self._subjects = subjects
        self._readers = readers
        self._metrics = metrics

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

    async def path_keys(self, org_id: uuid.UUID, project_id: uuid.UUID | None, path: str) -> PathKeys:
        """The keys a read by ``path`` (a valid wire path) matches: under the project's path case when it names one,
        both forms otherwise (journal.domain.paths)."""
        case_sensitive = None
        if project_id is not None and self._readers is not None:
            case_sensitive = await self._readers.case_sensitive(org_id, project_id)
        return path_keys(path, case_sensitive=case_sensitive)

    async def list_entries(
        self,
        principal: Principal,
        query: EntryQuery,
        page: PageRequest,
        *,
        filters: Sequence[str] = (),
        reason_header: str | None = None,
        moment: AsOf | None = None,
    ) -> Page[Entry]:
        """Newest first. ``filters`` names every filter of the request (recorded with a history read). As of
        ``moment``, the entries whose transaction committed at or below its position (ADR 0036)."""
        require_journal_reader(principal)
        await self._permit_history(principal, query, filters, reason_header)
        reader = await self.reader_of(principal)
        scoped = dataclasses.replace(
            query,
            readable_projects=None if reader.whole_organization else reader.projects,
            readable_member=None if reader.whole_organization else principal.member_id,
        )
        found = await self._reader.entries(principal.org_id, scoped, page, position=_position(moment))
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

    async def get_entry(self, principal: Principal, entry_id: uuid.UUID, moment: AsOf | None = None) -> Entry:
        """The entry the caller may see today; as of ``moment``, 404 ``did_not_exist_as_of`` when its transaction
        committed after it (an entry never changes, so the past answer is the entry)."""
        require_journal_reader(principal)
        entry = await self._reader.entry(principal.org_id, entry_id)
        reader = await self.reader_of(principal)
        if entry is None or not reader.sees_entry(project_id=entry.project_id, member_id=entry.attribution.member_id):
            raise NotFound("journal entry")
        if moment is None:
            return entry
        if await self._reader.entry(principal.org_id, entry_id, position=moment.position) is None:
            raise NotFound.did_not_exist("journal entry", moment.committed_at)
        return entry

    async def list_chains(
        self, principal: Principal, page: PageRequest, moment: AsOf | None = None
    ) -> Page[ChainSummary]:
        """In id order; as of ``moment``, the chains with an entry then, each head as it was."""
        require_journal_reader(principal)
        reader = await self.reader_of(principal)
        found = await self._reader.chains(principal.org_id, page, position=_position(moment))
        return Page([chain for chain in found.items if reader.sees_chain(chain.ref)], found.next_cursor)

    async def latest_checkpoints(
        self, org_id: uuid.UUID, chain_ids: Sequence[uuid.UUID], moment: AsOf | None = None
    ) -> dict[uuid.UUID, Checkpoint]:
        found: dict[uuid.UUID, Checkpoint] = {}
        for chain_id in chain_ids:
            latest = await self._checkpoints.latest(org_id, chain_id, position=_position(moment))
            if latest is not None:
                found[chain_id] = latest
        return found

    async def visible_chain(
        self, principal: Principal, chain_id: uuid.UUID, moment: AsOf | None = None
    ) -> ChainSummary:
        """The chain, or 404 when it is unknown or the caller may not see it; as of ``moment``, 404
        ``did_not_exist_as_of`` when it had no entry then."""
        require_journal_reader(principal)
        summary = await self._reader.chain(principal.org_id, chain_id)
        if summary is None or not (await self.reader_of(principal)).sees_chain(summary.ref):
            raise NotFound("chain")
        if moment is None:
            return summary
        then = await self._reader.chain(principal.org_id, chain_id, position=moment.position)
        if then is None:
            raise NotFound.did_not_exist("chain", moment.committed_at)
        return then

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

    async def list_checkpoints(
        self, principal: Principal, chain_id: uuid.UUID, page: PageRequest, moment: AsOf | None = None
    ) -> Page[Checkpoint]:
        """Newest first; as of ``moment``, the checkpoints issued by then over the entries the chain had then."""
        await self.visible_chain(principal, chain_id, moment)
        return await self._checkpoints.list(principal.org_id, chain_id, page, position=_position(moment))

    async def verify(
        self, principal: Principal, chain_id: uuid.UUID, *, to_seq: int | None = None
    ) -> VerificationResult:
        """In one REPEATABLE READ snapshot (the caller's unit of work), against the sink's checkpoints. The walk
        always starts at the first retained entry, whose link the retention checkpoint anchors; ``to_seq`` ends it
        early (a prefix).

        A result that does not verify is counted for the verification alert, except ``sink_unreadable``: the chain
        may be intact, and the checkpoint sink's own alert covers a sink that cannot be read."""
        summary = await self.visible_chain(principal, chain_id)
        result = await self.verify_chain(principal.org_id, chain_id, to_seq=to_seq)
        if not result.verified and result.failure is not Failure.SINK_UNREADABLE and self._metrics is not None:
            project = summary.ref.owner_id if summary.ref.kind is ChainKind.PROJECT else None
            self._metrics.verification_failed(project)
        return result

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

    async def export_checkpoint(self, principal: Principal, chain_id: uuid.UUID) -> Checkpoint:
        """An export's first unit (``READ COMMITTED``, so the checkpoint lock works): who may export the chain, then
        the export's checkpoint of the chain's head.

        A project chain goes to the project's readers, the organization's and initiatives' chains to admins and
        auditors only."""
        if not principal.has_scope(Scope.JOURNAL_EXPORT):
            raise Forbidden("The journal:export scope is required.", slug=ProblemType.INSUFFICIENT_SCOPE)
        summary = await self._reader.chain(principal.org_id, chain_id)
        reader = await self.reader_of(principal)
        if summary is None or not reader.sees_chain(summary.ref):
            raise NotFound("chain")
        if not reader.exports_chain(summary.ref):
            raise Forbidden("This chain is exported to admins and auditors only.")
        return await self._writer.write(summary, CheckpointReason.EXPORT, principal.org_id)

    async def export_lines(
        self,
        principal: Principal,
        checkpoint: Checkpoint,
        from_seq: int | None,
        to_seq: int | None,
        *,
        since: dt.datetime | None = None,
        until: dt.datetime | None = None,
    ) -> AsyncIterator[Mapping[str, Any]]:
        """An export's second unit (a ``REPEATABLE READ`` snapshot taken after the first committed, so it holds
        every entry the checkpoint covers): the NDJSON lines of contracts/events.md up to the checkpoint's head, a
        header, one line per entry, one per checkpoint in range and the export's own.

        Texts travel only with ``journal:export`` for an admin or auditor; an erased text is null (C-BE-28, ADR
        0016). ``since`` and ``until`` keep the entries recorded in ``[since, until)``."""
        summary = await self._reader.chain(principal.org_id, checkpoint.chain_id)
        if summary is None:
            raise NotFound("chain")
        reader = await self.reader_of(principal)
        first = max(from_seq or summary.head.first_retained_seq, summary.head.first_retained_seq)
        last = min(to_seq or checkpoint.last_seq, checkpoint.last_seq)
        with_texts = can_read_texts(principal) and reader.reads_texts
        return self._export_lines(
            principal.org_id, checkpoint.chain_id, first, last, with_texts, checkpoint, since, until
        )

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

    async def checkpoint_page(self, org_id: uuid.UUID, since: dt.datetime, page: PageRequest) -> ChainPass[Checkpoint]:
        """One page of the checkpoint pass: a chain that changed since ``since`` and has entries past its latest
        checkpoint gets an hourly one, and every chain 10,000 entries past it a count one."""
        written: list[Checkpoint] = []
        chains = await self._reader.chains(org_id, page)
        changed = set(await self._reader.changed_chains(org_id, since))
        for summary in chains.items:
            latest = await self._checkpoints.latest(org_id, summary.id)
            covered = latest.last_seq if latest else 0
            if latest is not None and self._writer.announces(summary):
                covered += 1  # the entry that tells of the checkpoint follows it and needs no checkpoint of its own
            reason = checkpoint_due(
                head_seq=summary.head.seq,
                last_checkpoint_seq=covered,
                changed_since_hour=summary.id in changed,
            )
            if reason is not None:
                written.append(await self._writer.write(summary, reason, org_id))
        return ChainPass(written, chains.next_cursor)

    async def sink_writable(self) -> bool:
        """Whether the checkpoint sink can take a write now (no database)."""
        return await self._sink.healthy()

    async def sink_state(self, org_id: uuid.UUID) -> SinkState:
        """The checkpoint sink for readiness and the lag alert: whether it is writable with nothing waiting on this
        replica, the chains whose oldest entry without a checkpoint in the sink is more than 2 hours old (from the
        database's record of each sink write, so no unit holds a sink read), and this replica's failed writes."""
        before = await self._clock.now() - SINK_LAG_ALERT
        stale = tuple(await self._checkpoints.stale_chains(org_id, before=before))
        healthy = await self._sink.healthy() and not self._writer.pending()
        return SinkState(healthy, stale, self._writer.failed_writes)

    async def apply_retention(self, org_id: uuid.UUID, retention_months: int) -> list[tuple[uuid.UUID, int]]:
        """Remove entries older than the retention period from the oldest end, each chain after a checkpoint, in
        one unit.

        Nothing is removed under a legal hold. A chain keeps verifying because the verifier starts at
        ``first_retained_seq`` with the retention checkpoint's ``first_prev_hash`` (AC-49).
        """
        removed: list[tuple[uuid.UUID, int]] = []
        page = PageRequest(limit=RETENTION_PAGE)
        while True:
            done = await self.retention_page(org_id, retention_months, page)
            removed.extend(done.done)
            if done.next_cursor is None:
                return removed
            page = PageRequest.of(RETENTION_PAGE, done.next_cursor)

    async def retention_page(
        self, org_id: uuid.UUID, retention_months: int, page: PageRequest
    ) -> ChainPass[tuple[uuid.UUID, int]]:
        """One page of retention; under a legal hold nothing, and no further page."""
        if await self._retention.legal_hold(org_id):
            return ChainPass([], None)
        before = _months_before(await self._clock.now(), retention_months)
        removed: list[tuple[uuid.UUID, int]] = []
        chains = await self._reader.chains(org_id, page)
        for summary in chains.items:
            checkpoint = await self._writer.write(summary, CheckpointReason.RETENTION, org_id)
            result = await self._retention.apply_retention(org_id, summary.id, before=before, checkpoint=checkpoint)
            if result.removed:
                removed.append((summary.id, result.removed))
                await self._retention_applied(org_id, summary.id, result, checkpoint)
        return ChainPass(removed, chains.next_cursor)

    async def _retention_applied(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, result: RetentionResult, checkpoint: Checkpoint
    ) -> None:
        """``journal.retention_applied`` on the organization chain, by the system: which chain lost which entries,
        after which checkpoint (contracts/events.md)."""
        if self._journal is None:
            return
        cut = {
            "chain": chain_id,
            "through_seq": result.through_seq,
            "removed": result.removed,
            "checkpoint": checkpoint.id,
        }
        event = DomainEvent("journal.retention_applied", "chain", chain_id, cut)
        await self._journal.record(org_id, ChainRef.organization(org_id), [event], Attribution.system(org_id))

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
