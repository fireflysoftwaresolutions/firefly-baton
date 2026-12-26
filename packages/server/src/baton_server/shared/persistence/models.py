"""Entity models of the tables more than one context writes, or that belong to no context: live events, session
notices, idempotency keys (data-model.md, "Live events, notices, idempotency keys"), mentions (written by every
context whose text can mention someone), search documents (every searchable record), the devkit imports and the
history retention marks (data-model.md, "Retention, partitions and erasure").

One pyfly ``Base`` model per table, column for column; the migrations own the DDL (``ddl-auto: none``).
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from pyfly.data.relational.sqlalchemy import Base, UtcDateTime
from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    FetchedValue,
    Integer,
    LargeBinary,
    PrimaryKeyConstraint,
    SmallInteger,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column


class LiveEventModel(Base):
    __tablename__ = "live_events"
    __table_args__ = (PrimaryKeyConstraint("id"), {"schema": "baton"})

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    audience: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text)
    event: Mapped[Any] = mapped_column(JSONB)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class SessionNoticeModel(Base):
    __tablename__ = "session_notices"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    kind: Mapped[str] = mapped_column(Text)
    payload: Mapped[Any] = mapped_column(JSONB)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    delivered_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)


class IdempotencyKeyModel(Base):
    __tablename__ = "idempotency_keys"
    __table_args__ = (PrimaryKeyConstraint("org_id", "principal_id", "key"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    principal_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    method: Mapped[str] = mapped_column(Text)
    route: Mapped[str] = mapped_column(Text)
    body_sha256: Mapped[bytes] = mapped_column(LargeBinary)
    status_code: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    response_body: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    response_headers: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class MentionModel(Base):
    __tablename__ = "mentions"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    source_type: Mapped[str] = mapped_column(Text)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    team_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class SearchDocumentModel(Base):
    __tablename__ = "search_documents"
    __table_args__ = (PrimaryKeyConstraint("org_id", "kind", "record_id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    record_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    initiative_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    tsv: Mapped[Any | None] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('simple', baton.baton_immutable_unaccent(coalesce(title, ''))), 'A') || "
            "setweight(to_tsvector('simple', baton.baton_immutable_unaccent(left(coalesce(body, ''), 100000))), 'B')",
            persisted=True,
        ),
        nullable=True,
    )
    author_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class ImportModel(Base):
    __tablename__ = "imports"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    source_system: Mapped[str] = mapped_column(Text)
    source_ref: Mapped[str] = mapped_column(Text)
    source_commit: Mapped[str | None] = mapped_column(Text, nullable=True)
    dry_run: Mapped[bool] = mapped_column(Boolean)
    state: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    identity_map: Mapped[Any] = mapped_column(JSONB, server_default=FetchedValue())
    report: Mapped[Any] = mapped_column(JSONB, server_default=FetchedValue())
    started_by_member_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    completed_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    """Raised by every change of the identity map: updateImport checks the version it read."""


class ImportRecordModel(Base):
    __tablename__ = "import_records"
    __table_args__ = (
        PrimaryKeyConstraint("org_id", "source_system", "source_id", "source_version"),
        {"schema": "baton"},
    )

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    source_system: Mapped[str] = mapped_column(Text, primary_key=True)
    source_id: Mapped[str] = mapped_column(Text, primary_key=True)
    source_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    record_kind: Mapped[str] = mapped_column(Text)
    target_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    import_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    content_sha256: Mapped[bytes] = mapped_column(LargeBinary)
    applied_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class HistoryRetentionMarkModel(Base):
    """How far an organization's history retention got (ADR 0036): one row per organization that retention reached,
    written only by ``baton_history_apply_retention``; the runtime and read-only roles read it under the tenant
    policy."""

    __tablename__ = "history_retention_marks"
    __table_args__ = (PrimaryKeyConstraint("org_id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    cutoff_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    partition_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    partition_from: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    positions_from: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
