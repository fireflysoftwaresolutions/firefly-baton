# ruff: noqa: E501
# The DDL is the text of docs/architecture/data-model.md, kept line for line.
"""Work: items, dependencies, labels, comments, mentions, watchers, plans, revisions and anchors.

Phase: expand.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-21
"""

from baton_ddl import app_grants, execute, foreign_keys, forward_only, tenant_tables

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

TABLES = r"""
CREATE TABLE work_items (
  org_id              uuid NOT NULL REFERENCES organizations (id),
  id                  uuid NOT NULL,
  human_id            text NOT NULL CHECK (human_id ~ '^[TFBS]-[0-9a-z]{12,13}$'),
  type                text NOT NULL CHECK (type IN ('task', 'feature', 'bug', 'spike')),
  project_id          uuid,
  initiative_id       uuid,
  title               text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
  state               text NOT NULL CHECK (state IN ('backlog', 'ready', 'in_progress', 'blocked', 'in_review', 'done', 'canceled')),
  bucket              text NOT NULL DEFAULT 'next' CHECK (bucket IN ('now', 'next', 'later')),
  priority            text NOT NULL DEFAULT 'normal' CHECK (priority IN ('high', 'normal', 'low')),
  assignee_member_id  uuid,
  assignee_team_id    uuid,
  assignee_agent_id   uuid,
  due_date            date,
  description         jsonb NOT NULL DEFAULT '{}'::jsonb,   -- {"context": "<text uuid>", "done_when": ..., by type}
  criteria            jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [{"text_id": "...", "checked": false}], at most 50
  estimate_minutes    integer CHECK (estimate_minutes BETWEEN 1 AND 100000),
  parent_id           uuid,
  depth               smallint NOT NULL DEFAULT 0 CHECK (depth BETWEEN 0 AND 4),   -- 5 levels
  linked_branch       text CHECK (char_length(linked_branch) <= 255),
  external_refs       text[] NOT NULL DEFAULT '{}' CHECK (cardinality(external_refs) <= 20),
  links               jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [{"kind": "branch|pr|url|plan|requirement", "ref": "..."}]
  blocked_reason_text_id uuid,
  closed_at           timestamptz,
  created_at          timestamptz NOT NULL DEFAULT now(),
  created_by_member_id uuid,
  updated_at          timestamptz NOT NULL DEFAULT now(),
  imported            boolean NOT NULL DEFAULT false,
  version             integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, project_id) REFERENCES projects (org_id, id),
  FOREIGN KEY (org_id, initiative_id) REFERENCES initiatives (org_id, id),
  FOREIGN KEY (org_id, parent_id) REFERENCES work_items (org_id, id),
  FOREIGN KEY (org_id, assignee_member_id) REFERENCES members (org_id, id),
  FOREIGN KEY (org_id, assignee_team_id) REFERENCES teams (org_id, id),
  FOREIGN KEY (org_id, assignee_agent_id) REFERENCES agents (org_id, id),
  CHECK (project_id IS NOT NULL OR initiative_id IS NOT NULL),
  CHECK ((state IN ('done', 'canceled')) = (closed_at IS NOT NULL)),
  CHECK (parent_id IS NULL OR parent_id <> id),
  CHECK (jsonb_array_length(criteria) <= 50)
);
CREATE UNIQUE INDEX work_items_human_uq ON work_items (org_id, human_id);
CREATE INDEX work_items_board_ix ON work_items (org_id, project_id, bucket, priority, updated_at DESC)
  WHERE state NOT IN ('done', 'canceled');
CREATE INDEX work_items_assignee_ix ON work_items (org_id, assignee_member_id, state)
  WHERE state NOT IN ('done', 'canceled');
CREATE INDEX work_items_branch_ix ON work_items (org_id, project_id, linked_branch)
  WHERE linked_branch IS NOT NULL AND state NOT IN ('done', 'canceled');
CREATE INDEX work_items_parent_ix ON work_items (org_id, parent_id) WHERE parent_id IS NOT NULL;
CREATE INDEX work_items_initiative_ix ON work_items (org_id, initiative_id) WHERE initiative_id IS NOT NULL;
-- titles for reconciling duplicates are matched in search_documents through baton_search_documents (see Search);
-- a trigram index here would never be used under the tenant policy (LIKE is not leakproof)

CREATE TABLE work_item_dependencies (       -- blocker blocks blocked; acyclic per organization
  org_id      uuid NOT NULL,
  blocker_id  uuid NOT NULL,
  blocked_id  uuid NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  created_by_member_id uuid,
  PRIMARY KEY (org_id, blocker_id, blocked_id),
  FOREIGN KEY (org_id, blocker_id) REFERENCES work_items (org_id, id),
  FOREIGN KEY (org_id, blocked_id) REFERENCES work_items (org_id, id),
  CHECK (blocker_id <> blocked_id)
);
CREATE INDEX work_item_dependencies_blocked_ix ON work_item_dependencies (org_id, blocked_id);

CREATE TABLE labels (
  org_id     uuid NOT NULL REFERENCES organizations (id),
  id         uuid NOT NULL,
  name       text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 50),
  color      text CHECK (color ~ '^#[0-9a-f]{6}$'),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, id)
);
CREATE UNIQUE INDEX labels_name_uq ON labels (org_id, lower(name));

CREATE TABLE work_item_labels (
  org_id   uuid NOT NULL,
  item_id  uuid NOT NULL,
  label_id uuid NOT NULL,
  PRIMARY KEY (org_id, item_id, label_id),
  FOREIGN KEY (org_id, item_id) REFERENCES work_items (org_id, id),
  FOREIGN KEY (org_id, label_id) REFERENCES labels (org_id, id)
);
CREATE INDEX work_item_labels_label_ix ON work_item_labels (org_id, label_id);

CREATE TABLE comments (
  org_id      uuid NOT NULL,
  id          uuid NOT NULL,
  item_id     uuid NOT NULL,
  author_member_id uuid NOT NULL,
  agent_id    uuid,
  session_id  uuid,
  text_id     uuid NOT NULL,                 -- up to 10,000 characters (checked on texts insert)
  created_at  timestamptz NOT NULL DEFAULT now(),
  edited_at   timestamptz,
  deleted_at  timestamptz,
  version     integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, item_id) REFERENCES work_items (org_id, id),
  FOREIGN KEY (org_id, author_member_id) REFERENCES members (org_id, id)
);
CREATE INDEX comments_item_ix ON comments (org_id, item_id, created_at);

CREATE TABLE mentions (
  org_id      uuid NOT NULL,
  id          uuid NOT NULL,
  source_type text NOT NULL CHECK (source_type IN ('comment', 'note_section', 'plan_revision', 'handoff', 'item')),
  source_id   uuid NOT NULL,
  member_id   uuid,
  team_id     uuid,
  created_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, member_id) REFERENCES members (org_id, id),
  FOREIGN KEY (org_id, team_id) REFERENCES teams (org_id, id),
  CHECK ((member_id IS NULL) <> (team_id IS NULL))
);
CREATE INDEX mentions_source_ix ON mentions (org_id, source_type, source_id);

CREATE TABLE watchers (
  org_id     uuid NOT NULL,
  item_id    uuid NOT NULL,
  member_id  uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, item_id, member_id),
  FOREIGN KEY (org_id, item_id) REFERENCES work_items (org_id, id),
  FOREIGN KEY (org_id, member_id) REFERENCES members (org_id, id)
);
CREATE INDEX watchers_member_ix ON watchers (org_id, member_id);

CREATE TABLE plans (
  org_id           uuid NOT NULL REFERENCES organizations (id),
  id               uuid NOT NULL,
  human_id         text NOT NULL CHECK (human_id ~ '^P-[0-9a-z]{12,13}$'),
  kind             text NOT NULL CHECK (kind IN ('plan', 'spec', 'spike', 'bugfix', 'adr', 'doc')),
  project_id       uuid,
  initiative_id    uuid,
  title            text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
  path_hint        text CHECK (char_length(path_hint) <= 300),   -- devkit file name, for rendering
  state            text CHECK (state IN ('draft', 'approved', 'superseded')),  -- null for kind 'doc'
  current_version  integer NOT NULL DEFAULT 1 CHECK (current_version >= 1),
  body_sha256      bytea NOT NULL CHECK (octet_length(body_sha256) = 32),
  approved_version integer,
  approved_by_member_id uuid,
  approved_at      timestamptz,
  superseded_by_plan_id uuid,
  imported         boolean NOT NULL DEFAULT false,
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, project_id) REFERENCES projects (org_id, id),
  FOREIGN KEY (org_id, initiative_id) REFERENCES initiatives (org_id, id),
  FOREIGN KEY (org_id, superseded_by_plan_id) REFERENCES plans (org_id, id),
  CHECK ((project_id IS NULL) <> (initiative_id IS NULL)),
  CHECK ((kind = 'doc') = (state IS NULL)),
  CHECK (state <> 'approved' OR (approved_version IS NOT NULL AND approved_by_member_id IS NOT NULL)),
  CHECK (state <> 'superseded' OR superseded_by_plan_id IS NOT NULL)
);
CREATE UNIQUE INDEX plans_human_uq ON plans (org_id, human_id);
CREATE INDEX plans_scope_ix ON plans (org_id, project_id, kind, updated_at DESC);
-- current_version doubles as the optimistic-concurrency version of the plan

CREATE TABLE plan_revisions (
  org_id         uuid NOT NULL,
  plan_id        uuid NOT NULL,
  version        integer NOT NULL CHECK (version >= 1),
  body_text_id   uuid NOT NULL,
  body_sha256    bytea NOT NULL CHECK (octet_length(body_sha256) = 32),
  body_changed   boolean NOT NULL,
  reason_text_id uuid NOT NULL,
  approval_covered_version integer,          -- set when this revision reset an approval (R26.4)
  created_at     timestamptz NOT NULL DEFAULT now(),
  member_id      uuid, agent_id uuid, device_id uuid, session_id uuid,
  PRIMARY KEY (org_id, plan_id, version),
  FOREIGN KEY (org_id, plan_id) REFERENCES plans (org_id, id)
);

CREATE TABLE plan_anchors (
  org_id        uuid NOT NULL,
  plan_id       uuid NOT NULL,
  anchor        text NOT NULL CHECK (anchor ~ '^(R[0-9]{1,4}(\.[0-9]{1,4})?|AC-[0-9]{1,5})$'),
  heading       text CHECK (char_length(heading) <= 300),
  first_version integer NOT NULL,
  last_version  integer,                     -- null while present in the current version
  PRIMARY KEY (org_id, plan_id, anchor),
  FOREIGN KEY (org_id, plan_id) REFERENCES plans (org_id, id)
);
"""

