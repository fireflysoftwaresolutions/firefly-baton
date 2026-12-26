"""The journal's chains, entries, texts, checkpoints and retention on PostgreSQL, as pyfly ``@repository`` classes.

Each repository implements one port of journal.application (``TextWriter`` and ``TextStore`` share the texts).
Rows map to the domain with pyfly's ``Mapper``; lists page by keyset (``Repository.scroll``) behind the contract's
cursors. Raw SQL is left only where pyfly has no API: the head lock and the record of a sink, which are definer
functions (``baton_journal_lock_head``, ``baton_journal_record_sink``), and retention's definer call.

One write path per table: entries, their texts and paths are inserted by :meth:`JournalRepository.append` only, in
sequence order, so the chain guard (a trigger) moves each head; texts written on their own go through
:meth:`TextRepository.add`. An append also makes ``baton_commit_position()`` the unit's last statement but its live
events (shared.persistence.positions.journaled), so every unit that journals gets its journal position (ADR 0036).

**Entries in commit-position order.** ``listJournalEntries`` sorts by position (newest first), then chain, then
sequence newest first: the one total order of the journal, the one ``as_of`` and replay use. No index orders entries
by position (the position is the transaction's, in ``journal_transactions``), but an entry is recorded when its
transaction starts and its transaction commits at most 30 seconds later (BT002), and positions follow commit times.
So the read takes two steps. The first reads the page's keys in two statements: the newest ``limit + 1`` matching
entries by recording time, on the index of the filter, give the earliest recording time the page can reach; every
entry of the page was recorded at most 30 seconds before it, so the keys of the matching entries recorded since then
are sorted by position and the first ``limit + 1`` kept (the bound passed as a value, so the planner sees the range).
It looks back an hour first, then a day, a month and then without bound, so a busy filter reads a short range. The
second reads the entries of those keys by primary key. Entries without a kept position (recorded before positions
existed, or whose transaction retention removed) come after every positioned one, by chain and sequence newest
first, as position 0.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator, Collection, Sequence
from typing import Any

from pyfly.container import repository
from pyfly.data import Mapper
from pyfly.data.relational.sqlalchemy import Repository, Specification
from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    exists,
    false,
    func,
    insert,
    literal,
    not_,
    or_,
    select,
    text,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert

from baton_server.journal.adapters.persistence.models import (
    JournalChainModel,
    JournalCheckpointModel,
    JournalEntryModel,
    JournalHeadModel,
    JournalPathModel,
    JournalTransactionModel,
    TextModel,
)
from baton_server.journal.application.api import TextWriter
from baton_server.journal.application.ports import (
    ChainReader,
    ChainSummary,
    CheckpointStore,
    EntryQuery,
    JournalPort,
    RetentionGateway,
    RetentionResult,
    TextStore,
    TextView,
)
from baton_server.journal.domain.entries import ChainHead, ClientInfo, Entry, StoredText
from baton_server.journal.domain.verification import Checkpoint, StoredEntryForVerification, checkpoint_from_body
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.events import ChainKind, ChainRef
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest
from baton_server.shared.persistence.pages import bound, page_of, sort
from baton_server.shared.persistence.pages import position as keyset_after
from baton_server.shared.persistence.positions import WINDOW as COMMIT_WINDOW
from baton_server.shared.persistence.positions import journaled

WALK_PAGE = 1000
"""Entries read per round trip when a verification or an export walks a chain."""

_STALE_CHAINS = text(
    """
    SELECT h.chain_id
      FROM baton.journal_heads h
      LEFT JOIN LATERAL (
            SELECT c.last_seq FROM baton.journal_checkpoints c
             WHERE c.org_id = h.org_id AND c.chain_id = h.chain_id AND c.sink_ref IS NOT NULL
             ORDER BY c.last_seq DESC
             LIMIT 1) covered ON true
      JOIN LATERAL (
            SELECT e.recorded_at FROM baton.journal_entries e
             WHERE e.org_id = h.org_id AND e.chain_id = h.chain_id
               AND e.seq = greatest(coalesce(covered.last_seq, 0) + 1, h.first_retained_seq)) waiting ON true
     WHERE h.org_id = :org_id AND h.seq > coalesce(covered.last_seq, 0) AND waiting.recorded_at < :before
     ORDER BY h.chain_id
    """
)
"""The chains whose first entry past their newest checkpoint written to the sink was recorded before ``:before``:
one row per head, the newest written checkpoint through the chain index (newest first), the waiting entry by its key."""

LOOK_BACK: tuple[dt.timedelta | None, ...] = (
    dt.timedelta(hours=1),
    dt.timedelta(days=1),
    dt.timedelta(days=31),
    None,
)
"""How far back, in turn, the first step of a position-ordered read looks for a page's worth of entries (None: no
bound)."""

type EntryKey = tuple[int, uuid.UUID, int, dt.datetime]
"""An entry's place in the list (position, chain, sequence) and its recording time, which with the chain and the
sequence is its primary key."""

RETENTION_STATEMENT_TIMEOUT = "120s"

_OWNER_COLUMN = {ChainKind.ORGANIZATION: None, ChainKind.PROJECT: "project_id", ChainKind.INITIATIVE: "initiative_id"}


def _hex(value: bytes | memoryview) -> str:
    return bytes(value).hex()


def _attribution(row: JournalEntryModel) -> Attribution:
    return Attribution(
        org_id=row.org_id,
        trust=TrustLevel(row.trust),
        member_id=row.member_id,
        agent_id=row.agent_id,
        device_id=row.device_id,
        device_label=DeviceLabel(row.device_label) if row.device_label is not None else None,
        session_id=row.session_id,
        lane_id=row.lane_id,
        service_account_id=row.service_account_id,
        on_behalf_of=row.on_behalf_member_id,
        activity_id=row.activity_id,
        item_id=row.item_id,
    )


_mapper = Mapper()
_mapper.register_projection(
    JournalEntryModel,
    Entry,
    transforms={
        "seq": lambda row: int(row.seq),
        "type_version": lambda row: int(row.type_version),
        "attribution": _attribution,
        "payload": lambda row: row.payload,
        "text_refs": lambda row: tuple(
            (ref["field"], uuid.UUID(ref["text_id"]), ref["commitment"]) for ref in row.text_refs
        ),
        "client": lambda row: ClientInfo(seq=row.client_seq, time=row.client_time, outage=bool(row.outage)),
        "prev_hash": lambda row: _hex(row.prev_hash),
        "hash": lambda row: _hex(row.hash),
        "texts": lambda row: (),
        "paths": lambda row: (),
    },
)
_mapper.register_projection(
    JournalHeadModel,
    ChainHead,
    transforms={
        "seq": lambda row: int(row.seq),
        "hash": lambda row: _hex(row.hash),
        "first_retained_seq": lambda row: int(row.first_retained_seq),
        "retained_prev_hash": lambda row: _hex(row.retained_prev_hash),
    },
)
_mapper.register_projection(TextModel, TextView, transforms={"erased": lambda row: row.erased_at is not None})


def _entry(row: JournalEntryModel) -> Entry:
    return _mapper.project(row, Entry)


def _head(row: JournalHeadModel) -> ChainHead:
    return _mapper.project(row, ChainHead)


def _chain_ref(chain: JournalChainModel) -> ChainRef:
    kind = ChainKind(chain.kind)
    owner = {ChainKind.PROJECT: chain.project_id, ChainKind.INITIATIVE: chain.initiative_id}.get(kind, chain.org_id)
    if owner is None:  # journal_chains' checks give every project and initiative chain its owner
        raise ValueError(f"journal chain {chain.id} of kind {kind.value} has no owner")
    return ChainRef(kind, owner)


def _summary(chain: JournalChainModel, head: JournalHeadModel) -> ChainSummary:
    return ChainSummary(id=chain.id, ref=_chain_ref(chain), head=_head(head), created_at=chain.created_at)


def _summary_at(chain: JournalChainModel, head: ChainHead) -> ChainSummary:
    return ChainSummary(id=chain.id, ref=_chain_ref(chain), head=head, created_at=chain.created_at)


def _text_row(org_id: uuid.UUID, stored: StoredText) -> dict[str, Any]:
    return {
        "org_id": org_id,
        "id": stored.id,
        "field": stored.field,
        "author_member_id": stored.author_member_id,
        "body": stored.body,
        "salt": stored.salt,
        "commitment": stored.commitment,
    }


def _entry_row(entry: Entry) -> dict[str, Any]:
    attribution = entry.attribution
    return {
        "org_id": entry.org_id,
        "chain_id": entry.chain_id,
        "seq": entry.seq,
        "recorded_at": entry.recorded_at,
        "id": entry.id,
        "type": entry.type,
        "type_version": entry.type_version,
        "subject_type": entry.subject_type,
        "subject_id": entry.subject_id,
        "project_id": entry.project_id,
        "trust": attribution.trust.value,
        "member_id": attribution.member_id,
        "agent_id": attribution.agent_id,
        "device_id": attribution.device_id,
        "device_label": attribution.device_label.value if attribution.device_label is not None else None,
        "session_id": attribution.session_id,
        "lane_id": attribution.lane_id,
        "service_account_id": attribution.service_account_id,
        "on_behalf_member_id": attribution.on_behalf_of,
        "activity_id": attribution.activity_id,
        "item_id": attribution.item_id,
        "payload": dict(entry.payload),
        "text_refs": [
            {"field": name, "text_id": str(text_id), "commitment": digest} for name, text_id, digest in entry.text_refs
        ],
        "client_seq": entry.client.seq,
        "client_time": entry.client.time,
        "outage": entry.client.outage,
        "prev_hash": bytes.fromhex(entry.prev_hash),
        "hash": bytes.fromhex(entry.hash),
    }


@repository
class TextRepository(Repository[TextModel, tuple[uuid.UUID, uuid.UUID]], TextWriter, TextStore):
    """``TextWriter`` and ``TextStore``: one ``texts`` row in the open unit; bodies by id, none once erased."""

    async def add(self, org_id: uuid.UUID, text: StoredText) -> None:
        await self._require_session().execute(insert(TextModel).values(_text_row(org_id, text)))

    async def bodies(self, org_id: uuid.UUID, text_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, TextView]:
        if not text_ids:
            return {}
        rows = await self._require_session().scalars(
            select(TextModel).where(TextModel.org_id == org_id, TextModel.id.in_(list(dict.fromkeys(text_ids))))
        )
        return {row.id: _mapper.project(row, TextView) for row in rows}


@repository
class JournalRepository(Repository[JournalChainModel, tuple[uuid.UUID, uuid.UUID]], JournalPort):
    """``JournalPort``: chains on first use, the head lock, and appends the chain guard checks."""

    async def chain_id(self, org_id: uuid.UUID, chain: ChainRef) -> uuid.UUID:
        session = self._require_session()
        column = _OWNER_COLUMN[chain.kind]
        criteria = [JournalChainModel.org_id == org_id, JournalChainModel.kind == chain.kind.value]
        if column is not None:
            criteria.append(getattr(JournalChainModel, column) == chain.owner_id)
        find = select(JournalChainModel.id).where(*criteria)
        found = await session.scalar(find)
        if found is not None:
            return found
        # The conflict target names a partial unique index: its predicate is written into the statement, never bound,
        # since a generic plan (after five runs of one prepared statement on a connection) cannot match a predicate
        # whose value is a parameter, and the insert would then fail with "no unique or exclusion constraint".
        partial = {
            ChainKind.ORGANIZATION: ([JournalChainModel.org_id], _kind_is("organization")),
            ChainKind.PROJECT: ([JournalChainModel.org_id, JournalChainModel.project_id], _kind_is("project")),
            ChainKind.INITIATIVE: ([JournalChainModel.org_id, JournalChainModel.initiative_id], _kind_is("initiative")),
        }[chain.kind]
        await session.execute(
            pg_insert(JournalChainModel)
            .values(
                org_id=org_id,
                id=uuid7(),
                kind=chain.kind.value,
                project_id=chain.owner_id if chain.kind is ChainKind.PROJECT else None,
                initiative_id=chain.owner_id if chain.kind is ChainKind.INITIATIVE else None,
            )
            .on_conflict_do_nothing(index_elements=partial[0], index_where=partial[1])
        )
        return (await session.scalars(find)).one()

    async def lock_head(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> ChainHead:
        """``baton_journal_lock_head`` (a definer function: ``FOR UPDATE`` needs a privilege the role lacks)."""
        session = self._require_session()
        locked = (
            await session.execute(
                text("SELECT seq, hash FROM baton.baton_journal_lock_head(:chain_id)"), {"chain_id": chain_id}
            )
        ).first()
        if locked is None:
            raise LookupError(f"journal chain {chain_id} has no head in this organization")
        retained = (
            await session.execute(
                select(JournalHeadModel.first_retained_seq, JournalHeadModel.retained_prev_hash).where(
                    JournalHeadModel.org_id == org_id, JournalHeadModel.chain_id == chain_id
                )
            )
        ).one()
        return ChainHead(
            chain_id=chain_id,
            seq=int(locked.seq),
            hash=_hex(locked.hash),
            first_retained_seq=int(retained.first_retained_seq),
            retained_prev_hash=_hex(retained.retained_prev_hash),
        )

    async def append(self, entries: Sequence[Entry]) -> None:
        session = self._require_session()
        if entries:
            journaled(session)
        for entry in sorted(entries, key=lambda item: (str(item.chain_id), item.seq)):
            for stored in entry.texts:
                await session.execute(insert(TextModel).values(_text_row(entry.org_id, stored)))
            await session.execute(insert(JournalEntryModel).values(_entry_row(entry)))
            if entry.paths:
                await session.execute(
                    insert(JournalPathModel),
                    [
                        {
                            "org_id": entry.org_id,
                            "recorded_at": entry.recorded_at,
                            "chain_id": entry.chain_id,
                            "seq": entry.seq,
                            "source_id": path.source_id,
                            "path": path.path,
                            "path_key": path.path_key,
                            "role": path.role,
                        }
                        for path in entry.paths
                    ],
                )


def _kind_is(kind: str) -> ColumnElement[bool]:
    """``kind = '<kind>'`` with the value in the SQL: a partial index's predicate (``JournalRepository.chain_id``)."""
    return JournalChainModel.kind == literal(kind, literal_execute=True)


