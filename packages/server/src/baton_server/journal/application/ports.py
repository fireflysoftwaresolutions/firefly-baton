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
    """Filters of ``listJournalEntries`` (R9.6)."""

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


@dataclass(frozen=True, slots=True)
class ChainSummary:
    id: uuid.UUID
    ref: ChainRef
    head: ChainHead
    created_at: dt.datetime


class ChainReader(Protocol):
    async def chains(self, org_id: uuid.UUID, page: PageRequest) -> Page[ChainSummary]: ...
    async def chain(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> ChainSummary | None: ...
    async def head(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> ChainHead | None: ...
    async def entry(self, org_id: uuid.UUID, entry_id: uuid.UUID) -> Entry | None: ...
    async def entries(self, org_id: uuid.UUID, query: EntryQuery, page: PageRequest) -> Page[Entry]:
        """Newest first, by ``(recorded_at, id)``."""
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
    async def list(self, org_id: uuid.UUID, chain_id: uuid.UUID, page: PageRequest) -> Page[Checkpoint]: ...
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
