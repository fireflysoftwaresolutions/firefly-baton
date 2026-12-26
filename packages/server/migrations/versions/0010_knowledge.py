# ruff: noqa: E501
# The DDL is the text of docs/architecture/data-model.md, kept line for line.
"""Knowledge: lessons and their recall marks.

Phase: expand.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-21
"""

from baton_ddl import app_grants, execute, foreign_keys, forward_only, tenant_tables

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

TABLES = r"""
CREATE TABLE lessons (
  org_id            uuid NOT NULL,
  id                uuid NOT NULL,
  human_id          text NOT NULL CHECK (human_id ~ '^L-[0-9a-z]{11,13}$'),
  scope_kind        text NOT NULL CHECK (scope_kind IN ('global', 'project', 'initiative')),
  project_id        uuid,
  initiative_id     uuid,
  title             text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
  kind              text NOT NULL CHECK (char_length(kind) <= 40),          -- mistake, pitfall, practice, ...
  severity          text NOT NULL CHECK (severity IN ('low', 'medium', 'high', 'critical')),
  status            text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'dormant', 'prevented', 'retired')),
  occurrences       integer NOT NULL DEFAULT 1 CHECK (occurrences >= 1),
  happened_text_id  uuid, cause_text_id uuid, fix_text_id uuid, prevention_text_id uuid, detection_text_id uuid,
  prevention_kind   text CHECK (char_length(prevention_kind) <= 40),
  prevention_ref    text CHECK (char_length(prevention_ref) <= 300),
  anchor_files      text[] NOT NULL DEFAULT '{}',   -- patterns in the claim language
  anchor_commands   text[] NOT NULL DEFAULT '{}',
  anchor_errors     text[] NOT NULL DEFAULT '{}',
  anchor_activities text[] NOT NULL DEFAULT '{}',
  anchor_stack      text[] NOT NULL DEFAULT '{}',
  first_seen        date NOT NULL,
  last_seen         date NOT NULL,
  superseded_by_lesson_id uuid,
  merged_into_lesson_id   uuid,
  author_label      text CHECK (char_length(author_label) <= 200),
  imported          boolean NOT NULL DEFAULT false,
  recorded_by_member_id  uuid,                    -- null for imported lessons
  recorded_trust    text NOT NULL CHECK (recorded_trust IN ('system', 'device_hook', 'git_hook', 'device_cli', 'console',
                      'mcp_device', 'mcp_connector', 'cloud_runner', 'cloud_reported', 'service', 'replayed', 'imported')),
  confirmed_by_member_id uuid,                    -- a person in the console (D47)
  confirmed_at      timestamptz,
  shared            boolean GENERATED ALWAYS AS (recorded_trust IN ('console', 'device_cli') OR confirmed_at IS NOT NULL) STORED,
  created_at        timestamptz NOT NULL DEFAULT now(),
  version           integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, project_id) REFERENCES projects (org_id, id),
  FOREIGN KEY (org_id, recorded_by_member_id) REFERENCES members (org_id, id),
  FOREIGN KEY (org_id, confirmed_by_member_id) REFERENCES members (org_id, id),
  CHECK (scope_kind <> 'project' OR project_id IS NOT NULL),
  CHECK (scope_kind <> 'initiative' OR initiative_id IS NOT NULL),
  CHECK ((confirmed_by_member_id IS NULL) = (confirmed_at IS NULL))
);
CREATE UNIQUE INDEX lessons_human_uq ON lessons (org_id, human_id);
CREATE INDEX lessons_active_ix ON lessons (org_id, scope_kind, project_id) WHERE status IN ('open', 'dormant', 'prevented');
-- no GIN indexes on the anchor arrays: recall matches in the replica cache, and array operators are not leakproof,
-- so the tenant policy would keep such an index from being used

CREATE TABLE lesson_recall_marks (          -- at most once per session per hour (R29.3)
  org_id     uuid NOT NULL,
  session_id uuid NOT NULL,
  lesson_id  uuid NOT NULL,
  last_at    timestamptz NOT NULL,
  PRIMARY KEY (org_id, session_id, lesson_id)
);
"""

TENANT_TABLES = ("lessons", "lesson_recall_marks")


def upgrade() -> None:
    execute(TABLES)
    execute(
        tenant_tables(TENANT_TABLES)
        + app_grants(TENANT_TABLES)
        + foreign_keys(
            "lessons",
            [
                ("initiative_id", "initiatives"),
                ("happened_text_id", "texts"),
                ("cause_text_id", "texts"),
                ("fix_text_id", "texts"),
                ("prevention_text_id", "texts"),
                ("detection_text_id", "texts"),
                ("superseded_by_lesson_id", "lessons"),
                ("merged_into_lesson_id", "lessons"),
            ],
        )
        + foreign_keys("lesson_recall_marks", [("session_id", "sessions"), ("lesson_id", "lessons")])
    )


def downgrade() -> None:
    forward_only()
