"""The journal's published interface: every context records its facts here, in its own transaction (R9.1).

``Journal.record`` appends one entry per domain event to a chain whose head it locks; a command that touches two
chains passes them together to ``record_many``, which locks the heads in sorted chain id order (ADR 0004).
Observers (the live stream) see each batch of sealed entries inside the same transaction.

``Journal`` is a pyfly ``@service``: the container injects the port beans and every ``EntryObserver`` bean (a bean
that subclasses ``EntryObserver``), in ``@order``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Protocol

from pyfly.container import service

from baton_server.journal.application.ports import (
    AsOf,
    ChainReader,
    EntryQuery,
    JournalExtent,
    JournalPort,
    PositionPort,
    RetentionGateway,
    TextStore,
    TextView,
)
from baton_server.journal.domain.entries import ClientInfo, Entry, JournalPath, StoredText, seal
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.events import ChainRef, DomainEvent, TextField
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest

__all__ = [
    "AsOf",
    "ChainBatch",
    "ClientInfo",
    "Entry",
    "EntryObserver",
    "EntryQuery",
    "Journal",
    "JournalExtent",
    "TextView",
]


class EntryObserver(Protocol):
    async def observe(self, entries: Sequence[Entry]) -> None:
        """Called with each batch of sealed entries, inside the appending transaction."""
        ...


@dataclass(frozen=True, slots=True)
class ChainBatch:
    chain: ChainRef
    events: Sequence[DomainEvent]
    attribution: Attribution
    project_id: uuid.UUID | None = None
    client: ClientInfo | None = None


class TextWriter(Protocol):
    async def add(self, org_id: uuid.UUID, text: StoredText) -> None:
        """Insert one ``texts`` row (body, salt, commitment, author) in the open unit of work."""
        ...


@service
class Journal:
    def __init__(
        self,
        port: JournalPort,
        clock: DatabaseClock,
        *,
        reader: ChainReader | None = None,
        texts: TextStore | None = None,
        text_writer: TextWriter | None = None,
        observers: list[EntryObserver] | None = None,
        positions: PositionPort | None = None,
        retention: RetentionGateway | None = None,
    ) -> None:
        self._port = port
        self._clock = clock
        self._reader = reader
        self._texts = texts
        self._text_writer = text_writer
        self._observers = list(observers or ())
        self._positions = positions
        self._retention = retention

    async def store_text(
        self, org_id: uuid.UUID, field: str, text: str, *, author_member_id: uuid.UUID | None, limit: int
    ) -> TextField:
        """Store a free text for a record now; events that carry the returned field reference the same row."""
        if self._text_writer is None:
            raise RuntimeError("the journal was built without a text writer")
        if len(text) > limit:
            from baton_server.shared.kernel.errors import ValidationFailed

            raise ValidationFailed(f"{field} is at most {limit} characters.", errors=[(f"/{field}", "length")])
        stored = StoredText.commit(uuid7(), TextField(field, text, author_member_id))
        await self._text_writer.add(org_id, stored)
        return TextField(field, text, author_member_id, text_id=stored.id, commitment=stored.commitment)

    async def entries(
        self, org_id: uuid.UUID, query: EntryQuery, page: PageRequest, *, position: int | None = None
    ) -> Page[Entry]:
        """The entries ``query`` names, newest first; as of ``position``, those committed at or below it."""
        if self._reader is None:
            raise RuntimeError("the journal was built without a reader")
        return await self._reader.entries(org_id, query, page, position=position)

    async def sessions_that_wrote(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], since: dt.datetime, *, position: int | None = None
    ) -> frozenset[uuid.UUID]:
        """Of ``session_ids``, those a journal entry recorded at or after ``since`` names, whose subject is not a
        session, in one read; as of ``position``, of the entries committed by then."""
        if self._reader is None:
            raise RuntimeError("the journal was built without a reader")
        return await self._reader.sessions_that_wrote(org_id, session_ids, since, position=position)

    async def texts(self, org_id: uuid.UUID, text_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, TextView]:
        if self._texts is None:
            raise RuntimeError("the journal was built without a text store")
        return await self._texts.bodies(org_id, text_ids)

    async def extent(self, org_id: uuid.UUID) -> JournalExtent:
        """The head and oldest kept positions of the organization, in the caller's unit (``getMeta``'s journal
        block, with identity's retention and legal hold)."""
        if self._positions is None:
            raise RuntimeError("the journal was built without its positions")
        return await self._positions.extent(org_id)

    async def head(self, org_id: uuid.UUID) -> int:
        """The organization's head position in the caller's unit: what a current read answers as its position."""
        if self._positions is None:
            raise RuntimeError("the journal was built without its positions")
        return await self._positions.head(org_id)

    async def resolve_as_of(self, org_id: uuid.UUID, as_of: int | dt.datetime) -> AsOf:
        """In the open ``REPEATABLE READ READ ONLY`` unit: the position a past moment reads at (ADR 0036); past the
        head ``as-of-in-future``, before the oldest kept position ``as-of-before-retention``."""
        if self._positions is None:
            raise RuntimeError("the journal was built without its positions")
        return await self._positions.resolve(org_id, as_of)

    async def erase_member_texts(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """Erasure of a member (ADR 0016), in the caller's unit: the bodies and salts of every text they wrote go,
        every commitment (and so every hash) stays; answers how many texts were erased."""
        if self._retention is None:
            raise RuntimeError("the journal was built without its retention gateway")
        return await self._retention.erase_texts(org_id, member_id)

    def add_observer(self, observer: EntryObserver) -> None:
        self._observers.append(observer)

    async def record(
        self,
        org_id: uuid.UUID,
        chain: ChainRef,
        events: Sequence[DomainEvent],
        attribution: Attribution,
        *,
        project_id: uuid.UUID | None = None,
        client: ClientInfo | None = None,
    ) -> list[Entry]:
        return await self.record_many(org_id, [ChainBatch(chain, events, attribution, project_id, client)])

    async def record_many(self, org_id: uuid.UUID, batches: Sequence[ChainBatch]) -> list[Entry]:
        pending = [batch for batch in batches if batch.events]
        if not pending:
            return []
        if any(batch.attribution.org_id != org_id for batch in pending):
            raise ValueError("an entry is attributed within its own organization")
        resolved = [(await self._port.chain_id(org_id, batch.chain), batch) for batch in pending]
        resolved.sort(key=lambda pair: pair[0])
        recorded_at = await self._clock.now()
        sealed: list[Entry] = []
        for chain_id, batch in resolved:
            head = await self._port.lock_head(org_id, chain_id)
            batch_entries: list[Entry] = []
            for event in batch.events:
                entry = seal(
                    head=head,
                    org_id=org_id,
                    entry_id=uuid7(),
                    event=event,
                    recorded_at=recorded_at,
                    project_id=batch.project_id,
                    attribution=batch.attribution,
                    text_ids=[uuid7() for _ in event.texts],
                    client=batch.client,
                    paths=[JournalPath(p.source_id, p.path, p.path_key, p.role) for p in event.paths],
                )
                batch_entries.append(entry)
                head = head.__class__(
                    chain_id=head.chain_id,
                    seq=entry.seq,
                    hash=entry.hash,
                    first_retained_seq=head.first_retained_seq,
                    retained_prev_hash=head.retained_prev_hash,
                )
            await self._port.append(batch_entries)
            sealed.extend(batch_entries)
        for observer in self._observers:
            await observer.observe(sealed)
        return sealed
