"""Entity models of the inbox context's tables (data-model.md, "Handoffs and inbox").

One pyfly ``Base`` model per table, column for column, with ``UtcDateTime`` for every ``timestamptz``; the
migrations own the DDL (``ddl-auto: none``), and the repositories of this package map the models to the
domain with pyfly's ``Mapper``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from pyfly.data.relational.sqlalchemy import Base, UtcDateTime
from sqlalchemy import Computed, FetchedValue, Integer, PrimaryKeyConstraint, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column


class RequestModel(Base):
    __tablename__ = "requests"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    subject_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    from_member_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    from_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    from_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    to_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    to_team_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    to_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    text_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    due_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    state: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    answered_by_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    answered_by_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    answer_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    answered_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    from_device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    from_device_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    from_lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    from_service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    from_on_behalf_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    from_trust: Mapped[str | None] = mapped_column(Text, nullable=True)
    answered_by_device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    answered_by_device_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    answered_by_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    answered_by_lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    answered_by_service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    answered_by_on_behalf_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    answered_by_trust: Mapped[str | None] = mapped_column(Text, nullable=True)
    addressee_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, Computed("coalesce(to_member_id, to_team_id, to_agent_id)", persisted=True)
    )
    """The one addressee (a member, team or agent id), which requests_addressee_ix lists."""
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    take_for: Mapped[str | None] = mapped_column(Text, nullable=True)
    decider_basis: Mapped[str | None] = mapped_column(Text, nullable=True)
    passed_over: Mapped[Any] = mapped_column(JSONB, server_default=FetchedValue())
    """A take request's deciders passed over: member ids, reasons (away, no_role) and dates, in order."""


class InboxItemModel(Base):
    __tablename__ = "inbox_items"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    member_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    kind: Mapped[str] = mapped_column(Text)
    ref_type: Mapped[str] = mapped_column(Text)
    ref_id: Mapped[str] = mapped_column(Text)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    group_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    taken_by_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    done_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    waiting_since: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    ends_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    reason_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    initiative_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    """The initiative the item is about, with no project; null for any other item."""
