"""The journal's chains, entries, texts, checkpoints and retention on PostgreSQL."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator, Sequence
from typing import Any

from sqlalchemy import Row, text

from baton_server.journal.application.ports import ChainSummary, EntryQuery, RetentionResult, TextView
from baton_server.journal.domain.entries import ChainHead, ClientInfo, Entry, StoredText
from baton_server.journal.domain.verification import Checkpoint, StoredEntryForVerification, checkpoint_from_body
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.events import ChainKind, ChainRef
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest, page_of
from baton_server.shared.persistence.session import ambient_session

WALK_PAGE = 1000
"""Entries read per round trip when a verification or an export walks a chain."""

RETENTION_STATEMENT_TIMEOUT = "120s"

_OWNER_COLUMN = {ChainKind.ORGANIZATION: None, ChainKind.PROJECT: "project_id", ChainKind.INITIATIVE: "initiative_id"}

_ENTRY_COLUMNS = (
    "e.org_id, e.chain_id, e.seq, e.recorded_at, e.id, e.type, e.type_version, e.subject_type, e.subject_id, "
    "e.project_id, e.trust, e.member_id, e.agent_id, e.device_id, e.device_label, e.session_id, e.lane_id, "
    "e.service_account_id, e.on_behalf_member_id, e.activity_id, e.item_id, e.payload, e.text_refs, e.client_seq, "
    "e.client_time, e.outage, e.prev_hash, e.hash"
)
_CHAIN_COLUMNS = ", ".join(
    (
        "c.id",
        "c.kind",
        "c.project_id",
        "c.initiative_id",
        "c.created_at",
        "h.seq",
        "h.hash",
        "h.first_retained_seq",
        "h.retained_prev_hash",
    )
)

_INSERT_TEXT = text(
    "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
    "VALUES (:org_id, :id, :field, :author_member_id, :body, :salt, :commitment)"
)
_INSERT_ENTRY = text(
    "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, type_version, subject_type, "
    "subject_id, project_id, trust, member_id, agent_id, device_id, device_label, session_id, lane_id, "
    "service_account_id, on_behalf_member_id, activity_id, item_id, payload, text_refs, client_seq, client_time, "
    "outage, prev_hash, hash) VALUES (:org_id, :chain_id, :seq, :recorded_at, :id, :type, :type_version, "
    ":subject_type, :subject_id, :project_id, :trust, :member_id, :agent_id, :device_id, :device_label, :session_id, "
    ":lane_id, :service_account_id, :on_behalf_member_id, :activity_id, :item_id, CAST(:payload AS jsonb), "
    "CAST(:text_refs AS jsonb), :client_seq, :client_time, :outage, :prev_hash, :hash)"
)
_INSERT_PATH = text(
    "INSERT INTO baton.journal_paths (org_id, recorded_at, chain_id, seq, source_id, path, path_key, role) "
    "VALUES (:org_id, :recorded_at, :chain_id, :seq, :source_id, :path, :path_key, :role)"
)


def _hex(value: bytes | memoryview) -> str:
    return bytes(value).hex()


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _chain_ref(org_id: uuid.UUID, row: Row[Any]) -> ChainRef:
    kind = ChainKind(row.kind)
    if kind is ChainKind.PROJECT:
        return ChainRef(kind, row.project_id)
    if kind is ChainKind.INITIATIVE:
        return ChainRef(kind, row.initiative_id)
    return ChainRef(kind, org_id)


def _head(chain_id: uuid.UUID, row: Row[Any]) -> ChainHead:
    return ChainHead(
        chain_id=chain_id,
        seq=int(row.seq),
        hash=_hex(row.hash),
        first_retained_seq=int(row.first_retained_seq),
        retained_prev_hash=_hex(row.retained_prev_hash),
    )


def _summary(org_id: uuid.UUID, row: Row[Any]) -> ChainSummary:
    return ChainSummary(id=row.id, ref=_chain_ref(org_id, row), head=_head(row.id, row), created_at=row.created_at)


def _entry(row: Row[Any]) -> Entry:
    attribution = Attribution(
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
    refs = tuple((ref["field"], uuid.UUID(ref["text_id"]), ref["commitment"]) for ref in _json(row.text_refs))
    return Entry(
        org_id=row.org_id,
        chain_id=row.chain_id,
        seq=int(row.seq),
        id=row.id,
        type=row.type,
        type_version=int(row.type_version),
        recorded_at=row.recorded_at,
        subject_type=row.subject_type,
        subject_id=row.subject_id,
        project_id=row.project_id,
        attribution=attribution,
        payload=_json(row.payload),
        text_refs=refs,
        client=ClientInfo(seq=row.client_seq, time=row.client_time, outage=bool(row.outage)),
        prev_hash=_hex(row.prev_hash),
        hash=_hex(row.hash),
    )


def _text_values(org_id: uuid.UUID, stored: StoredText) -> dict[str, Any]:
    return {
        "org_id": org_id,
        "id": stored.id,
        "field": stored.field,
        "author_member_id": stored.author_member_id,
        "body": stored.body,
        "salt": stored.salt,
        "commitment": stored.commitment,
    }


class PostgresTextWriter:
    """``TextWriter`` of journal.application.api: one ``texts`` row in the open unit of work."""

    async def add(self, org_id: uuid.UUID, text: StoredText) -> None:
        await ambient_session().execute(_INSERT_TEXT, _text_values(org_id, text))


class PostgresJournalPort:
    """``JournalPort``: chains on first use, the head lock, and appends the chain guard checks."""

    async def chain_id(self, org_id: uuid.UUID, chain: ChainRef) -> uuid.UUID:
        session = ambient_session()
        column = _OWNER_COLUMN[chain.kind]
        owner = f"{column} = :owner" if column else "TRUE"
        find = text(f"SELECT id FROM baton.journal_chains WHERE org_id = :org_id AND kind = :kind AND {owner}")  # noqa: S608
        values = {"org_id": org_id, "kind": chain.kind.value, "owner": chain.owner_id}
        found = (await session.execute(find, values)).scalar_one_or_none()
        if found is not None:
            return found
        conflict = {
            ChainKind.ORGANIZATION: "(org_id) WHERE kind = 'organization'",
            ChainKind.PROJECT: "(org_id, project_id) WHERE kind = 'project'",
            ChainKind.INITIATIVE: "(org_id, initiative_id) WHERE kind = 'initiative'",
        }[chain.kind]
        insert = text(
            "INSERT INTO baton.journal_chains (org_id, id, kind, project_id, initiative_id) "  # noqa: S608
            f"VALUES (:org_id, :id, :kind, :project_id, :initiative_id) ON CONFLICT {conflict} DO NOTHING"
        )
        await session.execute(
            insert,
            {
                "org_id": org_id,
                "id": uuid7(),
                "kind": chain.kind.value,
                "project_id": chain.owner_id if chain.kind is ChainKind.PROJECT else None,
                "initiative_id": chain.owner_id if chain.kind is ChainKind.INITIATIVE else None,
            },
        )
        return (await session.execute(find, values)).scalar_one()

    async def lock_head(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> ChainHead:
        session = ambient_session()
        locked = (
            await session.execute(
                text("SELECT seq, hash FROM baton.baton_journal_lock_head(:chain_id)"), {"chain_id": chain_id}
            )
        ).first()
        if locked is None:
            raise LookupError(f"journal chain {chain_id} has no head in this organization")
        retained = (
            await session.execute(
                text(
                    "SELECT first_retained_seq, retained_prev_hash FROM baton.journal_heads "
                    "WHERE org_id = :org_id AND chain_id = :chain_id"
                ),
                {"org_id": org_id, "chain_id": chain_id},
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
        session = ambient_session()
        for entry in sorted(entries, key=lambda item: (str(item.chain_id), item.seq)):
            for stored in entry.texts:
                await session.execute(_INSERT_TEXT, _text_values(entry.org_id, stored))
            await session.execute(_INSERT_ENTRY, _entry_values(entry))
            if entry.paths:
                await session.execute(
                    _INSERT_PATH,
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


def _entry_values(entry: Entry) -> dict[str, Any]:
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
        "payload": json.dumps(entry.payload, sort_keys=True, separators=(",", ":")),
        "text_refs": json.dumps(
            [
                {"field": name, "text_id": str(text_id), "commitment": digest}
                for name, text_id, digest in entry.text_refs
            ]
        ),
        "client_seq": entry.client.seq,
        "client_time": entry.client.time,
        "outage": entry.client.outage,
        "prev_hash": bytes.fromhex(entry.prev_hash),
        "hash": bytes.fromhex(entry.hash),
    }


class PostgresChainReader:
    """``ChainReader``: chains, heads and entries of the caller's organization."""

    async def chains(self, org_id: uuid.UUID, page: PageRequest) -> Page[ChainSummary]:
        rows = (
            await ambient_session().execute(
                text(
                    f"SELECT {_CHAIN_COLUMNS} FROM baton.journal_chains c "  # noqa: S608
                    "JOIN baton.journal_heads h ON h.org_id = c.org_id AND h.chain_id = c.id "
                    "WHERE c.org_id = :org_id AND (CAST(:after AS uuid) IS NULL OR c.id > CAST(:after AS uuid)) "
                    "ORDER BY c.id LIMIT :limit"
                ),
                {"org_id": org_id, "after": page.after.id if page.after else None, "limit": page.limit + 1},
            )
        ).all()
        return page_of([_summary(org_id, row) for row in rows], page, lambda summary: Cursor(None, summary.id))

    async def chain(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> ChainSummary | None:
        row = (
            await ambient_session().execute(
                text(
                    f"SELECT {_CHAIN_COLUMNS} FROM baton.journal_chains c "  # noqa: S608
                    "JOIN baton.journal_heads h ON h.org_id = c.org_id AND h.chain_id = c.id "
                    "WHERE c.org_id = :org_id AND c.id = :chain_id"
                ),
                {"org_id": org_id, "chain_id": chain_id},
            )
        ).first()
        return _summary(org_id, row) if row is not None else None

    async def head(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> ChainHead | None:
        row = (
            await ambient_session().execute(
                text(
                    "SELECT seq, hash, first_retained_seq, retained_prev_hash FROM baton.journal_heads "
                    "WHERE org_id = :org_id AND chain_id = :chain_id"
                ),
                {"org_id": org_id, "chain_id": chain_id},
            )
        ).first()
        return _head(chain_id, row) if row is not None else None

    async def entry(self, org_id: uuid.UUID, entry_id: uuid.UUID) -> Entry | None:
        row = (
            await ambient_session().execute(
                text(f"SELECT {_ENTRY_COLUMNS} FROM baton.journal_entries e WHERE e.org_id = :org_id AND e.id = :id"),  # noqa: S608
                {"org_id": org_id, "id": entry_id},
            )
        ).first()
        return _entry(row) if row is not None else None

    async def entries(self, org_id: uuid.UUID, query: EntryQuery, page: PageRequest) -> Page[Entry]:
        """Newest first by ``(recorded_at, id)``; each filter is an equality on an indexed column, so the
        partition indexes of that dimension serve the read."""
        conditions = ["e.org_id = :org_id"]
        values: dict[str, Any] = {"org_id": org_id, "limit": page.limit + 1}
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
                conditions.append(f"e.{column} = :{column}")
                values[column] = value
        if query.type_prefixes:
            alternatives = []
            for index, prefix in enumerate(query.type_prefixes):
                values[f"type_{index}"] = prefix
                values[f"type_prefix_{index}"] = prefix.rstrip(".") + "."
                alternatives.append(f"e.type = :type_{index} OR starts_with(e.type, :type_prefix_{index})")
            conditions.append("(" + " OR ".join(alternatives) + ")")
        if query.since is not None:
            conditions.append("e.recorded_at >= :since")
            values["since"] = query.since
        if query.until is not None:
            conditions.append("e.recorded_at < :until")
            values["until"] = query.until
        if query.path_key is not None:
            conditions.append(
                "EXISTS (SELECT 1 FROM baton.journal_paths p WHERE p.org_id = e.org_id AND p.chain_id = e.chain_id "  # noqa: S608
                "AND p.seq = e.seq AND p.recorded_at = e.recorded_at AND p.path_key = :path_key"
                + (" AND p.source_id = :source_id" if query.source_id is not None else "")
                + ")"
            )
            values["path_key"] = query.path_key
            if query.source_id is not None:
                values["source_id"] = query.source_id
        if page.after is not None:
            if not isinstance(page.after.sort_key, str):
                raise ValueError("a journal entry cursor holds the recorded time")
            conditions.append("(e.recorded_at, e.id) < (:after_time, :after_id)")
            values["after_time"] = dt.datetime.fromisoformat(page.after.sort_key)
            values["after_id"] = page.after.id
        statement = text(
            f"SELECT {_ENTRY_COLUMNS} FROM baton.journal_entries e WHERE {' AND '.join(conditions)} "  # noqa: S608
            "ORDER BY e.recorded_at DESC, e.id DESC LIMIT :limit"
        )
        rows = (await ambient_session().execute(statement, values)).all()
        return page_of(
            [_entry(row) for row in rows], page, lambda entry: Cursor(entry.recorded_at.isoformat(), entry.id)
        )

    async def _range(self, org_id: uuid.UUID, chain_id: uuid.UUID, from_seq: int, to_seq: int) -> AsyncIterator[Entry]:
        statement = text(
            f"SELECT {_ENTRY_COLUMNS} FROM baton.journal_entries e "  # noqa: S608
            "WHERE e.org_id = :org_id AND e.chain_id = :chain_id AND e.seq BETWEEN :first AND :last ORDER BY e.seq"
        )
        first = from_seq
        while first <= to_seq:
            last = min(to_seq, first + WALK_PAGE - 1)
            rows = (
                await ambient_session().execute(
                    statement, {"org_id": org_id, "chain_id": chain_id, "first": first, "last": last}
                )
            ).all()
            for row in rows:
                yield _entry(row)
            first = last + 1

    async def walk(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, from_seq: int, to_seq: int
    ) -> AsyncIterator[StoredEntryForVerification]:
        """In sequence order, in the caller's unit (REPEATABLE READ for a verification): one snapshot throughout."""
        async for entry in self._range(org_id, chain_id, from_seq, to_seq):
            yield StoredEntryForVerification(
                seq=entry.seq, content=entry.content(), prev_hash=entry.prev_hash, hash=entry.hash
            )

    async def export(self, org_id: uuid.UUID, chain_id: uuid.UUID, from_seq: int, to_seq: int) -> AsyncIterator[Entry]:
        async for entry in self._range(org_id, chain_id, from_seq, to_seq):
            yield entry

    async def changed_chains(self, org_id: uuid.UUID, since: dt.datetime) -> Sequence[uuid.UUID]:
        rows = await ambient_session().execute(
            text(
                "SELECT chain_id FROM baton.journal_heads WHERE org_id = :org_id AND updated_at >= :since AND seq > 0 "
                "ORDER BY chain_id"
            ),
            {"org_id": org_id, "since": since},
        )
        return [row[0] for row in rows]


class PostgresTextStore:
    """``TextStore``: bodies of texts by id; an erased text has no body."""

    async def bodies(self, org_id: uuid.UUID, text_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, TextView]:
        if not text_ids:
            return {}
        rows = await ambient_session().execute(
            text(
                "SELECT id, field, body, author_member_id, erased_at IS NOT NULL AS erased FROM baton.texts "
                "WHERE org_id = :org_id AND id = ANY (CAST(:ids AS uuid[]))"
            ),
            {"org_id": org_id, "ids": list(dict.fromkeys(text_ids))},
        )
        return {
            row.id: TextView(
                id=row.id, field=row.field, body=row.body, author_member_id=row.author_member_id, erased=row.erased
            )
            for row in rows
        }


class PostgresCheckpointStore:
    """``CheckpointStore``: checkpoints as stored rows; the body is kept exactly as events.md defines it."""

    async def add(self, checkpoint: Checkpoint) -> None:
        await ambient_session().execute(
            text(
                "INSERT INTO baton.journal_checkpoints (org_id, id, chain_id, reason, first_seq, last_seq, last_hash, "
                "first_prev_hash, issued_at, prev_checkpoint_digest, body, digest) VALUES (:org_id, :id, :chain_id, "
                ":reason, :first_seq, :last_seq, :last_hash, :first_prev_hash, :issued_at, :prev, "
                "CAST(:body AS jsonb), :digest)"
            ),
            {
                "org_id": checkpoint.org_id,
                "id": checkpoint.id,
                "chain_id": checkpoint.chain_id,
                "reason": checkpoint.reason.value,
                "first_seq": checkpoint.first_seq,
                "last_seq": checkpoint.last_seq,
                "last_hash": bytes.fromhex(checkpoint.last_hash),
                "first_prev_hash": bytes.fromhex(checkpoint.first_prev_hash),
                "issued_at": checkpoint.issued_at,
                "prev": bytes.fromhex(checkpoint.prev_checkpoint) if checkpoint.prev_checkpoint else None,
                "body": json.dumps(checkpoint.body(), sort_keys=True),
                "digest": bytes.fromhex(checkpoint.digest),
            },
        )

    async def latest(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> Checkpoint | None:
        row = (
            await ambient_session().execute(
                text(
                    "SELECT id, body FROM baton.journal_checkpoints WHERE org_id = :org_id AND chain_id = :chain_id "
                    "ORDER BY last_seq DESC, issued_at DESC LIMIT 1"
                ),
                {"org_id": org_id, "chain_id": chain_id},
            )
        ).first()
        return checkpoint_from_body(_json(row.body), checkpoint_id=row.id) if row is not None else None

    async def list(self, org_id: uuid.UUID, chain_id: uuid.UUID, page: PageRequest) -> Page[Checkpoint]:
        after = page.after
        if after is not None and not isinstance(after.sort_key, int):
            raise ValueError("a checkpoint cursor holds the last sequence")
        rows = (
            await ambient_session().execute(
                text(
                    "SELECT id, body FROM baton.journal_checkpoints WHERE org_id = :org_id AND chain_id = :chain_id "
                    "AND (CAST(:after_seq AS bigint) IS NULL OR (last_seq, id) < (:after_seq, :after_id)) "
                    "ORDER BY last_seq DESC, id DESC LIMIT :limit"
                ),
                {
                    "org_id": org_id,
                    "chain_id": chain_id,
                    "after_seq": after.sort_key if after else None,
                    "after_id": after.id if after else uuid.UUID(int=0),
                    "limit": page.limit + 1,
                },
            )
        ).all()
        checkpoints = [checkpoint_from_body(_json(row.body), checkpoint_id=row.id) for row in rows]
        return page_of(checkpoints, page, lambda checkpoint: Cursor(checkpoint.last_seq, checkpoint.id))

    async def record_sink(self, org_id: uuid.UUID, checkpoint_id: uuid.UUID, sink_ref: str) -> None:
        await ambient_session().execute(
            text("SELECT baton.baton_journal_record_sink(:id, :sink_ref)"), {"id": checkpoint_id, "sink_ref": sink_ref}
        )


class PostgresRetentionGateway:
    """``RetentionGateway``: the retention and erasure the journal's definer function and grants allow."""

    async def apply_retention(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, *, before: dt.datetime, checkpoint: Checkpoint
    ) -> RetentionResult:
        """Remove the longest prefix whose entries are all older than ``before`` (time is not monotonic in
        sequence across concurrent appends, so the prefix ends before the first newer entry)."""
        session = ambient_session()
        await session.execute(
            text("SELECT set_config('statement_timeout', :timeout, true)"), {"timeout": RETENTION_STATEMENT_TIMEOUT}
        )
        through = (
            await session.execute(
                text(
                    "SELECT coalesce((SELECT min(e.seq) FROM baton.journal_entries e WHERE e.org_id = h.org_id "
                    "AND e.chain_id = h.chain_id AND e.seq >= h.first_retained_seq AND e.recorded_at >= :before), "
                    "h.seq + 1) - 1 AS through_seq, h.first_retained_seq FROM baton.journal_heads h "
                    "WHERE h.org_id = :org_id AND h.chain_id = :chain_id"
                ),
                {"org_id": org_id, "chain_id": chain_id, "before": before},
            )
        ).one()
        through_seq = int(through.through_seq)
        if through_seq < int(through.first_retained_seq):
            return RetentionResult(removed=0, through_seq=through_seq)
        removed = (
            await session.execute(
                text("SELECT baton.baton_journal_apply_retention(:org_id, :chain_id, :through_seq, :checkpoint)"),
                {"org_id": org_id, "chain_id": chain_id, "through_seq": through_seq, "checkpoint": checkpoint.id},
            )
        ).scalar_one()
        return RetentionResult(removed=int(removed), through_seq=through_seq)

    async def erase_texts(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        result = await ambient_session().execute(
            text(
                "UPDATE baton.texts SET body = NULL, salt = NULL, erased_at = now() "
                "WHERE org_id = :org_id AND author_member_id = :member_id AND erased_at IS NULL"
            ),
            {"org_id": org_id, "member_id": member_id},
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    async def legal_hold(self, org_id: uuid.UUID) -> bool:
        held = (
            await ambient_session().execute(
                text("SELECT legal_hold FROM baton.organizations WHERE id = :org_id"), {"org_id": org_id}
            )
        ).scalar_one_or_none()
        return bool(held)
