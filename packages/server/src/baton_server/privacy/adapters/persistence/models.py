"""The entity model of the privacy context's table (data-model.md, "Imports and data requests").

One pyfly ``Base`` model, column for column, with ``UtcDateTime`` for every ``timestamptz``; the migrations own the
DDL. ``artifact`` (an export's JSON document until its one download or its expiry) is deferred: a read of requests
never loads it, only ``put_artifact`` and ``take_artifact`` touch it.
"""

from __future__ import annotations

import datetime as dt
import uuid

from pyfly.data.relational.sqlalchemy import Base, UtcDateTime
from sqlalchemy import FetchedValue, Integer, LargeBinary, PrimaryKeyConstraint, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column


class DataRequestModel(Base):
    __tablename__ = "data_requests"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    member_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    requested_by_member_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    state: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    approved_by_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    due_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    completed_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    artifact_ref_hash: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    download_until: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    downloaded_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    refusal_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    lease_end: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    artifact: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)