def _with_head(statement: Select[*tuple[Any, ...]]) -> Select[*tuple[Any, ...]]:
    return statement.join(
        JournalHeadModel,
        (JournalHeadModel.org_id == JournalChainModel.org_id) & (JournalHeadModel.chain_id == JournalChainModel.id),
    )


@repository
class ChainRepository(Repository[JournalChainModel, tuple[uuid.UUID, uuid.UUID]], ChainReader):
    """``ChainReader``: chains, heads and entries of the caller's organization."""

    async def chains(self, org_id: uuid.UUID, page: PageRequest, *, position: int | None = None) -> Page[ChainSummary]:
        """In id order. As of ``position``: the chains with an entry at or below it, each head as it was then (a page
        may then hold fewer chains than its limit, with a cursor to the next one)."""
        order = sort(None, descending=False)
        after = keyset_after(page, JournalChainModel, org_id=org_id, sort_property=None)
        window = await self.scroll(
            order,
            after,
            size=page.limit,
            spec=Specification(lambda root, q: q.where(root.org_id == org_id)),
        )
        if position is not None:
            past = await self._heads_as_of(org_id, [chain.id for chain in window.items], position)
            found = page_of(window, lambda chain: (chain, past.get(chain.id)), sort_property=None)
            return Page(
                [_summary_at(chain, head) for chain, head in found.items if head is not None], found.next_cursor
            )
        heads = await self._heads(org_id, [chain.id for chain in window.items])
        return page_of(window, lambda chain: _summary(chain, heads[chain.id]), sort_property=None)

    async def _heads_as_of(
        self, org_id: uuid.UUID, chain_ids: Sequence[uuid.UUID], position: int
    ) -> dict[uuid.UUID, ChainHead]:
        """Each chain's head as of ``position``: its greatest entry whose transaction's position is at or below it
        (one backward scan of the chain's key per chain); the retained prefix is the chain's today."""
        if not chain_ids:
            return {}
        rows = await self._require_session().execute(
            text(
                "SELECT h.chain_id, last.seq, last.hash, h.first_retained_seq, h.retained_prev_hash "
                "FROM baton.journal_heads h CROSS JOIN LATERAL ("
                "  SELECT e.seq, e.hash FROM baton.journal_entries e"
                "    JOIN baton.journal_transactions t ON t.org_id = e.org_id AND t.txn_id = e.txn_id"
                "   WHERE e.org_id = h.org_id AND e.chain_id = h.chain_id AND t.position <= :position"
                "     AND e.recorded_at <= (SELECT c.committed_at FROM baton.journal_transactions c"
                "                            WHERE c.org_id = :org_id AND c.position <= :position"
                "                            ORDER BY c.position DESC LIMIT 1)"
                "   ORDER BY e.seq DESC LIMIT 1) last "
                "WHERE h.org_id = :org_id AND h.chain_id = ANY(:chain_ids)"
            ),
            {"org_id": org_id, "chain_ids": list(chain_ids), "position": position},
        )
        return {
            row.chain_id: ChainHead(
                chain_id=row.chain_id,
                seq=int(row.seq),
                hash=bytes(row.hash).hex(),
                first_retained_seq=int(row.first_retained_seq),
                retained_prev_hash=bytes(row.retained_prev_hash).hex(),
            )
            for row in rows
        }

    async def _heads(self, org_id: uuid.UUID, chain_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, JournalHeadModel]:
        if not chain_ids:
            return {}
        rows = await self._require_session().scalars(
            select(JournalHeadModel).where(JournalHeadModel.org_id == org_id, JournalHeadModel.chain_id.in_(chain_ids))
        )
        return {row.chain_id: row for row in rows}

    async def chain(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, *, position: int | None = None
    ) -> ChainSummary | None:
        if position is not None:
            found = await self._require_session().scalar(
                select(JournalChainModel).where(JournalChainModel.org_id == org_id, JournalChainModel.id == chain_id)
            )
            if found is None:
                return None
            head = (await self._heads_as_of(org_id, [chain_id], position)).get(chain_id)
            return _summary_at(found, head) if head is not None else None
        row = (
            await self._require_session().execute(
                _with_head(select(JournalChainModel, JournalHeadModel)).where(
                    JournalChainModel.org_id == org_id, JournalChainModel.id == chain_id
                )
            )
        ).first()
        return _summary(row[0], row[1]) if row is not None else None

    async def head(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> ChainHead | None:
        row = await self._require_session().scalar(
            select(JournalHeadModel).where(JournalHeadModel.org_id == org_id, JournalHeadModel.chain_id == chain_id)
        )
        return _head(row) if row is not None else None

    async def entry(self, org_id: uuid.UUID, entry_id: uuid.UUID, *, position: int | None = None) -> Entry | None:
        """The entry; as of ``position``, only once its transaction committed at or below it (an entry whose
        position history retention removed was recorded before the oldest kept one, so it existed then)."""
        statement = select(JournalEntryModel).where(
            JournalEntryModel.org_id == org_id, JournalEntryModel.id == entry_id
        )
        if position is not None:
            committed = select(JournalTransactionModel.position).where(
                JournalTransactionModel.org_id == JournalEntryModel.org_id,
                JournalTransactionModel.txn_id == JournalEntryModel.txn_id,
            )
            statement = statement.where(
                or_(
                    committed.where(JournalTransactionModel.position <= position).exists(),
                    and_(~committed.exists(), JournalEntryModel.recorded_at <= _committed_by(org_id, position)),
                )
            )
        row = await self._require_session().scalar(statement)
        return _entry(row) if row is not None else None

    async def entries(
        self, org_id: uuid.UUID, query: EntryQuery, page: PageRequest, *, position: int | None = None
    ) -> Page[Entry]:
        """In commit-position order, newest first, then chain, then sequence newest first (``x-baton-sort``; the
        module documentation has the two steps). Each filter is an equality on an indexed column, so the partition
        indexes of that dimension serve the first step. A reader limited to ``readable_projects`` reads those
        projects' entries and their own (``readable_member``); as of ``position``, only entries whose transaction's
        position is at or below it. The cursor carries the last entry's position, chain and sequence."""
        after = _entry_cursor(page)
        session = self._require_session()
        keys: list[EntryKey] = []
        if after is None or after[0] > 0:
            keys = await self._positioned_keys(org_id, query, page.limit + 1, after, position)
        if len(keys) <= page.limit:  # recorded before the oldest kept position: they existed at every moment kept
            keys.extend(await self._unpositioned_keys(org_id, query, page.limit + 1 - len(keys), after))
        kept = keys[: page.limit]
        rows: dict[tuple[uuid.UUID, int], JournalEntryModel] = {}
        if kept:
            found = await session.scalars(
                select(JournalEntryModel).where(
                    JournalEntryModel.org_id == org_id,
                    JournalEntryModel.recorded_at.in_(sorted({key[3] for key in kept})),
                    tuple_(JournalEntryModel.chain_id, JournalEntryModel.seq, JournalEntryModel.recorded_at).in_(
                        [(key[1], key[2], key[3]) for key in kept]
                    ),
                )
            )
            rows = {(row.chain_id, int(row.seq)): row for row in found}
        items = [_entry(rows[(key[1], key[2])]) for key in kept]
        if len(keys) <= page.limit:
            return Page(items, None)
        last = kept[-1]
        return Page(items, Cursor((last[0], str(last[1]), last[2]), None).encode())

    async def sessions_that_wrote(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], since: dt.datetime, *, position: int | None = None
    ) -> frozenset[uuid.UUID]:
        """One read on ``journal_entries_session_ix`` (:func:`sessions_that_wrote_statement`)."""
        if not session_ids:
            return frozenset()
        statement = sessions_that_wrote_statement(org_id, session_ids, since, as_of=position)
        found = (await self._require_session().scalars(statement)).all()
        return frozenset(session_id for session_id in found if session_id is not None)

    async def _positioned_keys(
        self,
        org_id: uuid.UUID,
        query: EntryQuery,
        wanted: int,
        after: tuple[int, uuid.UUID, int] | None,
        as_of: int | None,
    ) -> list[EntryKey]:
        """The first step for entries with a position: at most ``wanted`` keys after ``after``, in list order."""
        session = self._require_session()
        upper = await self._latest_time(org_id, after[0] if after is not None else None, as_of)
        if upper is None:
            return []
        for look_back in LOOK_BACK:
            since = upper - look_back if look_back is not None else None
            found = (
                await session.execute(
                    earliest_statement(org_id, query, wanted, after=after, as_of=as_of, upper=upper, since=since)
                )
            ).one()
            earliest, counted = found[0], int(found[1])
            if counted < wanted and since is not None:
                continue  # the range holds fewer than a page: look further back
            if earliest is None:
                return []
            statement = positioned_keys_statement(
                org_id, query, wanted, after=after, as_of=as_of, upper=upper, floor=earliest - COMMIT_WINDOW
            )
            return [(int(row[0]), row[1], int(row[2]), row[3]) for row in await session.execute(statement)]
        return []  # LOOK_BACK ends without a bound, so the loop returns

    async def _latest_time(self, org_id: uuid.UUID, before: int | None, as_of: int | None) -> dt.datetime | None:
        """The latest recording time an entry at or below the bounding position can have: that position's commit
        time (an entry is recorded before its transaction commits); None when the organization has no position
        there."""
        bounds = [value for value in (before, as_of) if value is not None]
        criteria: list[Any] = [JournalTransactionModel.org_id == org_id]
        if bounds:
            criteria.append(JournalTransactionModel.position <= min(bounds))
        return await self._require_session().scalar(
            select(JournalTransactionModel.committed_at)
            .where(*criteria)
            .order_by(JournalTransactionModel.position.desc())
            .limit(1)
        )

    async def _unpositioned_keys(
        self, org_id: uuid.UUID, query: EntryQuery, wanted: int, after: tuple[int, uuid.UUID, int] | None
    ) -> list[EntryKey]:
        """The entries without a kept position, after every positioned one: recorded before the oldest kept
        position committed, by chain then sequence newest first."""
        if wanted < 1:
            return []
        session = self._require_session()
        oldest = await session.scalar(
            select(JournalTransactionModel.committed_at)
            .where(JournalTransactionModel.org_id == org_id)
            .order_by(JournalTransactionModel.position)
            .limit(1)
        )
        rows = await session.execute(unpositioned_keys_statement(org_id, query, wanted, after=after, oldest=oldest))
        return [(0, row[0], int(row[1]), row[2]) for row in rows]

    async def _range(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, from_seq: int, to_seq: int
    ) -> AsyncIterator[JournalEntryModel]:
        first = from_seq
        while first <= to_seq:
            last = min(to_seq, first + WALK_PAGE - 1)
            rows = await self._require_session().scalars(
                select(JournalEntryModel)
                .where(
                    JournalEntryModel.org_id == org_id,
                    JournalEntryModel.chain_id == chain_id,
                    JournalEntryModel.seq.between(first, last),
                )
                .order_by(JournalEntryModel.seq)
            )
            for row in rows:
                yield row
            first = last + 1

    async def walk(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, from_seq: int, to_seq: int
    ) -> AsyncIterator[StoredEntryForVerification]:
        """In sequence order, in the caller's unit (REPEATABLE READ for a verification): one snapshot throughout."""
        async for row in self._range(org_id, chain_id, from_seq, to_seq):
            entry = _entry(row)
            yield StoredEntryForVerification(
                seq=entry.seq, content=entry.content(), prev_hash=entry.prev_hash, hash=entry.hash
            )

    async def export(self, org_id: uuid.UUID, chain_id: uuid.UUID, from_seq: int, to_seq: int) -> AsyncIterator[Entry]:
        async for row in self._range(org_id, chain_id, from_seq, to_seq):
            yield _entry(row)

    async def changed_chains(self, org_id: uuid.UUID, since: dt.datetime) -> Sequence[uuid.UUID]:
        rows = await self._require_session().scalars(
            select(JournalHeadModel.chain_id)
            .where(JournalHeadModel.org_id == org_id, JournalHeadModel.updated_at >= since, JournalHeadModel.seq > 0)
            .order_by(JournalHeadModel.chain_id)
        )
        return list(rows)