EXTRA = r"""
-- The member who closed an item may reopen it (the item state machine); set on done or cancel, cleared on reopen.
ALTER TABLE baton.work_items ADD COLUMN closed_by_member_id uuid;
ALTER TABLE baton.work_items ADD CONSTRAINT work_items_closed_by_member_id_fk
  FOREIGN KEY (org_id, closed_by_member_id) REFERENCES baton.members (org_id, id);
-- An approval revision (body_changed false) needs no reason text.
ALTER TABLE baton.plan_revisions ALTER COLUMN reason_text_id DROP NOT NULL;
"""

TENANT_TABLES = (
    "work_items",
    "work_item_dependencies",
    "labels",
    "work_item_labels",
    "comments",
    "mentions",
    "watchers",
    "plans",
    "plan_revisions",
    "plan_anchors",
)


def upgrade() -> None:
    execute(TABLES + EXTRA)
    execute(
        tenant_tables(TENANT_TABLES)
        + app_grants(TENANT_TABLES)
        + foreign_keys("work_items", [("created_by_member_id", "members"), ("blocked_reason_text_id", "texts")])
        + foreign_keys("work_item_dependencies", [("created_by_member_id", "members")])
        + foreign_keys("comments", [("agent_id", "agents"), ("text_id", "texts")])
        + foreign_keys("plans", [("approved_by_member_id", "members")])
        + foreign_keys(
            "plan_revisions",
            [
                ("body_text_id", "texts"),
                ("reason_text_id", "texts"),
                ("member_id", "members"),
                ("agent_id", "agents"),
                ("device_id", "devices"),
            ],
        )
    )


def downgrade() -> None:
    forward_only()
