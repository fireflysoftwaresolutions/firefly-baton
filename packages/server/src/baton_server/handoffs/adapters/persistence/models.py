"""Entity models of the handoffs context's tables (data-model.md, "Handoffs and inbox").

One pyfly ``Base`` model per table, column for column, with ``UtcDateTime`` for every ``timestamptz``; the
migrations own the DDL (``ddl-auto: none``), and the repositories of this package map the models to the
domain with pyfly's ``Mapper``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from pyfly.data.relational.sqlalchemy import Base, UtcDateTime
from sqlalchemy import FetchedValue, Integer, PrimaryKeyConstraint, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column


class HandoffModel(Base):
    __tablename__ = "handoffs"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    sender_kind: Mapped[str] = mapped_column(Text)
    sender_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    sender_member_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    sender_team_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    receiver_kind: Mapped[str] = mapped_column(Text)
    receiver_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    receiver_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    receiver_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    receiver_team_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    state: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    context: Mapped[Any] = mapped_column(JSONB)
    evidence: Mapped[Any] = mapped_column(JSONB, server_default=FetchedValue())
    expires_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    next_reminder_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    acknowledged_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    decided_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    decided_by_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    accepting_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    decline_reason_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    dismissed_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    claims_parked_until: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    sender_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    sender_device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    sender_device_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    sender_lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    sender_service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    sender_on_behalf_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    sender_trust: Mapped[str | None] = mapped_column(Text, nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class HandoffItemModel(Base):
    __tablename__ = "handoff_items"
    __table_args__ = (PrimaryKeyConstraint("org_id", "handoff_id", "kind", "ref_id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    handoff_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    ref_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
