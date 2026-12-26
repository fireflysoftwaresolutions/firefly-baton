"""Entity models of the portfolio context's tables (data-model.md, "Portfolio").

One pyfly ``Base`` model per table, column for column, with ``UtcDateTime`` for every ``timestamptz``; the
migrations own the DDL (``ddl-auto: none``), and the repositories of this package map the models to the
domain with pyfly's ``Mapper``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from pyfly.data.relational.sqlalchemy import Base, UtcDateTime
from sqlalchemy import ARRAY, Boolean, Date, FetchedValue, Integer, PrimaryKeyConstraint, Text, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, column_property, mapped_column

from baton_server.shared.persistence.types import TextRange


class SourceModel(Base):
    __tablename__ = "sources"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    normalized_url: Mapped[str] = mapped_column(Text)
    display_url: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    provider: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    path_case: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    base_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    base_source_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    corpus_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class ProjectModel(Base):
    __tablename__ = "projects"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    key: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    team_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    visibility: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    status: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    priority: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    milestone: Mapped[str | None] = mapped_column(Text, nullable=True)
    due_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=FetchedValue())
    stack: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=FetchedValue())
    commands: Mapped[Any] = mapped_column(JSONB, server_default=FetchedValue())
    remote_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    default_branch: Mapped[str | None] = mapped_column(Text, nullable=True)
    imported: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    archived_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    time_zone: Mapped[str | None] = mapped_column(Text, nullable=True)
    default_item_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    open_to_take_default: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    archived_from_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    archived_reason_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    archived_by_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    archived_by_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    archived_by_device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    archived_by_device_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    archived_by_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    archived_by_lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    archived_by_service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    archived_by_on_behalf_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    archived_by_trust: Mapped[str | None] = mapped_column(Text, nullable=True)


class SourceBindingModel(Base):
    __tablename__ = "source_bindings"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    path_prefix: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    prefix_range: Mapped[Any] = mapped_column(TextRange())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    unbound_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class ProjectGrantModel(Base):
    __tablename__ = "project_grants"
    __table_args__ = (PrimaryKeyConstraint("org_id", "project_id", "member_id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    member_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    role: Mapped[str] = mapped_column(Text)
    granted_by: Mapped[uuid.UUID] = mapped_column(Uuid)
    granted_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    reason_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)


class NoteSectionModel(Base):
    __tablename__ = "note_sections"
    __table_args__ = (PrimaryKeyConstraint("org_id", "project_id", "section"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    section: Mapped[str] = mapped_column(Text, primary_key=True)
    text_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    updated_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    updated_by_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_by_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_by_device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_by_device_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_by_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_by_lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_by_service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_by_on_behalf_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_by_trust: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    reason_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)


class InitiativeModel(Base):
    __tablename__ = "initiatives"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    slug: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    goal_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    scope_in_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    scope_out_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    current_state_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    imported: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class InitiativeProjectModel(Base):
    __tablename__ = "initiative_projects"
    __table_args__ = (PrimaryKeyConstraint("org_id", "initiative_id", "project_id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    initiative_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    workstream_owner_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    workstream_state: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    next_step_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    joined_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    left_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class InitiativeContractModel(Base):
    __tablename__ = "initiative_contracts"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    initiative_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    kind: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    version_label: Mapped[str] = mapped_column(Text)
    owner_project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    description_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class InitiativeRiskModel(Base):
    __tablename__ = "initiative_risks"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    initiative_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    title: Mapped[str] = mapped_column(Text)
    likelihood: Mapped[str] = mapped_column(Text)
    impact: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    mitigation_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class PolicyModel(Base):
    __tablename__ = "policies"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    version: Mapped[int] = mapped_column(Integer)
    document: Mapped[Any] = mapped_column(JSONB)
    reason_text_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    created_by_member_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    created_by_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_by_device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_by_device_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_by_lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_by_service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_by_on_behalf_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_by_trust: Mapped[str | None] = mapped_column(Text, nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class DeliveryPolicyModel(Base):
    __tablename__ = "delivery_policies"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    initiative_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    version: Mapped[int] = mapped_column(Integer)
    document: Mapped[Any] = mapped_column(JSONB)
    reason_text_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    imported: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class InitiativeSectionModel(Base):
    __tablename__ = "initiative_sections"
    __table_args__ = (PrimaryKeyConstraint("org_id", "initiative_id", "section"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    initiative_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    section: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    text_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    updated_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    updated_by_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_by_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_by_device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_by_device_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_by_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_by_lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_by_service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_by_on_behalf_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_by_trust: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class DocumentAliasModel(Base):
    __tablename__ = "document_aliases"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    uri_key: Mapped[str] = mapped_column(Text(collation="C"))
    provider_id: Mapped[str] = mapped_column(Text)
    reported_by_member_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    reported_by_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    reported_by_device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    reported_by_device_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    reported_by_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    reported_by_lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    reported_by_service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    reported_by_on_behalf_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    reported_by_trust: Mapped[str | None] = mapped_column(Text, nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class CorpusEntryModel(Base):
    __tablename__ = "corpus_entries"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    title: Mapped[str] = mapped_column(Text)
    client_retrieved_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    added_in_version: Mapped[int] = mapped_column(Integer)
    removed_in_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    added_by_member_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    added_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    added_by_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    added_by_device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    added_by_device_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    added_by_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    added_by_lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    added_by_service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    added_by_on_behalf_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    added_by_trust: Mapped[str | None] = mapped_column(Text, nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class MilestoneModel(Base):
    __tablename__ = "milestones"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    name: Mapped[str] = mapped_column(Text)
    due_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    description_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    state: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    closed_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())

    # The list's sort key (due date, none last), never stored: what a page's cursor carries.
    due_key: Mapped[dt.date] = column_property(func.coalesce(due_date, dt.date(9999, 12, 31)))
