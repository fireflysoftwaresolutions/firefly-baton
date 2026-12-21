"""Entity models of the work context's tables (data-model.md, "Work").

One pyfly ``Base`` model per table, column for column, with ``UtcDateTime`` for every ``timestamptz``; the
migrations own the DDL (``ddl-auto: none``), and the repositories of this package map the models to the
domain with pyfly's ``Mapper``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from pyfly.data.relational.sqlalchemy import Base, UtcDateTime
from sqlalchemy import (
    ARRAY,
    Boolean,
    Computed,
    Date,
    FetchedValue,
    Integer,
    LargeBinary,
    PrimaryKeyConstraint,
    SmallInteger,
    Text,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, column_property, mapped_column


class WorkItemModel(Base):
    __tablename__ = "work_items"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    human_id: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    initiative_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    title: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)
    bucket: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    priority: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    assignee_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    assignee_team_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    assignee_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    due_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    description: Mapped[Any] = mapped_column(JSONB, server_default=FetchedValue())
    criteria: Mapped[Any] = mapped_column(JSONB, server_default=FetchedValue())
    estimate_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    depth: Mapped[int] = mapped_column(SmallInteger, server_default=FetchedValue())
    linked_branch: Mapped[str | None] = mapped_column(Text, nullable=True)
    external_refs: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=FetchedValue())
    links: Mapped[Any] = mapped_column(JSONB, server_default=FetchedValue())
    blocked_reason_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    closed_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    created_by_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    imported: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    closed_by_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)

    priority_rank: Mapped[int] = mapped_column(
        SmallInteger, Computed("CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END", persisted=True)
    )
    """The list's priority key, stored so work_items_rank_ix orders by it: 0 high, 1 normal, 2 low."""

    # A sort key the due order uses (x-baton-sort), never stored: items without a due date last.
    due_key: Mapped[dt.date] = column_property(func.coalesce(due_date, dt.date(9999, 12, 31)))
    template_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    fields: Mapped[Any] = mapped_column(JSONB, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    plan_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    milestone_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    accountable_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    capability: Mapped[str | None] = mapped_column(Text, nullable=True)
    board_rank: Mapped[str | None] = mapped_column(Text(collation="C"), server_default=FetchedValue(), nullable=True)
    """The shared order of the board (D150); a new item's default sorts after every other (revision 0030)."""
    lock_renewed_by: Mapped[str | None] = mapped_column(Text, nullable=True)


class WorkItemDependencyModel(Base):
    __tablename__ = "work_item_dependencies"
    __table_args__ = (PrimaryKeyConstraint("org_id", "blocker_id", "blocked_id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    blocker_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    blocked_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    created_by_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class LabelModel(Base):
    __tablename__ = "labels"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    color: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())

    # The key the list orders by and the unique index compares (labels_name_uq on lower(name)), never stored.
    name_key: Mapped[str] = column_property(func.lower(name))
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class WorkItemLabelModel(Base):
    __tablename__ = "work_item_labels"
    __table_args__ = (PrimaryKeyConstraint("org_id", "item_id", "label_id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    item_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    label_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class CommentModel(Base):
    __tablename__ = "comments"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    item_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    author_member_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    text_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    edited_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    deleted_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    device_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    on_behalf_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    trust: Mapped[str | None] = mapped_column(Text, nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class WatcherModel(Base):
    __tablename__ = "watchers"
    __table_args__ = (PrimaryKeyConstraint("org_id", "item_id", "member_id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    item_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    member_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class WorkItemRoleModel(Base):
    """The consulted and the informed of an item (R54.2): one holder each, a person, a team or an agent."""

    __tablename__ = "work_item_roles"
    __table_args__ = (PrimaryKeyConstraint("org_id", "item_id", "role", "holder_id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    item_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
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


class BoardWipLimitModel(Base):
    """A board's WIP limit for one column (R57.6, D140): the board is a project, a plan or a team."""

    __tablename__ = "board_wip_limits"
    __table_args__ = (PrimaryKeyConstraint("org_id", "scope_id", "state"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    plan_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    team_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    scope_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, Computed("coalesce(project_id, plan_id, team_id)", persisted=True), primary_key=True
    )
    state: Mapped[str] = mapped_column(Text, primary_key=True)
    column_limit: Mapped[int] = mapped_column(SmallInteger)
    lane_limit: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class PlanModel(Base):
    __tablename__ = "plans"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    human_id: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    initiative_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    title: Mapped[str] = mapped_column(Text)
    path_hint: Mapped[str | None] = mapped_column(Text, nullable=True)
    state: Mapped[str | None] = mapped_column(Text, nullable=True)
    current_version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    body_sha256: Mapped[bytes] = mapped_column(LargeBinary)
    approved_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    approved_by_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    approved_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    superseded_by_plan_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    imported: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    updated_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    owner_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    open_to_take: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    default_accountable_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    milestone_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    settings_version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    body_drift_detected_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    body_drift_sha256: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)


class PlanRevisionModel(Base):
    __tablename__ = "plan_revisions"
    __table_args__ = (PrimaryKeyConstraint("org_id", "plan_id", "version"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    plan_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    body_text_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    body_sha256: Mapped[bytes] = mapped_column(LargeBinary)
    body_changed: Mapped[bool] = mapped_column(Boolean)
    reason_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    approval_covered_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    device_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    on_behalf_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    trust: Mapped[str | None] = mapped_column(Text, nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class PlanAnchorModel(Base):
    __tablename__ = "plan_anchors"
    __table_args__ = (PrimaryKeyConstraint("org_id", "plan_id", "anchor"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    plan_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    anchor: Mapped[str] = mapped_column(Text, primary_key=True)
    heading: Mapped[str | None] = mapped_column(Text, nullable=True)
    first_version: Mapped[int] = mapped_column(Integer)
    last_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