def _checkpoints_of(root: Any, org_id: uuid.UUID, chain_id: uuid.UUID, position: int | None) -> list[Any]:
    """The chain's checkpoints; as of ``position``, those issued by its commit that cover only entries the chain had
    then."""
    criteria: list[Any] = [root.org_id == org_id, root.chain_id == chain_id]
    if position is None:
        return criteria
    covered = (
        select(JournalEntryModel.seq)
        .join(
            JournalTransactionModel,
            and_(
                JournalTransactionModel.org_id == JournalEntryModel.org_id,
                JournalTransactionModel.txn_id == JournalEntryModel.txn_id,
            ),
        )
        .where(
            JournalEntryModel.org_id == org_id,
            JournalEntryModel.chain_id == chain_id,
            JournalTransactionModel.position <= position,
            JournalEntryModel.recorded_at <= _committed_by(org_id, position),
        )
        .order_by(JournalEntryModel.seq.desc())
        .limit(1)
        .scalar_subquery()
    )
    return [*criteria, root.issued_at <= _committed_by(org_id, position), root.last_seq <= covered]


def _committed_by(org_id: uuid.UUID, position: int) -> Any:
    """The commit time of the organization's greatest position at or below ``position``."""
    return (
        select(JournalTransactionModel.committed_at)
        .where(JournalTransactionModel.org_id == org_id, JournalTransactionModel.position <= position)
        .order_by(JournalTransactionModel.position.desc())
        .limit(1)
        .scalar_subquery()
    )


