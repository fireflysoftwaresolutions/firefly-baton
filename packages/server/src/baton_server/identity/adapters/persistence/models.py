"""Entity models of the identity context's tables (data-model.md, "Identity and access").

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
    Date,
    FetchedValue,
    Integer,
    LargeBinary,
    PrimaryKeyConstraint,
    SmallInteger,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column


class OrganizationModel(Base):
    __tablename__ = "organizations"
    __table_args__ = (PrimaryKeyConstraint("id"), {"schema": "baton"})

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    slug: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    default_team_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    retention_months: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    legal_hold: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    legal_hold_reason_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    stale_end_minutes: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    idle_after_minutes: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    member_auto_join_group: Mapped[str | None] = mapped_column(Text, nullable=True)
    surface_claude_connectors: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    surface_chatgpt_app: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    surface_api_tokens: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    privacy_notice: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    pseudonym_counter: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    time_zone: Mapped[str | None] = mapped_column(Text, nullable=True)
    take_requests_per_person: Mapped[int] = mapped_column(SmallInteger, server_default=FetchedValue())
    take_requests_per_agent: Mapped[int] = mapped_column(SmallInteger, server_default=FetchedValue())
    distribution_units: Mapped[int] = mapped_column(SmallInteger, server_default=FetchedValue())


class TeamModel(Base):
    __tablename__ = "teams"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    archived_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class MemberModel(Base):
    __tablename__ = "members"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    org_role: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    display_name: Mapped[str] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text, nullable=True)
    oidc_issuer: Mapped[str | None] = mapped_column(Text, nullable=True)
    oidc_subject: Mapped[str | None] = mapped_column(Text, nullable=True)
    subject_hash: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    placeholder_identity: Mapped[str | None] = mapped_column(Text, nullable=True)
    merged_into_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    time_zone: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    pseudonym_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    deactivated_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    erased_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    capacity: Mapped[int] = mapped_column(SmallInteger, server_default=FetchedValue())


class TeamMemberModel(Base):
    __tablename__ = "team_members"
    __table_args__ = (PrimaryKeyConstraint("org_id", "team_id", "member_id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    team_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    member_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    role: Mapped[str] = mapped_column(Text)
    added_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class InvitationModel(Base):
    __tablename__ = "invitations"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    email: Mapped[str | None] = mapped_column(Text, nullable=True)
    oidc_issuer: Mapped[str | None] = mapped_column(Text, nullable=True)
    oidc_subject: Mapped[str | None] = mapped_column(Text, nullable=True)
    org_role: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    team_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    team_role: Mapped[str | None] = mapped_column(Text, nullable=True)
    invited_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    expires_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    accepted_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class ServiceAccountModel(Base):
    __tablename__ = "service_accounts"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class AgentModel(Base):
    __tablename__ = "agents"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    host_kind: Mapped[str] = mapped_column(Text)
    label: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    surfaces: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    capacity: Mapped[int] = mapped_column(SmallInteger, server_default=FetchedValue())


class RunnerEnvironmentModel(Base):
    __tablename__ = "runner_environments"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    platform: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    issuer: Mapped[str] = mapped_column(Text)
    audience: Mapped[str] = mapped_column(Text)
    jwks_uri: Mapped[str] = mapped_column(Text)
    environment_claim: Mapped[str] = mapped_column(Text)
    environment_value: Mapped[str] = mapped_column(Text)
    member_claim: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())
    created_by_member_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())


class RunnerMemberSubjectModel(Base):
    __tablename__ = "runner_member_subjects"
    __table_args__ = (PrimaryKeyConstraint("org_id", "environment_id", "subject"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    environment_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    subject: Mapped[str] = mapped_column(Text, primary_key=True)
    member_id: Mapped[uuid.UUID] = mapped_column(Uuid)


class RunnerTokenUseModel(Base):
    __tablename__ = "runner_token_uses"
    __table_args__ = (PrimaryKeyConstraint("org_id", "environment_id", "jti_hash"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    environment_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    jti_hash: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    used_until: Mapped[dt.datetime] = mapped_column(UtcDateTime())


class DeviceModel(Base):
    __tablename__ = "devices"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    kind: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    platform: Mapped[str | None] = mapped_column(Text, nullable=True)
    os_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    install_id_hash: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    mcp_client_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    connector_auth: Mapped[str | None] = mapped_column(Text, nullable=True)
    connector_host: Mapped[str | None] = mapped_column(Text, nullable=True)
    runner_platform: Mapped[str | None] = mapped_column(Text, nullable=True)
    runner_environment_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    public_key_jwk: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    status: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    last_seen_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    revoked_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    revoked_reason_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    version: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class ConnectorRevocationModel(Base):
    __tablename__ = "connector_revocations"
    __table_args__ = (PrimaryKeyConstraint("org_id", "member_id", "mcp_client_id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    member_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    mcp_client_id: Mapped[str] = mapped_column(Text, primary_key=True)
    not_before: Mapped[dt.datetime] = mapped_column(UtcDateTime())


class DelegationModel(Base):
    __tablename__ = "delegations"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    member_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    service_account_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text))
    project_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid))
    expires_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    revoked_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class TokenModel(Base):
    __tablename__ = "tokens"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary)
    subject_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    subject_service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    actor_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    actor_service_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    actor_chain: Mapped[Any] = mapped_column(JSONB, server_default=FetchedValue())
    device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    delegation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text))
    project_ids: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(Uuid), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    expires_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    sliding_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_used_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    rotated_from_token_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    successor_token_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    family_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    grace_until: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    revoked_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    compromised_from: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    cnf_jkt: Mapped[str | None] = mapped_column(Text, nullable=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class DeviceAuthorizationModel(Base):
    __tablename__ = "device_authorizations"
    __table_args__ = (PrimaryKeyConstraint("id"), {"schema": "baton"})

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    device_code_hash: Mapped[bytes] = mapped_column(LargeBinary)
    user_code: Mapped[str] = mapped_column(Text)
    client_id: Mapped[str] = mapped_column(Text)
    requested_name: Mapped[str] = mapped_column(Text)
    platform: Mapped[str] = mapped_column(Text)
    os_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    install_id_hash: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    purpose: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    organization_slug: Mapped[str | None] = mapped_column(Text, nullable=True)
    ip_country: Mapped[str | None] = mapped_column(Text, nullable=True)
    ip_network: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    failed_approvals: Mapped[int] = mapped_column(SmallInteger, server_default=FetchedValue())
    poll_interval_s: Mapped[int] = mapped_column(SmallInteger, server_default=FetchedValue())
    last_polled_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    approved_org_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    approved_member_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    expires_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    used_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)


class ConsoleLoginAttemptModel(Base):
    __tablename__ = "console_login_attempts"
    __table_args__ = (PrimaryKeyConstraint("state_hash"), {"schema": "baton"})

    state_hash: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    nonce: Mapped[str] = mapped_column(Text)
    code_verifier: Mapped[str] = mapped_column(Text)
    return_to: Mapped[str | None] = mapped_column(Text, nullable=True)
    max_age_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    organization_slug: Mapped[str | None] = mapped_column(Text, nullable=True)


class ConsolePendingSignInModel(Base):
    """A sign-in with its identity and no organization yet (D160): no tenant policy, like the attempts."""

    __tablename__ = "console_pending_sign_ins"
    __table_args__ = (PrimaryKeyConstraint("id_hash"), {"schema": "baton"})

    id_hash: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    oidc_issuer: Mapped[str] = mapped_column(Text)
    oidc_subject: Mapped[str] = mapped_column(Text)
    auth_time: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    return_to: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    expires_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    email: Mapped[str | None] = mapped_column(Text, nullable=True)


class ConsoleSessionModel(Base):
    __tablename__ = "console_sessions"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    session_hash: Mapped[bytes] = mapped_column(LargeBinary)
    csrf_hash: Mapped[bytes] = mapped_column(LargeBinary)
    member_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    baton_session_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    last_seen_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    expires_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    idle_expires_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    auth_time: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    ended_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)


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
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class AgentCapabilityModel(Base):
    __tablename__ = "agent_capabilities"
    __table_args__ = (PrimaryKeyConstraint("org_id", "agent_id", "capability"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    agent_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    capability: Mapped[str] = mapped_column(Text, primary_key=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class MemberCapabilityModel(Base):
    __tablename__ = "member_capabilities"
    __table_args__ = (PrimaryKeyConstraint("org_id", "member_id", "capability"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    member_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    capability: Mapped[str] = mapped_column(Text, primary_key=True)
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class MemberAwayPeriodModel(Base):
    __tablename__ = "member_away_periods"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    member_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    starts_on: Mapped[dt.date] = mapped_column(Date)
    ends_on: Mapped[dt.date] = mapped_column(Date)
    note_text_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    sys_from_txn: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=FetchedValue())
    sys_from_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())


class PersonConfirmationModel(Base):
    """A device token's person-only write waiting for its person's approval (ADR 0047, D169): not tracked."""

    __tablename__ = "person_confirmations"
    __table_args__ = (PrimaryKeyConstraint("org_id", "id"), {"schema": "baton"})

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    member_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    device_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    operation: Mapped[str] = mapped_column(Text)
    method: Mapped[str] = mapped_column(Text)
    path: Mapped[str] = mapped_column(Text)
    query_sha256: Mapped[bytes] = mapped_column(LargeBinary)
    body_sha256: Mapped[bytes] = mapped_column(LargeBinary)
    summary_text_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    state: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime(), server_default=FetchedValue())
    expires_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    decided_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    used_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime(), nullable=True)
