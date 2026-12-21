# ruff: noqa: E501
# The DDL is the text of docs/architecture/data-model.md, "Person confirmations", kept line for line.
"""Person confirmations: a device token's person-only write waits for its person's approval in the console (ADR 0047,
D169).

Phase: expand; nothing to contract. ``person_confirmations`` is identity's tenant table with the tenant policy; it is
not tracked (a confirmation lives 5 minutes and serves one request), so it has no history table. At most 5 pending
and unexpired per member, counted under the member row's lock; the confirmed write takes the row ``FOR UPDATE``,
checks it (the request's path, the digest of its sorted query string and the digest of its body, so an approval of one
target never applies to another) and marks it used in its own transaction. The hourly cleanup removes rows a day after they expired
(``person_confirmations_age_ix``); the summary is a text of the member, erased with the member's texts.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-21
"""

from baton_ddl import app_grants, execute, forward_only, tenant_tables

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None

TABLE = r"""
CREATE TABLE baton.person_confirmations (
  org_id          uuid NOT NULL,
  id              uuid NOT NULL,                       -- pcf_
  member_id       uuid NOT NULL,
  device_id       uuid NOT NULL,                       -- the device that asked; only its device token reads, retries or
                                                       -- declines it (bound to the device, so a token rotation keeps it)
  operation       text NOT NULL CHECK (operation ~ '^[a-z][A-Za-z]{2,60}$'),            -- the operationId
  method          text NOT NULL CHECK (method IN ('POST', 'PUT', 'PATCH', 'DELETE')),
  path            text NOT NULL CHECK (char_length(path) <= 500),                       -- the request path, no query
  query_sha256    bytea NOT NULL CHECK (octet_length(query_sha256) = 32),               -- SHA-256 of the query string,
                                                       -- parameters sorted by name then value; empty string when none
  body_sha256     bytea NOT NULL CHECK (octet_length(body_sha256) = 32),                -- SHA-256 of the RFC 8785 body
  summary_text_id uuid NOT NULL,                       -- baton's fixed words; erased with the member's texts
  state           text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'approved', 'declined', 'used')),
  created_at      timestamptz NOT NULL DEFAULT now(),
  expires_at      timestamptz NOT NULL,                -- created_at + 5 minutes; expired = expires_at <= now() and not used
  decided_at      timestamptz,
  used_at         timestamptz,
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, member_id) REFERENCES baton.members (org_id, id) ON DELETE CASCADE,
  FOREIGN KEY (org_id, device_id) REFERENCES baton.devices (org_id, id),
  FOREIGN KEY (org_id, summary_text_id) REFERENCES baton.texts (org_id, id),
  CHECK ((state = 'pending') = (decided_at IS NULL)),
  CHECK ((state = 'used') = (used_at IS NOT NULL))
);
CREATE INDEX person_confirmations_pending_ix ON baton.person_confirmations (org_id, member_id, created_at)
  WHERE state = 'pending';
CREATE INDEX person_confirmations_age_ix ON baton.person_confirmations (expires_at);
-- at most 5 pending and unexpired per member, counted under the member row's lock (else 429 rate-limited); the
-- confirmed write takes its row FOR UPDATE, checks member, device, operation, method, path, query and body digests and
-- expires_at > now(), and sets state 'used' in its own transaction
"""


def upgrade() -> None:
    execute(TABLE + tenant_tables(["person_confirmations"]) + app_grants(["person_confirmations"]))


def downgrade() -> None:
    forward_only()