def _readable(root: Any, query: EntryQuery) -> ColumnElement[bool] | None:
    """A limited reader's rows: the readable projects' entries and the reader's own; None reads every row."""
    if query.readable_projects is None:
        return None
    allowed: list[ColumnElement[bool]] = []
    if query.readable_projects:
        allowed.append(root.project_id.in_(sorted(query.readable_projects)))
    if query.readable_member is not None:
        allowed.append(root.member_id == query.readable_member)
    return or_(*allowed) if allowed else false()


def _entry_criteria(root: Any, org_id: uuid.UUID, query: EntryQuery) -> list[ColumnElement[bool]]:
    """``listJournalEntries``' filters on ``root`` (the entries' model): the reader's visibility, trust, the
    attribution and subject columns, types, the period and a path."""
    criteria: list[Any] = [root.org_id == org_id]
    readable = _readable(root, query)
    if readable is not None:
        criteria.append(readable)
    if query.trust is not None:
        criteria.append(root.trust == query.trust)
    for column, value in (
        ("chain_id", query.chain_id),
        ("project_id", query.project_id),
        ("subject_type", query.subject_type),
        ("subject_id", query.subject_id),
        ("member_id", query.member_id),
        ("agent_id", query.agent_id),
        ("device_id", query.device_id),
        ("session_id", query.session_id),
        ("item_id", query.item_id),
    ):
        if value is not None:
            criteria.append(getattr(root, column) == value)
    if query.member_ids is not None:  # a team's entries at once; none named, none answered
        criteria.append(root.member_id.in_(sorted(query.member_ids)) if query.member_ids else false())
    if query.type_prefixes:
        criteria.append(
            or_(
                *(
                    (root.type == prefix) | func.starts_with(root.type, prefix.rstrip(".") + ".")
                    for prefix in query.type_prefixes
                )
            )
        )
    if query.since is not None:
        criteria.append(root.recorded_at >= query.since)
    if query.until is not None:
        criteria.append(root.recorded_at < query.until)
    if query.path_key is not None:
        keys = [query.path_key] if query.exact_path_key is None else [query.path_key, query.exact_path_key]
        path = [
            JournalPathModel.org_id == root.org_id,
            JournalPathModel.chain_id == root.chain_id,
            JournalPathModel.seq == root.seq,
            JournalPathModel.recorded_at == root.recorded_at,
            or_(*(_overlapping(key) for key in keys)),
        ]
        if query.source_id is not None:
            path.append(JournalPathModel.source_id == query.source_id)
        criteria.append(exists().where(*path))
    return criteria


