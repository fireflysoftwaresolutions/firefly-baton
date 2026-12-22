"""Ports of the journal context (layout.md, "Ports per aggregate"; data-model.md, "Journal")."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Protocol

from baton_server.journal.domain.entries import ChainHead, Entry
from baton_server.journal.domain.verification import Checkpoint, StoredEntryForVerification
from baton_server.shared.kernel.events import ChainRef
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal


class JournalPort(Protocol):
    """Append inside the open unit of work; never update or delete."""

    async def chain_id(self, org_id: uuid.UUID, chain: ChainRef) -> uuid.UUID:
        """The chain's id, inserting the chain (its head is created by trigger) on first use."""
        ...

    async def lock_head(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> ChainHead:
        """``baton_journal_lock_head``: the head row ``FOR UPDATE`` (chain heads are locked in sorted id order)."""
        ...

    async def append(self, entries: Sequence[Entry]) -> None:
        """Insert sealed entries (in sequence order), their texts and paths; the chain guard moves the head."""
        ...


@dataclass(frozen=True, slots=True)
class EntryQuery:
    """Filters of ``listJournalEntries`` (R9.6).

    ``readable_projects`` limits a reader who is neither admin nor auditor: when it is not None, only entries of
    those projects, or entries attributed to ``readable_member`` (the reader's own), are answered. None reads the
    whole organization."""

    chain_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    subject_type: str | None = None
    subject_id: str | None = None
    member_id: uuid.UUID | None = None
    agent_id: uuid.UUID | None = None
    device_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    item_id: uuid.UUID | None = None
    type_prefixes: tuple[str, ...] = ()
    path_key: str | None = None
    source_id: uuid.UUID | None = None
    since: dt.datetime | None = None
    until: dt.datetime | None = None
    trust: str | None = None
    readable_projects: frozenset[uuid.UUID] | None = None
    readable_member: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class ChainSummary:
    id: uuid.UUID
    ref: ChainRef
    head: ChainHead
    created_at: dt.datetime


class ChainReader(Protocol):
    """``position``: the read as of that journal position (ADR 0036): chains that had an entry at or below it, each
    head as it was then, and only entries whose transaction's position is at or below it."""

    async def chains(
        self, org_id: uuid.UUID, page: PageRequest, *, position: int | None = None
    ) -> Page[ChainSummary]: ...
    async def chain(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, *, position: int | None = None
    ) -> ChainSummary | None: ...
    async def head(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> ChainHead | None: ...
    async def entry(self, org_id: uuid.UUID, entry_id: uuid.UUID) -> Entry | None: ...
    async def entries(
        self, org_id: uuid.UUID, query: EntryQuery, page: PageRequest, *, position: int | None = None
    ) -> Page[Entry]:
        """In commit-position order, newest first, then chain, then sequence newest first (``x-baton-sort``)."""
        ...

    def walk(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, from_seq: int, to_seq: int
    ) -> AsyncIterator[StoredEntryForVerification]:
        """Entries in sequence order inside one REPEATABLE READ snapshot, read in pages."""
        ...

    def export(self, org_id: uuid.UUID, chain_id: uuid.UUID, from_seq: int, to_seq: int) -> AsyncIterator[Entry]: ...
    async def changed_chains(self, org_id: uuid.UUID, since: dt.datetime) -> Sequence[uuid.UUID]: ...


@dataclass(frozen=True, slots=True)
class TextView:
    id: uuid.UUID
    field: str
    body: str | None
    author_member_id: uuid.UUID | None
    erased: bool


class TextStore(Protocol):
    async def bodies(self, org_id: uuid.UUID, text_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, TextView]: ...


class CheckpointStore(Protocol):
    async def add(self, checkpoint: Checkpoint) -> None: ...
    async def latest(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> Checkpoint | None: ...
    async def list(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, page: PageRequest, *, position: int | None = None
    ) -> Page[Checkpoint]:
        """Newest first by ``last_seq``; with ``position``, the checkpoints issued by its commit time that cover no
        entry past the chain's head at it."""
        ...

    async def record_sink(self, org_id: uuid.UUID, checkpoint_id: uuid.UUID, sink_ref: str) -> None:
        """``baton_journal_record_sink``: where the external copy was written (set once)."""
        ...


class CheckpointSink(Protocol):
    """Storage outside the database operator's reach: a directory on another volume or an object-locked bucket."""

    async def write(self, checkpoint: Checkpoint) -> str:
        """Write ``<chain>/<last_seq>-<digest>.json`` once; return the reference written. Never overwrite."""
        ...

    async def read_all(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> Sequence[Checkpoint]:
        """Every checkpoint of a chain in the sink, oldest first; bodies whose digest does not match are skipped."""
        ...

    async def healthy(self) -> bool: ...


@dataclass(frozen=True, slots=True)
class RetentionResult:
    removed: int
    through_seq: int


class RetentionGateway(Protocol):
    """The security-definer functions owned by the migrator role (ADR 0004, ADR 0016)."""

    async def apply_retention(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, *, before: dt.datetime, checkpoint: Checkpoint
    ) -> RetentionResult:
        """Remove entries older than ``before`` from the oldest end, after ``checkpoint`` was written; refuses
        under a legal hold."""
        ...

    async def erase_texts(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """Delete ``body`` and ``salt`` of every text the member wrote; commitments stay (AC-45)."""
        ...

    async def legal_hold(self, org_id: uuid.UUID) -> bool: ...


@dataclass(frozen=True, slots=True)
class SessionSubject:
    """Whose history a session is, and whether the reader may list it without a reason (live, or ended within the
    last 24 hours, in a project the reader may see: D51)."""

    member_id: uuid.UUID | None
    listable: bool


class HistorySubjects(Protocol):
    """Who a history filter names, and the D51 gate that records a permitted read (identity and execution)."""

    async def agent_member(self, org_id: uuid.UUID, agent_id: uuid.UUID) -> uuid.UUID | None:
        """The member an agent acts for; None for a service account's agent or an unknown agent."""
        ...

    async def device_member(self, org_id: uuid.UUID, device_id: uuid.UUID) -> uuid.UUID | None:
        """The member a device belongs to; None for a service account's device or an unknown device."""
        ...

    async def session_subject(self, principal: Principal, session_id: uuid.UUID) -> SessionSubject | None:
        """The session's member and whether the caller may list it anyway; None for an unknown session."""
        ...

    async def permit_history_read(
        self, principal: Principal, *, subject_member_id: uuid.UUID, filters: Sequence[str], reason_header: str | None
    ) -> None:
        """Refuse (403 ``forbidden``, 422 ``reason-required``) or record ``access.member_history_read`` in a unit of
        its own, committed before the read answers."""
        ...


class Readers(Protocol):
    """What the journal's readers may see beyond their own entries (portfolio and work)."""

    async def visible_projects(self, principal: Principal) -> frozenset[uuid.UUID]: ...

    async def item_id(self, org_id: uuid.UUID, human_id: str) -> uuid.UUID | None:
        """The work item a human id (``T-…``) names, or None."""
        ...


@dataclass(frozen=True, slots=True)
class AsOf:
    """A past moment resolved to a journal position (ADR 0036): reads answer ``position`` (with
    ``Baton-As-Of: committed_at``), and ``head`` is the organization's head position the read saw
    (``Baton-Journal-Position``)."""

    position: int
    committed_at: dt.datetime
    head: int


class PositionPort(Protocol):
    """The journal's positions (data-model.md, "Journal positions and history tables")."""

    async def commit_position(self) -> int:
        """``baton_commit_position()``: the open writing unit's position, allocated under the live lock as its last
        statement; a repeat answers the same position. Refused (BT003) when the unit appended no journal entry."""
        ...

    async def resolve(self, org_id: uuid.UUID, as_of: int | dt.datetime) -> AsOf:
        """In the open ``REPEATABLE READ READ ONLY`` unit: a position or a time resolved to the position the read is
        answered at; past the head ``as-of-in-future``, before the oldest kept position ``as-of-before-retention``."""
        ...

    async def head(self, org_id: uuid.UUID) -> int:
        """The organization's head position: what a current read answers as its journal position."""
        ...

    async def extent(self, org_id: uuid.UUID) -> JournalExtent:
        """The organization's head and oldest kept positions, for ``getMeta``'s journal block (R51.5)."""
        ...


@dataclass(frozen=True, slots=True)
class JournalExtent:
    """What ``as_of`` can read: the head position, the oldest kept one and its commit time (None before the first
    position)."""

    head: int
    oldest: int
    oldest_committed_at: dt.datetime | None
