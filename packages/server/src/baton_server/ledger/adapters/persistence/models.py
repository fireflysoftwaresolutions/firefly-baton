"""Entity models of the ledger context's tables (data-model.md, "Ledger").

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
from sqlalchemy.dialects.postgresql import JSONB, TSTZRANGE, Range
from sqlalchemy.orm import Mapped, mapped_column


class ResultModel(Base):
    __tablename__ = "results"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    natural_key: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    activity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    step_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    item_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    claim_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    fencing_token: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    details: Mapped[Any] = mapped_column(JSONB)
    superseded_by_result_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    self_approved_single_member: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    recorded_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    device_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    on_behalf_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    trust: Mapped[str | None] = mapped_column(Text, nullable=True)
    commit_sha: Mapped[str | None] = mapped_column(
        Text(collation="C"),
        Computed("CASE WHEN kind = 'commit' THEN details ->> 'sha' END", persisted=True),
        nullable=True,
    )
    file_path: Mapped[str | None] = mapped_column(
        Text(collation="C"),
        Computed("CASE WHEN kind = 'file' THEN details ->> 'path' END", persisted=True),
        nullable=True,
    )
    file_hash: Mapped[str | None] = mapped_column(
        Text(collation="C"),
        Computed("CASE WHEN kind = 'file' THEN details ->> 'content_hash' END", persisted=True),
        nullable=True,
    )
    kind_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    dataset_key: Mapped[str | None] = mapped_column(Text(collation="C"), nullable=True)
    """A dataset version's dataset as jsonb's canonical text (revision 0033), which results_dataset_ix finds."""


class CheckModel(Base):
    __tablename__ = "checks"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    result_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    command_safe: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(Text)
    output_sha256: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    summary_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    ran_by_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    ran_by_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    ran_by_service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    ran_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    ran_by_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    ran_by_device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    ran_by_device_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    ran_by_lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    ran_by_on_behalf_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    ran_by_trust: Mapped[str | None] = mapped_column(Text, nullable=True)
    kind: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    kind_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence: Mapped[Any] = mapped_column(JSONB, server_default=FetchedValue())
    independent: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class ApprovalModel(Base):
    __tablename__ = "approvals"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    target_kind: Mapped[str] = mapped_column(Text)
    target_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    verdict: Mapped[str] = mapped_column(Text)
    covers_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence_check_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), server_default=FetchedValue())
    reason_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    approver_member_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    approver_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    approver_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    self_approved_single_member: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    approver_device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    approver_device_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    approver_lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    approver_service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    approver_on_behalf_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    approver_trust: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_result_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    approver_wrote: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    """The count and the first 20 inputs the approver wrote, by result id and version; null but for an approval of a
    result or a step."""


class TraceEdgeModel(Base):
    __tablename__ = "trace_edges"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    from_type: Mapped[str] = mapped_column(Text)
    from_id: Mapped[str] = mapped_column(Text)
    relation: Mapped[str] = mapped_column(Text)
    to_type: Mapped[str] = mapped_column(Text)
    to_id: Mapped[str] = mapped_column(Text)
    plan_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    entry_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class ActiveIntervalModel(Base):
    __tablename__ = "active_intervals"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    agent_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    item_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    activity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    step_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    period: Mapped[Range[dt.datetime]] = mapped_column(TSTZRANGE)
    last_event_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())


class ActivityRetentionFloorModel(Base):
    """The furthest cutoff an organization's retention of ended sessions and active intervals applied (revision 0086):
    the accounting reads refuse a month that starts before it."""

    __tablename__ = "activity_retention_floors"
    __table_args__ = (PrimaryKeyConstraint("org_id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    cutoff: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    raised_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class FindingModel(Base):
    __tablename__ = "findings"
    __table_args__ = (PrimaryKeyConstraint("org_id", "result_id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    result_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    statement_text_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    confidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    topic: Mapped[str | None] = mapped_column(Text, nullable=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class CitationModel(Base):
    __tablename__ = "citations"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    finding_result_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    ordinal: Mapped[int] = mapped_column(SmallInteger)
    target_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_key: Mapped[str] = mapped_column(Text(collation="C"))
    doi: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_result_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    part: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    client_retrieved_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    etag: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_modified: Mapped[str | None] = mapped_column(Text, nullable=True)
    exact_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    prefix_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    suffix_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    quote_sha256: Mapped[bytes] = mapped_column(LargeBinary)
    archive_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    client_archive_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    latest_outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    latest_check_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    latest_checked_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class CheckCitationOutcomeModel(Base):
    __tablename__ = "check_citation_outcomes"
    __table_args__ = (PrimaryKeyConstraint("org_id", "check_id", "citation_id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    check_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    citation_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    outcome: Mapped[str] = mapped_column(Text)
    observed_sha256: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    http_status: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class PushedCommitModel(Base):
    __tablename__ = "pushed_commits"
    __table_args__ = (PrimaryKeyConstraint("org_id", "source_id", "sha"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    sha: Mapped[str] = mapped_column(Text(collation="C"), primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    branch: Mapped[str] = mapped_column(Text)
    pushed_by: Mapped[Any] = mapped_column(JSONB)
    queued_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