def _overlapping(key: str) -> ColumnElement[bool]:
    """A named path that overlaps the path ``key`` (AC-48): the path itself or one of its folders, or a path under
    it. ``path_key`` is ``COLLATE "C"``, so the range ``[key/, key0)`` holds exactly the keys that start with
    ``key/`` (``0`` follows ``/``), and every branch reads ``journal_paths_key_ix``."""
    segments = key.split("/")
    ancestors = ["/".join(segments[: count + 1]) for count in range(len(segments))]
    return or_(
        JournalPathModel.path_key.in_(ancestors),
        and_(JournalPathModel.path_key >= key + "/", JournalPathModel.path_key < key + "0"),
    )


def _entry_cursor(page: PageRequest) -> tuple[int, uuid.UUID, int] | None:
    """The cursor's position, chain and sequence, or None for the first page."""
    if page.after is None:
        return None
    keys = page.after.keys
    try:
        if page.after.id is not None or len(keys) != 3:
            raise ValueError("an entry cursor holds a position, a chain and a sequence")
        position, chain, seq = keys
        if not isinstance(position, int) or not isinstance(seq, int) or not isinstance(chain, str):
            raise TypeError("an entry cursor's position and sequence are integers, its chain a string")
        if position < 0 or seq < 1:
            raise ValueError("an entry cursor's position is 0 or more and its sequence 1 or more")
        return position, uuid.UUID(chain), seq
    except (TypeError, ValueError) as error:
        raise ValidationFailed(
            "The cursor is not one this API returned.", errors=[("/cursor", "invalid cursor")]
        ) from error


