"""Entity models of the coordination context's tables (data-model.md, "Coordination").

One pyfly ``Base`` model per table, column for column, with ``UtcDateTime`` for every ``timestamptz``; the
migrations own the DDL (``ddl-auto: none``), and the repositories of this package map the models to the
domain with pyfly's ``Mapper``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from pyfly.data.relational.sqlalchemy import Base, UtcDateTime
from sqlalchemy import BigInteger, Boolean, FetchedValue, Integer, PrimaryKeyConstraint, SmallInteger, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column


class ClaimModel(Base):
    __tablename__ = "claims"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    scope: Mapped[str] = mapped_column(Text)
    scope_key: Mapped[int] = mapped_column(BigInteger)
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    lease_class: Mapped[str] = mapped_column(Text)
    holder_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    holder_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    holder_service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    holder_lane_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    mode: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)
    source_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    branch_scope: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    branch_key: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    doc_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    named_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    item_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    activity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    reason_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    auto: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    created_via: Mapped[str] = mapped_column(Text)
    fencing_token: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    requested_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    queued_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    wait_until: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    granted_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    hold_until: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    lease_end: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    linked_branch: Mapped[str | None] = mapped_column(Text, nullable=True)
    carried_by_handoff_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    ended_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    ended_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    predecessor_claim_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    successor_claim_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    parked_from_handoff_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    enforcement: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    part_scheme: Mapped[str | None] = mapped_column(Text, nullable=True)
    part_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    part_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    dataset_namespace: Mapped[str | None] = mapped_column(Text, nullable=True)
    dataset_name: Mapped[str | None] = mapped_column(Text(collation="C"), nullable=True)
    partition: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    # added by later revisions, which PostgreSQL appends after the columns above (0081, 0083)
    last_renewed_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    doc_display_uri: Mapped[str | None] = mapped_column(Text, nullable=True)


class ClaimPatternModel(Base):
    __tablename__ = "claim_patterns"
    __table_args__ = (PrimaryKeyConstraint("org_id", "claim_id", "ord"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    claim_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    ord: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    pattern: Mapped[str] = mapped_column(Text)
    pattern_key: Mapped[str] = mapped_column(Text)
    prefix_key: Mapped[str] = mapped_column(Text)
    is_literal: Mapped[bool] = mapped_column(Boolean)
    exempt_exact: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    live: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
