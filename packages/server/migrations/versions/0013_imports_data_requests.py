# ruff: noqa: E501
# The DDL is the text of docs/architecture/data-model.md, kept line for line.
"""Imports and data requests: devkit imports, the records they applied, and export and erasure requests.

Phase: expand. import_records names its targets and imports for attribution only, so those columns have no
foreign key.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-21
"""

from baton_ddl import app_grants, execute, foreign_keys, forward_only, tenant_tables

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

TABLES = r"""
CREATE TABLE imports (
  org_id        uuid NOT NULL,
  id            uuid NOT NULL,
  source_system text NOT NULL CHECK (source_system IN ('devkit')),
  source_ref    text NOT NULL CHECK (char_length(source_ref) <= 300),   -- repository fingerprint, never a local path
  source_commit text CHECK (source_commit ~ '^[0-9a-f]{40}$'),
  dry_run       boolean NOT NULL,
  state         text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'completed', 'failed', 'abandoned')),
  identity_map  jsonb NOT NULL DEFAULT '{}'::jsonb,   -- {"user@machine": {"member": "...", "device": "..."}}
  report        jsonb NOT NULL DEFAULT '{}'::jsonb,
  started_by_member_id uuid NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  completed_at  timestamptz,
  PRIMARY KEY (org_id, id)
);

CREATE TABLE import_records (
  org_id         uuid NOT NULL,
  source_system  text NOT NULL,
  source_id      text NOT NULL CHECK (char_length(source_id) <= 300),
  source_version integer NOT NULL,
  record_kind    text NOT NULL CHECK (record_kind IN ('project', 'note', 'initiative', 'item', 'plan', 'session_line', 'lesson', 'delivery_policy', 'audit_record', 'operation')),
  target_id      uuid NOT NULL,
  import_id      uuid NOT NULL,
  content_sha256 bytea NOT NULL CHECK (octet_length(content_sha256) = 32),
  applied_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, source_system, source_id, source_version)
);

CREATE TABLE data_requests (
  org_id        uuid NOT NULL,
  id            uuid NOT NULL,
  kind          text NOT NULL CHECK (kind IN ('export', 'erasure')),
  member_id     uuid NOT NULL,
  requested_by_member_id uuid NOT NULL,
  state         text NOT NULL DEFAULT 'requested' CHECK (state IN ('requested', 'approved', 'running', 'completed', 'refused')),
  approved_by_member_id uuid,
  due_at        timestamptz NOT NULL,
  completed_at  timestamptz,
  artifact_ref_hash bytea CHECK (artifact_ref_hash IS NULL OR octet_length(artifact_ref_hash) = 32),
                                               -- export: SHA-256 of a 256-bit one-time download reference from
                                               -- createDataRequestLink; single use, cleared by the download
  download_until timestamptz,                  -- export: completed_at + 24 hours; cleared by the download (D55)
  downloaded_at  timestamptz,
  refusal_text_id uuid,
  created_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, member_id) REFERENCES members (org_id, id)
);
"""

TENANT_TABLES = ("imports", "import_records", "data_requests")


def upgrade() -> None:
    execute(TABLES)
    execute(
        tenant_tables(TENANT_TABLES)
        + app_grants(TENANT_TABLES)
        + foreign_keys("imports", [("started_by_member_id", "members")])
        + foreign_keys(
            "data_requests",
            [
                ("requested_by_member_id", "members"),
                ("approved_by_member_id", "members"),
                ("refusal_text_id", "texts"),
            ],
        )
    )


def downgrade() -> None:
    forward_only()
