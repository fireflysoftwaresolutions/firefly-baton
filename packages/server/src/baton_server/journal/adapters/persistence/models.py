"""Entity models of the journal context's tables (data-model.md, "Journal").

One pyfly ``Base`` model per table, column for column, with ``UtcDateTime`` for every ``timestamptz``; the
migrations own the DDL (``ddl-auto: none``), and the repositories of this package map the models to the
domain with pyfly's ``Mapper``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from pyfly.data.relational.sqlalchemy import Base, UtcDateTime
from sqlalchemy import BigInteger, Boolean, FetchedValue, LargeBinary, PrimaryKeyConstraint, SmallInteger, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, declared_attr, mapped_column


class TextModel(Base):
    __tablename__ = "texts"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    field: Mapped[str] = mapped_column(Text)
    author_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    salt: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    commitment: Mapped[bytes] = mapped_column(LargeBinary)
    redactions: Mapped[int] = mapped_column(SmallInteger, server_default=FetchedValue())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    erased_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)


class JournalChainModel(Base):
    __tablename__ = "journal_chains"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    initiative_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class JournalHeadModel(Base):
    __tablename__ = "journal_heads"
    __table_args__ = (PrimaryKeyConstraint("org_id", "chain_id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    chain_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, server_default=FetchedValue())
    hash: Mapped[bytes] = mapped_column(LargeBinary, server_default=FetchedValue())
    first_retained_seq: Mapped[int] = mapped_column(BigInteger, server_default=FetchedValue())
    retained_prev_hash: Mapped[bytes] = mapped_column(LargeBinary, server_default=FetchedValue())
    updated_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class JournalEntryModel(Base):
    __tablename__ = "journal_entries"
    __table_args__ = (PrimaryKeyConstraint("org_id", "chain_id", "seq", "recorded_at"), {"schema": "baton"})

    @declared_attr.directive
    def __mapper_args__(cls) -> dict[str, Any]:  # noqa: N805 - a declared_attr receives the class
        # The table's key includes the partition column; an entry's identity, and its cursor, is its id.
        return {"primary_key": [cls.__table__.c.org_id, cls.__table__.c.id]}

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    chain_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    recorded_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid)
    type: Mapped[str] = mapped_column(Text)
    type_version: Mapped[int] = mapped_column(SmallInteger, server_default=FetchedValue())
    subject_type: Mapped[str] = mapped_column(Text)
    subject_id: Mapped[str] = mapped_column(Text)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    trust: Mapped[str] = mapped_column(Text)
    member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    device_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    on_behalf_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    activity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    item_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    payload: Mapped[Any] = mapped_column(JSONB)
    text_refs: Mapped[Any] = mapped_column(JSONB, server_default=FetchedValue())
    client_seq: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    client_time: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    outage: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    prev_hash: Mapped[bytes] = mapped_column(LargeBinary)
    hash: Mapped[bytes] = mapped_column(LargeBinary)
    txn_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, server_default=FetchedValue())


class JournalPathModel(Base):
    __tablename__ = "journal_paths"
    __table_args__ = (
        PrimaryKeyConstraint("org_id", "chain_id", "seq", "path_key", "role", "recorded_at"),
        {"schema": "baton"},
    )

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    recorded_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), primary_key=True)
    chain_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    path: Mapped[str] = mapped_column(Text)
    path_key: Mapped[str] = mapped_column(Text, primary_key=True)
    role: Mapped[str] = mapped_column(Text, primary_key=True)


class JournalCheckpointModel(Base):
    __tablename__ = "journal_checkpoints"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    chain_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    reason: Mapped[str] = mapped_column(Text)
    first_seq: Mapped[int] = mapped_column(BigInteger)
    last_seq: Mapped[int] = mapped_column(BigInteger)
    last_hash: Mapped[bytes] = mapped_column(LargeBinary)
    first_prev_hash: Mapped[bytes] = mapped_column(LargeBinary)
    issued_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    prev_checkpoint_digest: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    body: Mapped[Any] = mapped_column(JSONB)
    digest: Mapped[bytes] = mapped_column(LargeBinary)
    algorithm: Mapped[str | None] = mapped_column(Text, nullable=True)
    key_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    signature: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    sink_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    sink_written_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)


class JournalTransactionModel(Base):
    """One row per writing transaction (ADR 0036): written only by ``baton_commit_position()``."""

    __tablename__ = "journal_transactions"
    __table_args__ = (PrimaryKeyConstraint("org_id", "position"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    position: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    txn_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    committed_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
