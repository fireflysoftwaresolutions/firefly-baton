"""The journal's chains, entries, texts, checkpoints and retention on PostgreSQL, as pyfly ``@repository`` classes.

Each repository implements one port of journal.application (``TextWriter`` and ``TextStore`` share the texts).
Rows map to the domain with pyfly's ``Mapper``; lists page by keyset (``Repository.scroll``) behind the contract's
cursors. Raw SQL is left only where pyfly has no API: the head lock and the record of a sink, which are definer
functions (``baton_journal_lock_head``, ``baton_journal_record_sink``), and retention's definer call.

One write path per table: entries, their texts and paths are inserted by :meth:`JournalRepository.append` only, in
sequence order, so the chain guard (a trigger) moves each head; texts written on their own go through
:meth:`TextRepository.add`. An append also makes ``baton_commit_position()`` the unit's last statement but its live
events (shared.persistence.positions.journaled), so every unit that journals gets its journal position (ADR 0036).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator, Sequence
from typing import Any

from pyfly.container import repository
from pyfly.data import Mapper
from pyfly.data.relational.sqlalchemy import Repository, Specification
from sqlalchemy import Select, exists, func, insert, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from baton_server.journal.adapters.persistence.models import (
    JournalChainModel,
    JournalCheckpointModel,
    JournalEntryModel,
    JournalHeadModel,
    JournalPathModel,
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
from baton_server.shared.kernel.events import ChainKind, ChainRef
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.persistence.pages import bound, page_of, position, sort
from baton_server.shared.persistence.positions import journaled

WALK_PAGE = 1000
"""Entries read per round trip when a verification or an export walks a chain."""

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
        partial = {
            ChainKind.ORGANIZATION: ([JournalChainModel.org_id], JournalChainModel.kind == "organization"),
            ChainKind.PROJECT: (
                [JournalChainModel.org_id, JournalChainModel.project_id],
                JournalChainModel.kind == "project",
            ),
            ChainKind.INITIATIVE: (
                [JournalChainModel.org_id, JournalChainModel.initiative_id],
                JournalChainModel.kind == "initiative",
            ),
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


def _with_head(statement: Select[*tuple[Any, ...]]) -> Select[*tuple[Any, ...]]:
    return statement.join(
        JournalHeadModel,
        (JournalHeadModel.org_id == JournalChainModel.org_id) & (JournalHeadModel.chain_id == JournalChainModel.id),
    )


@repository
class ChainRepository(Repository[JournalChainModel, tuple[uuid.UUID, uuid.UUID]], ChainReader):
    """``ChainReader``: chains, heads and entries of the caller's organization."""

    async def chains(self, org_id: uuid.UUID, page: PageRequest) -> Page[ChainSummary]:
        order = sort(None, descending=False)
        after = position(page, JournalChainModel, org_id=org_id, sort_property=None)
        window = await self.scroll(
            order,
            after,
            size=page.limit,
            spec=Specification(lambda root, q: q.where(root.org_id == org_id)),
        )
        heads = await self._heads(org_id, [chain.id for chain in window.items])
        return page_of(window, lambda chain: _summary(chain, heads[chain.id]), sort_property=None)

    async def _heads(self, org_id: uuid.UUID, chain_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, JournalHeadModel]:
        if not chain_ids:
            return {}
        rows = await self._require_session().scalars(
            select(JournalHeadModel).where(JournalHeadModel.org_id == org_id, JournalHeadModel.chain_id.in_(chain_ids))
        )
        return {row.chain_id: row for row in rows}

    async def chain(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> ChainSummary | None:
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

    async def entry(self, org_id: uuid.UUID, entry_id: uuid.UUID) -> Entry | None:
        row = await self._require_session().scalar(
            select(JournalEntryModel).where(JournalEntryModel.org_id == org_id, JournalEntryModel.id == entry_id)
        )
        return _entry(row) if row is not None else None

    async def entries(self, org_id: uuid.UUID, query: EntryQuery, page: PageRequest) -> Page[Entry]:
        """Newest first by ``(recorded_at, id)``; each filter is an equality on an indexed column, so the
        partition indexes of that dimension serve the read."""
        order = sort("recorded_at")
        after = position(page, JournalEntryModel, org_id=org_id, sort_property="recorded_at")
        entries = Repository(JournalEntryModel, self._require_session())  # manual mode: this operation's session
        window = await entries.scroll(
            order, after, size=page.limit, spec=bound(_entry_filter(org_id, query), after, order)
        )
        return page_of(window, _entry, sort_property="recorded_at")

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


def _entry_filter(org_id: uuid.UUID, query: EntryQuery) -> Specification[JournalEntryModel]:
    def apply(root: Any, statement: Select[Any]) -> Select[Any]:
        criteria: list[Any] = [root.org_id == org_id]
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
            path = [
                JournalPathModel.org_id == root.org_id,
                JournalPathModel.chain_id == root.chain_id,
                JournalPathModel.seq == root.seq,
                JournalPathModel.recorded_at == root.recorded_at,
                JournalPathModel.path_key == query.path_key,
            ]
            if query.source_id is not None:
                path.append(JournalPathModel.source_id == query.source_id)
            criteria.append(exists().where(*path))
        return statement.where(*criteria)

    return Specification(apply)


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

    async def latest(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> Checkpoint | None:
        row = await self._require_session().scalar(
            select(JournalCheckpointModel)
            .where(JournalCheckpointModel.org_id == org_id, JournalCheckpointModel.chain_id == chain_id)
            .order_by(JournalCheckpointModel.last_seq.desc(), JournalCheckpointModel.issued_at.desc())
            .limit(1)
        )
        return _checkpoint(row) if row is not None else None

    async def list(self, org_id: uuid.UUID, chain_id: uuid.UUID, page: PageRequest) -> Page[Checkpoint]:
        order = sort("last_seq")
        after = position(page, JournalCheckpointModel, org_id=org_id, sort_property="last_seq")
        spec: Specification[JournalCheckpointModel] = Specification(
            lambda root, q: q.where(root.org_id == org_id, root.chain_id == chain_id)
        )
        window = await self.scroll(order, after, size=page.limit, spec=bound(spec, after, order))
        return page_of(window, _checkpoint, sort_property="last_seq")

    async def record_sink(self, org_id: uuid.UUID, checkpoint_id: uuid.UUID, sink_ref: str) -> None:
        """``baton_journal_record_sink`` (a definer function: checkpoint rows are immutable for the role)."""
        await self._require_session().execute(
            text("SELECT baton.baton_journal_record_sink(:id, :sink_ref)"), {"id": checkpoint_id, "sink_ref": sink_ref}
        )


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