def _transaction_of(entry: Any) -> ColumnElement[bool]:
    return and_(JournalTransactionModel.org_id == entry.org_id, JournalTransactionModel.txn_id == entry.txn_id)


def _placed(entry: Any, after: tuple[int, uuid.UUID, int] | None, as_of: int | None) -> list[ColumnElement[bool]]:
    """The position criteria of a page: after the cursor's entry in list order, at or below ``as_of``."""
    placed: list[ColumnElement[bool]] = []
    if as_of is not None:
        placed.append(JournalTransactionModel.position <= as_of)
    if after is not None:
        position, chain, seq = after
        placed.append(
            or_(
                JournalTransactionModel.position < position,
                and_(
                    JournalTransactionModel.position == position,
                    or_(entry.chain_id > chain, and_(entry.chain_id == chain, entry.seq < seq)),
                ),
            )
        )
    return placed


def earliest_statement(
    org_id: uuid.UUID,
    query: EntryQuery,
    wanted: int,
    *,
    after: tuple[int, uuid.UUID, int] | None,
    as_of: int | None,
    upper: dt.datetime,
    since: dt.datetime | None,
) -> Select[dt.datetime, int]:
    """The first part of a page's keys: the earliest recording time of the newest ``wanted`` positioned entries
    after ``after`` (and at or below ``as_of``), recorded by ``upper`` and after ``since``, on the filter's index
    in recording order, and how many there are (fewer than ``wanted``: the range holds no more)."""
    entry = JournalEntryModel
    criteria = _entry_criteria(entry, org_id, query)
    criteria.append(entry.recorded_at <= upper)
    if since is not None:
        criteria.append(entry.recorded_at > since)
    newest = (
        select(entry.recorded_at)
        .join(JournalTransactionModel, _transaction_of(entry))
        .where(*criteria, *_placed(entry, after, as_of))
        .order_by(entry.recorded_at.desc())
        .limit(wanted)
        .subquery("newest")
    )
    return select(func.min(newest.c.recorded_at), func.count())


