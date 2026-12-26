# ruff: noqa: E501
# The DDL is the text of docs/architecture/data-model.md, kept line for line.
"""Live events, session notices and idempotency keys.

Phase: expand. idempotency_keys.principal_id names a token or a console session, so it has no foreign key.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-21
"""

from baton_ddl import app_grants, execute, foreign_keys, forward_only, tenant_tables

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

TABLES = r"""
CREATE TABLE live_events (
  id          bigint PRIMARY KEY,                -- nextval('live_event_seq') under the live lock
  org_id      uuid NOT NULL,
  project_id  uuid,
  audience    text NOT NULL CHECK (audience ~ '^(project|member|admins|org):'),   -- project:<uuid>, member:<uuid>, admins:, org:
  type        text NOT NULL,                     -- CloudEvents type without the io.firefly.baton. prefix
  event       jsonb NOT NULL CHECK (pg_column_size(event) <= 16384),
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX live_events_org_ix ON live_events (org_id, id);
CREATE INDEX live_events_age_ix ON live_events (created_at);
-- RLS on org_id; rows older than 2 hours deleted every minute.
-- The live lock is pg_advisory_xact_lock(hashtextextended('baton:live', 0)), one global key (ADR 0007).

CREATE TABLE session_notices (
  org_id       uuid NOT NULL,
  id           uuid NOT NULL,
  session_id   uuid NOT NULL,
  kind         text NOT NULL CHECK (kind IN ('granted_from_queue', 'claim_lost', 'broken', 'lease_warning', 'max_hold_warning', 'handoff', 'request', 'decision', 'lesson', 'conflict_after_outage', 'policy_changed', 'message')),
  payload      jsonb NOT NULL,                   -- ids only; the text is rendered at delivery
  created_at   timestamptz NOT NULL DEFAULT now(),
  delivered_at timestamptz,
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, session_id) REFERENCES sessions (org_id, id) ON DELETE CASCADE
);
CREATE INDEX session_notices_pending_ix ON session_notices (org_id, session_id, created_at) WHERE delivered_at IS NULL;
CREATE INDEX session_notices_age_ix ON session_notices (created_at);      -- 7-day cleanup

CREATE TABLE idempotency_keys (
  org_id         uuid NOT NULL,
  principal_id   uuid NOT NULL,                  -- token id, or console session id
  key            text NOT NULL CHECK (char_length(key) BETWEEN 1 AND 200 AND key ~ '^[\x21-\x7e]+$'),
  method         text NOT NULL,
  route          text NOT NULL,                  -- the route template, not the concrete path
  body_sha256    bytea NOT NULL CHECK (octet_length(body_sha256) = 32),
  status_code    smallint,
  response_body  jsonb,
  response_headers jsonb,
  created_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, principal_id, key)
);
CREATE INDEX idempotency_keys_age_ix ON idempotency_keys (created_at);
"""

TENANT_TABLES = ("live_events", "session_notices", "idempotency_keys")


def upgrade() -> None:
    execute(TABLES)
    execute(
        tenant_tables(TENANT_TABLES)
        + app_grants(TENANT_TABLES)
        + foreign_keys("live_events", [("project_id", "projects")])
    )


def downgrade() -> None:
    forward_only()
