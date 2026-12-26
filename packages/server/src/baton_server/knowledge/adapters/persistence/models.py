"""Entity models of the knowledge context's tables (data-model.md, "Knowledge").

One pyfly ``Base`` model per table, column for column, with ``UtcDateTime`` for every ``timestamptz``; the
migrations own the DDL (``ddl-auto: none``), and the repositories of this package map the models to the
domain with pyfly's ``Mapper``.
"""

from __future__ import annotations

import datetime as dt
import uuid

from pyfly.data.relational.sqlalchemy import Base, UtcDateTime
from sqlalchemy import ARRAY, Boolean, Computed, Date, FetchedValue, Integer, PrimaryKeyConstraint, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column


class LessonModel(Base):
    __tablename__ = "lessons"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    human_id: Mapped[str] = mapped_column(Text)
    scope_kind: Mapped[str] = mapped_column(Text)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    initiative_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    title: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    occurrences: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    happened_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    cause_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    fix_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    prevention_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    detection_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    prevention_kind: Mapped[str | None] = mapped_column(Text, nullable=True)
    prevention_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    anchor_files: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=FetchedValue())
    anchor_commands: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=FetchedValue())
    anchor_errors: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=FetchedValue())
    anchor_activities: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=FetchedValue())
    anchor_stack: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=FetchedValue())
    first_seen: Mapped[dt.date] = mapped_column(Date)
    last_seen: Mapped[dt.date] = mapped_column(Date)
    superseded_by_lesson_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    merged_into_lesson_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    author_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    imported: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    recorded_by_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    recorded_trust: Mapped[str] = mapped_column(Text)
    confirmed_by_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    confirmed_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    shared: Mapped[bool | None] = mapped_column(
        Boolean,
        Computed(
            "((recorded_trust = ANY (ARRAY['console'::text, 'device_cli'::text])) OR (confirmed_at IS NOT NULL))",
            persisted=True,
        ),
        nullable=True,
    )
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    recorded_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    """When the lesson was recorded where it began: its creation here, or the devkit record's first day."""
    imported_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    recorded_by_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    recorded_by_device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    recorded_by_device_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    recorded_by_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    recorded_by_lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    recorded_by_service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    recorded_by_on_behalf_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)


class LessonRecallMarkModel(Base):
    __tablename__ = "lesson_recall_marks"
    __table_args__ = (PrimaryKeyConstraint("org_id", "session_id", "lesson_id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    lesson_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    last_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