def positioned_keys_statement(
    org_id: uuid.UUID,
    query: EntryQuery,
    wanted: int,
    *,
    after: tuple[int, uuid.UUID, int] | None,
    as_of: int | None,
    upper: dt.datetime,
    floor: dt.datetime,
) -> Select[int, uuid.UUID, int, dt.datetime]:
    """The second part: the keys of at most ``wanted`` positioned entries after ``after`` (and at or below
    ``as_of``) recorded in ``[floor, upper]``, by position, chain and sequence. ``floor`` is 30 seconds before the
    earliest time :func:`earliest_statement` answered, so the range holds the first ``wanted`` in position order
    (module documentation); both bounds are values, so the planner reads the range on the filter's index and
    prunes the partitions outside it.

    The positions are bounded below by the first one committed at or after ``floor``: an entry's transaction
    commits at or after its ``recorded_at``, and ``baton_commit_position`` gives positions commit times that never
    decrease, so every entry recorded in the range has a position at or above it. Without that bound a walk down the
    positions (the plan of a folder, where a page is a few thousand positions back) cannot stop when the range holds
    no further row, and reads every position of the organization looking for one."""
    entry = JournalEntryModel
    criteria = _entry_criteria(entry, org_id, query)
    criteria.extend([entry.recorded_at <= upper, entry.recorded_at >= floor])
    first = (
        select(JournalTransactionModel.position)
        .where(JournalTransactionModel.org_id == org_id, JournalTransactionModel.committed_at >= floor)
        .order_by(JournalTransactionModel.committed_at, JournalTransactionModel.position)
        .limit(1)
        .scalar_subquery()
    )
    return (
        select(JournalTransactionModel.position, entry.chain_id, entry.seq, entry.recorded_at)
        .join(JournalTransactionModel, _transaction_of(entry))
        .where(*criteria, JournalTransactionModel.position >= first, *_placed(entry, after, as_of))
        .order_by(JournalTransactionModel.position.desc(), entry.chain_id, entry.seq.desc())
        .limit(wanted)
    )


def unpositioned_keys_statement(
    org_id: uuid.UUID,
    query: EntryQuery,
    wanted: int,
    *,
    after: tuple[int, uuid.UUID, int] | None,
    oldest: dt.datetime | None,
) -> Select[uuid.UUID, int, dt.datetime]:
    """The keys of at most ``wanted`` matching entries without a kept position (recorded by ``oldest``, the oldest
    kept position's commit time, when there is one), by chain then sequence newest first, after ``after`` when it
    names one of them (position 0)."""
    entry = JournalEntryModel
    criteria = _entry_criteria(entry, org_id, query)
    if oldest is not None:
        criteria.append(entry.recorded_at <= oldest)
    criteria.append(not_(exists().where(_transaction_of(entry))))
    if after is not None and after[0] == 0:
        _, chain, seq = after
        criteria.append(or_(entry.chain_id > chain, and_(entry.chain_id == chain, entry.seq < seq)))
    return (
        select(entry.chain_id, entry.seq, entry.recorded_at)
        .where(*criteria)
        .order_by(entry.chain_id, entry.seq.desc())
        .limit(wanted)
    )


def sessions_that_wrote_statement(
    org_id: uuid.UUID, session_ids: Collection[uuid.UUID], since: dt.datetime, *, as_of: int | None
) -> Select[uuid.UUID | None]:
    """The sessions among ``session_ids`` that an entry recorded at or after ``since`` names, whose subject is not a
    session (a sign-in that only read touches only its own row), each once; as of ``as_of``, of the entries whose
    transaction's position is at or below it and of those without a kept position, as ``entries`` reads them."""
    entry = JournalEntryModel
    criteria: list[ColumnElement[bool]] = [
        entry.org_id == org_id,
        entry.session_id.in_(sorted(session_ids)),
        entry.recorded_at >= since,
        entry.subject_type != "session",
    ]
    if as_of is not None:
        criteria.append(
            or_(
                exists().where(_transaction_of(entry), JournalTransactionModel.position <= as_of),
                not_(exists().where(_transaction_of(entry))),
            )
        )
    return select(entry.session_id).where(*criteria).distinct()


def _checkpoint(row: JournalCheckpointModel) -> Checkpoint:
    return checkpoint_from_body(row.body, checkpoint_id=row.id)


