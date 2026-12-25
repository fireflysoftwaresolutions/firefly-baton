"""Entity models of the execution context's tables (data-model.md, "Execution").

One pyfly ``Base`` model per table, column for column, with ``UtcDateTime`` for every ``timestamptz``; the
migrations own the DDL (``ddl-auto: none``), and the repositories of this package map the models to the
domain with pyfly's ``Mapper``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from pyfly.data.relational.sqlalchemy import Base, UtcDateTime
from sqlalchemy import (
    ARRAY,
    CHAR,
    BigInteger,
    Boolean,
    Computed,
    Date,
    FetchedValue,
    Integer,
    LargeBinary,
    Numeric,
    PrimaryKeyConstraint,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column


class SessionModel(Base):
    __tablename__ = "sessions"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    on_behalf_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    agent_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    source_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    host_kind: Mapped[str] = mapped_column(Text)
    host_session_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    host_detected: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    host_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    hooks_state: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    liveness: Mapped[str] = mapped_column(Text)
    enforcement_cap: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    trust: Mapped[str] = mapped_column(Text)
    branch: Mapped[str | None] = mapped_column(Text, nullable=True)
    state: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    started_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    last_heartbeat_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    last_activity_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    lease_end: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    stale_since: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    turn_started_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    ended_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    end_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    forked_from_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    client_seq_high: Mapped[int] = mapped_column(BigInteger, server_default=FetchedValue())
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    place_source_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    place_part_kind: Mapped[str | None] = mapped_column(Text, nullable=True)
    place_part_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    surface: Mapped[str | None] = mapped_column(Text, nullable=True)
    outage_from: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)


class LaneModel(Base):
    __tablename__ = "lanes"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    label: Mapped[str] = mapped_column(Text)
    agent_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    host_agent_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    step_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    scope_patterns: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=FetchedValue())
    started_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    ended_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class StatusBlockModel(Base):
    __tablename__ = "status_blocks"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    text_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    posted_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class SessionLogLineModel(Base):
    __tablename__ = "session_log_lines"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    branch: Mapped[str | None] = mapped_column(Text, nullable=True)
    outcome_text_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    commits: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=FetchedValue())
    at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    imported: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    place_source_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    place_part_kind: Mapped[str | None] = mapped_column(Text, nullable=True)
    place_part_label: Mapped[str | None] = mapped_column(Text, nullable=True)


class ActivityModel(Base):
    __tablename__ = "activities"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    item_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    step_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    title: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    started_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    paused_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    ended_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    running_since: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)


class ProgressRunModel(Base):
    __tablename__ = "progress_runs"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    owner_member_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    goal_text_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    mode: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    kind_of_work: Mapped[str | None] = mapped_column(Text, nullable=True)
    estimate_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    state: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    started_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    ended_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    end_reason_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    actual_active_minutes: Mapped[Decimal | None] = mapped_column(Numeric(10, 1), nullable=True)
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    playbook_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    playbook_digest: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    item_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    inputs: Mapped[Any] = mapped_column(JSONB, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    plan_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    ended_by_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)


class RunStepModel(Base):
    __tablename__ = "run_steps"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    number: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text)
    kind_of_work: Mapped[str | None] = mapped_column(Text, nullable=True)
    estimate_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    state: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    assignee_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    assignee_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    assignee_lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    scope_patterns: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=FetchedValue())
    evidence: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    skip_reason_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    needs_recheck: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    started_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    closed_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    active_minutes: Mapped[Decimal | None] = mapped_column(Numeric(10, 1), nullable=True)
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    definition_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    instance: Mapped[int | None] = mapped_column(Integer, nullable=True)
    performer: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    optional: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    assignee_team_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    accountable_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    part_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    """The part of the work an instance of a many-instance step works on (D761); null for one instance."""
    first_closed_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    """When it first closed (0084); null for a step closed only before, whose ``closed_at`` is that close."""


class RunStepRoleModel(Base):
    """The consulted and the informed of a step (R28.11), as ``work_item_roles`` of an item."""

    __tablename__ = "run_step_roles"
    __table_args__ = (PrimaryKeyConstraint("org_id", "step_id", "role", "holder_id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    step_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    role: Mapped[str] = mapped_column(Text, primary_key=True)
    member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    team_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    holder_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, Computed("coalesce(member_id, team_id, agent_id)", persisted=True), primary_key=True
    )
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    created_by_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class StepDependencyModel(Base):
    __tablename__ = "step_dependencies"
    __table_args__ = (PrimaryKeyConstraint("org_id", "step_id", "depends_on"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    step_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    depends_on: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class DecisionModel(Base):
    __tablename__ = "decisions"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    question_text_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    options: Mapped[Any] = mapped_column(JSONB)
    recommended: Mapped[str] = mapped_column(CHAR(1))
    mode: Mapped[str] = mapped_column(Text)
    addressee_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    approves_step_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), server_default=FetchedValue())
    state: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    chosen: Mapped[str | None] = mapped_column(CHAR(1), nullable=True)
    automatic: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    decided_by_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    decided_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    asked_by_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    asked_by_lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    due_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    """By when the decision is needed; null for one with no deadline."""
    initiative_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    """The initiative the decision was asked in, with no run and no project; null for any other decision."""


class RunMessageModel(Base):
    __tablename__ = "run_messages"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    kind: Mapped[str] = mapped_column(Text)
    from_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    from_lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    from_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    to_lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    to_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    in_reply_to: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    text_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    acknowledged_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class ClientEventModel(Base):
    __tablename__ = "client_events"
    __table_args__ = (PrimaryKeyConstraint("org_id", "session_id", "client_seq"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    client_seq: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    received_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    replayed: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())


class ReplayCountModel(Base):
    """The events a device replayed on a UTC day of database time (revision 0088)."""

    __tablename__ = "replay_counts"
    __table_args__ = (PrimaryKeyConstraint("org_id", "day", "device_id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    device_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    day: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    events: Mapped[int] = mapped_column(Integer)


class RunStepCheckpointModel(Base):
    __tablename__ = "run_step_checkpoints"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    step_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    activity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    cause: Mapped[str] = mapped_column(Text)
    note_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    result_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), server_default=FetchedValue())
    claim_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), server_default=FetchedValue())
    session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    recorded_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class WatchClientEventModel(Base):
    """baton watch idempotency by device and client_seq (ADR 0039)."""

    __tablename__ = "watch_client_events"
    __table_args__ = (PrimaryKeyConstraint("org_id", "device_id", "client_seq"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    device_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    client_seq: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    received_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
