"""Entity models of the registry's tables (data-model.md, "Schema registry and item types").

One pyfly ``Base`` model per table, column for column; the migrations own the DDL (``ddl-auto: none``).
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from pyfly.data.relational.sqlalchemy import Base, UtcDateTime
from sqlalchemy import Boolean, FetchedValue, Integer, LargeBinary, PrimaryKeyConstraint, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column


class SchemaDocumentModel(Base):
    __tablename__ = "schema_documents"
    __table_args__ = (PrimaryKeyConstraint("org_id", "ref"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    ref: Mapped[str] = mapped_column(Text, primary_key=True)
    namespace: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    title: Mapped[str] = mapped_column(Text)
    meta_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    document: Mapped[Any] = mapped_column(JSONB)
    digest: Mapped[bytes] = mapped_column(LargeBinary)
    published_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    published_by_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    reason_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    withdrawn_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    withdrawn_by_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    withdraw_reason_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class ItemTypeModel(Base):
    __tablename__ = "item_types"
    __table_args__ = (PrimaryKeyConstraint("org_id", "key"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    prefix: Mapped[str] = mapped_column(Text)
    built_in: Mapped[bool] = mapped_column(Boolean)
    hidden: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    template_ref: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