@repository
class CheckpointRepository(Repository[JournalCheckpointModel, tuple[uuid.UUID, uuid.UUID]], CheckpointStore):
    """``CheckpointStore``: checkpoints as stored rows; the body is kept exactly as events.md defines it."""

    async def add(self, checkpoint: Checkpoint) -> None:
        await self._require_session().execute(
            insert(JournalCheckpointModel).values(
                org_id=checkpoint.org_id,
                id=checkpoint.id,
                chain_id=checkpoint.chain_id,
                reason=checkpoint.reason.value,
                first_seq=checkpoint.first_seq,
                last_seq=checkpoint.last_seq,
                last_hash=bytes.fromhex(checkpoint.last_hash),
                first_prev_hash=bytes.fromhex(checkpoint.first_prev_hash),
                issued_at=checkpoint.issued_at,
                prev_checkpoint_digest=bytes.fromhex(checkpoint.prev_checkpoint)
                if checkpoint.prev_checkpoint
                else None,
                body=checkpoint.body(),
                digest=bytes.fromhex(checkpoint.digest),
            )
        )

    async def latest(self, org_id: uuid.UUID, chain_id: uuid.UUID, *, position: int | None = None) -> Checkpoint | None:
        """The checkpoint covering the most entries; as of ``position``, among those :meth:`list` reads then."""
        root = JournalCheckpointModel
        row = await self._require_session().scalar(
            select(root)
            .where(*_checkpoints_of(root, org_id, chain_id, position))
            .order_by(root.last_seq.desc(), root.issued_at.desc())
            .limit(1)
        )
        return _checkpoint(row) if row is not None else None

    async def list(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, page: PageRequest, *, position: int | None = None
    ) -> Page[Checkpoint]:
        order = sort("last_seq")
        after = keyset_after(page, JournalCheckpointModel, org_id=org_id, sort_property="last_seq")

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            return statement.where(*_checkpoints_of(root, org_id, chain_id, position))

        spec: Specification[JournalCheckpointModel] = Specification(apply)
        window = await self.scroll(order, after, size=page.limit, spec=bound(spec, after, order))
        return page_of(window, _checkpoint, sort_property="last_seq")

    async def record_sink(self, org_id: uuid.UUID, checkpoint_id: uuid.UUID, sink_ref: str) -> None:
        """``baton_journal_record_sink`` (a definer function: checkpoint rows are immutable for the role)."""
        await self._require_session().execute(
            text("SELECT baton.baton_journal_record_sink(:id, :sink_ref)"), {"id": checkpoint_id, "sink_ref": sink_ref}
        )

    async def stale_chains(self, org_id: uuid.UUID, *, before: dt.datetime) -> Sequence[uuid.UUID]:
        rows = await self._require_session().scalars(_STALE_CHAINS, {"org_id": org_id, "before": before})
        return list(rows)

    async def lock_chain(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> ChainHead:
        """A transaction-level advisory lock per chain: it serializes checkpoint writers and never blocks an append
        (the head row's lock would, for the length of a sink write). The head is read after the lock, in the same
        statement as the unit's isolation: a snapshot taken before the lock would miss the previous holder's
        checkpoint, so anything but ``READ COMMITTED`` is refused."""
        session = self._require_session()
        await session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(f"baton:journal-checkpoints:{chain_id}", 0)))
        )
        found = (
            await session.execute(
                select(JournalHeadModel, func.current_setting("transaction_isolation")).where(
                    JournalHeadModel.org_id == org_id, JournalHeadModel.chain_id == chain_id
                )
            )
        ).first()
        if found is None:
            raise LookupError(f"journal chain {chain_id} has no head in this organization")
        head, isolation = found
        if isolation != "read committed":
            raise RuntimeError(f"a checkpoint is written in a READ COMMITTED unit, not {isolation}")
        return _head(head)


@repository
class RetentionRepository(Repository[JournalHeadModel, tuple[uuid.UUID, uuid.UUID]], RetentionGateway):
    """``RetentionGateway``: the retention and erasure the journal's definer function and grants allow."""

    async def apply_retention(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, *, before: dt.datetime, checkpoint: Checkpoint
    ) -> RetentionResult:
        """Remove the longest prefix whose entries are all older than ``before`` (time is not monotonic in
        sequence across concurrent appends, so the prefix ends before the first newer entry)."""
        session = self._require_session()
        # A prefix of a long chain may take longer than the 30 seconds a writing transaction may run; retention
        # changes no tracked state and takes no position, so it lifts the transaction cap for its own transaction.
        await session.execute(
            text(
                "SELECT set_config('statement_timeout', :timeout, true), set_config('transaction_timeout', '0', true)"
            ),
            {"timeout": RETENTION_STATEMENT_TIMEOUT},
        )
        first_newer = (
            select(func.min(JournalEntryModel.seq))
            .where(
                JournalEntryModel.org_id == JournalHeadModel.org_id,
                JournalEntryModel.chain_id == JournalHeadModel.chain_id,
                JournalEntryModel.seq >= JournalHeadModel.first_retained_seq,
                JournalEntryModel.recorded_at >= before,
            )
            .scalar_subquery()
        )
        through = (
            await session.execute(
                select(
                    (func.coalesce(first_newer, JournalHeadModel.seq + 1) - 1).label("through_seq"),
                    JournalHeadModel.first_retained_seq,
                ).where(JournalHeadModel.org_id == org_id, JournalHeadModel.chain_id == chain_id)
            )
        ).one()
        through_seq = int(through.through_seq)
        if through_seq < int(through.first_retained_seq):
            return RetentionResult(removed=0, through_seq=through_seq)
        removed = await session.scalar(
            text("SELECT baton.baton_journal_apply_retention(:org_id, :chain_id, :through_seq, :checkpoint)"),
            {"org_id": org_id, "chain_id": chain_id, "through_seq": through_seq, "checkpoint": checkpoint.id},
        )
        return RetentionResult(removed=int(removed or 0), through_seq=through_seq)

    async def erase_texts(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        result = await self._require_session().execute(
            update(TextModel)
            .where(TextModel.org_id == org_id, TextModel.author_member_id == member_id, TextModel.erased_at.is_(None))
            .values(body=None, salt=None, erased_at=func.now())
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    async def legal_hold(self, org_id: uuid.UUID) -> bool:
        # organizations belongs to identity, whose models this context does not import (layout.md rule 3).
        held = await self._require_session().scalar(
            text("SELECT legal_hold FROM baton.organizations WHERE id = :org_id"), {"org_id": org_id}
        )
        return bool(held)

    async def retention_months(self, org_id: uuid.UUID) -> int:
        months = await self._require_session().scalar(
            text("SELECT retention_months FROM baton.organizations WHERE id = :org_id"), {"org_id": org_id}
        )
        if months is None:
            raise LookupError(f"organization {org_id} is not visible in this unit")
        return int(months)

    async def organizations(self) -> list[uuid.UUID]:
        rows = await self._require_session().scalars(
            text("SELECT id FROM baton.baton_organizations() AS o (id) ORDER BY id")
        )
        return list(rows)
