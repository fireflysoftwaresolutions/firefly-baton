# ruff: noqa: E501
# The DDL is the text of docs/architecture/data-model.md, kept line for line.
"""Portfolio: sources, projects and their bindings, grants, notes, initiatives and policies.

Phase: expand.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-21
"""

from baton_ddl import app_grants, execute, foreign_keys, forward_only, tenant_tables

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

TABLES = r"""
CREATE TABLE sources (
  org_id         uuid NOT NULL REFERENCES organizations (id),
  id             uuid NOT NULL,
  kind           text NOT NULL CHECK (kind IN ('git', 'documents')),
  normalized_url text NOT NULL CHECK (char_length(normalized_url) BETWEEN 3 AND 2048),  -- R2.2 / R3.4 form
  display_url    text NOT NULL,
  created_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, id)
);
CREATE UNIQUE INDEX sources_url_uq ON sources (org_id, kind, normalized_url);

CREATE TABLE projects (
  org_id          uuid NOT NULL REFERENCES organizations (id),
  id              uuid NOT NULL,
  key             text NOT NULL CHECK (key ~ '^(_local/[a-z0-9._-]+|[a-z0-9._-]+(/[a-z0-9._-]+){1,6})$'),
  name            text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 200),
  team_id         uuid NOT NULL,
  visibility      text NOT NULL DEFAULT 'organization' CHECK (visibility IN ('organization', 'team')),
  status          text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'blocked', 'done', 'archived')),
  priority        text NOT NULL DEFAULT 'normal' CHECK (priority IN ('high', 'normal', 'low')),
  milestone       text CHECK (char_length(milestone) <= 200),
  due_date        date,
  tags            text[] NOT NULL DEFAULT '{}' CHECK (cardinality(tags) <= 30),
  stack           text[] NOT NULL DEFAULT '{}' CHECK (cardinality(stack) <= 30),
  commands        jsonb NOT NULL DEFAULT '{}'::jsonb,        -- {"build": "...", "test": "...", "lint": "..."}
  remote_url      text,
  default_branch  text CHECK (char_length(default_branch) <= 255),
  imported        boolean NOT NULL DEFAULT false,
  created_at      timestamptz NOT NULL DEFAULT now(),
  archived_at     timestamptz,
  version         integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, team_id) REFERENCES teams (org_id, id),
  CHECK ((status = 'archived') = (archived_at IS NOT NULL))
);
CREATE UNIQUE INDEX projects_key_uq ON projects (org_id, key);
CREATE INDEX projects_team_ix ON projects (org_id, team_id);

CREATE TABLE source_bindings (
  org_id       uuid NOT NULL,
  id           uuid NOT NULL,
  project_id   uuid NOT NULL,
  source_id    uuid NOT NULL,
  path_prefix  text NOT NULL DEFAULT '' COLLATE "C",          -- casefolded key form; '' = whole source
  prefix_range textrange NOT NULL,                             -- '' → '(,)'; 'a/b' → '[a/b/,a/b0)'
  created_at   timestamptz NOT NULL DEFAULT now(),
  unbound_at   timestamptz,
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, project_id) REFERENCES projects (org_id, id),
  FOREIGN KEY (org_id, source_id) REFERENCES sources (org_id, id),
  CONSTRAINT source_bindings_disjoint EXCLUDE USING gist
    (org_id WITH =, source_id WITH =, prefix_range WITH &&) WHERE (unbound_at IS NULL)
);
CREATE INDEX source_bindings_source_ix ON source_bindings (org_id, source_id) WHERE unbound_at IS NULL;

CREATE TABLE project_grants (
  org_id     uuid NOT NULL,
  project_id uuid NOT NULL,
  member_id  uuid NOT NULL,
  role       text NOT NULL CHECK (role IN ('contributor', 'maintainer')),
  granted_by uuid NOT NULL,
  granted_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, project_id, member_id),
  FOREIGN KEY (org_id, project_id) REFERENCES projects (org_id, id),
  FOREIGN KEY (org_id, member_id) REFERENCES members (org_id, id),
  FOREIGN KEY (org_id, granted_by) REFERENCES members (org_id, id)
);
CREATE INDEX project_grants_member_ix ON project_grants (org_id, member_id);

CREATE TABLE note_sections (
  org_id      uuid NOT NULL,
  project_id  uuid NOT NULL,
  section     text NOT NULL CHECK (section IN ('purpose', 'current_state', 'decisions_gotchas', 'links')),
  text_id     uuid NOT NULL,
  version     integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  updated_by_member_id uuid,
  PRIMARY KEY (org_id, project_id, section),
  FOREIGN KEY (org_id, project_id) REFERENCES projects (org_id, id),
  FOREIGN KEY (org_id, text_id) REFERENCES texts (org_id, id)
);

CREATE TABLE initiatives (
  org_id                 uuid NOT NULL REFERENCES organizations (id),
  id                     uuid NOT NULL,
  slug                   text NOT NULL CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,80}$'),
  name                   text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 200),
  status                 text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'done', 'archived')),
  goal_text_id           uuid,
  scope_in_text_id       uuid,
  scope_out_text_id      uuid,
  current_state_text_id  uuid,
  imported               boolean NOT NULL DEFAULT false,
  created_at             timestamptz NOT NULL DEFAULT now(),
  version                integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id)
);
CREATE UNIQUE INDEX initiatives_slug_uq ON initiatives (org_id, slug);

CREATE TABLE initiative_projects (
  org_id                  uuid NOT NULL,
  initiative_id           uuid NOT NULL,
  project_id              uuid NOT NULL,
  workstream_owner_member_id uuid,
  workstream_state        text NOT NULL DEFAULT 'active' CHECK (workstream_state IN ('planned', 'active', 'blocked', 'done')),
  next_step_text_id       uuid,
  joined_at               timestamptz NOT NULL DEFAULT now(),
  left_at                 timestamptz,
  version                 integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, initiative_id, project_id),
  FOREIGN KEY (org_id, initiative_id) REFERENCES initiatives (org_id, id),
  FOREIGN KEY (org_id, project_id) REFERENCES projects (org_id, id)
);
CREATE INDEX initiative_projects_project_ix ON initiative_projects (org_id, project_id) WHERE left_at IS NULL;

CREATE TABLE initiative_contracts (
  org_id              uuid NOT NULL,
  id                  uuid NOT NULL,
  initiative_id       uuid NOT NULL,
  kind                text NOT NULL CHECK (kind IN ('api', 'event', 'version')),
  name                text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 200),
  version_label       text NOT NULL CHECK (char_length(version_label) BETWEEN 1 AND 60),
  owner_project_id    uuid NOT NULL,
  description_text_id uuid,
  created_at          timestamptz NOT NULL DEFAULT now(),
  version             integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, initiative_id) REFERENCES initiatives (org_id, id),
  FOREIGN KEY (org_id, owner_project_id) REFERENCES projects (org_id, id)
);

CREATE TABLE initiative_risks (
  org_id             uuid NOT NULL,
  id                 uuid NOT NULL,
  initiative_id      uuid NOT NULL,
  title              text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
  likelihood         text NOT NULL CHECK (likelihood IN ('low', 'medium', 'high')),
  impact             text NOT NULL CHECK (impact IN ('low', 'medium', 'high')),
  status             text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'mitigated', 'accepted', 'closed')),
  mitigation_text_id uuid,
  created_at         timestamptz NOT NULL DEFAULT now(),
  version            integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, initiative_id) REFERENCES initiatives (org_id, id)
);

CREATE TABLE policies (                      -- one row per version; the highest version is current
  org_id          uuid NOT NULL REFERENCES organizations (id),
  id              uuid NOT NULL,
  project_id      uuid,                       -- null: organization defaults
  version         integer NOT NULL,
  document        jsonb NOT NULL,             -- the PolicyDocument schema of openapi.yaml, validated before insert
  reason_text_id  uuid NOT NULL,
  created_at      timestamptz NOT NULL DEFAULT now(),
  created_by_member_id uuid NOT NULL,
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, project_id) REFERENCES projects (org_id, id)
);
CREATE UNIQUE INDEX policies_version_uq ON policies (org_id, coalesce(project_id, '00000000-0000-0000-0000-000000000000'::uuid), version);

CREATE TABLE delivery_policies (             -- versioned JSON documents (R30.1 reduced)
  org_id         uuid NOT NULL REFERENCES organizations (id),
  id             uuid NOT NULL,
  project_id     uuid,
  initiative_id  uuid,
  version        integer NOT NULL,
  document       jsonb NOT NULL CHECK (pg_column_size(document) <= 65536),
  reason_text_id uuid NOT NULL,
  imported       boolean NOT NULL DEFAULT false,
  created_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, project_id) REFERENCES projects (org_id, id),
  FOREIGN KEY (org_id, initiative_id) REFERENCES initiatives (org_id, id),
  CHECK ((project_id IS NULL) <> (initiative_id IS NULL))
);
CREATE UNIQUE INDEX delivery_policies_version_uq ON delivery_policies (org_id, coalesce(project_id, initiative_id), version);
"""

TENANT_TABLES = (
    "sources",
    "projects",
    "source_bindings",
    "project_grants",
    "note_sections",
    "initiatives",
    "initiative_projects",
    "initiative_contracts",
    "initiative_risks",
    "policies",
    "delivery_policies",
)


def upgrade() -> None:
    execute(TABLES)
    execute(
        tenant_tables(TENANT_TABLES)
        + app_grants(TENANT_TABLES)
        + foreign_keys("note_sections", [("updated_by_member_id", "members")])
        + foreign_keys(
            "initiatives",
            [
                ("goal_text_id", "texts"),
                ("scope_in_text_id", "texts"),
                ("scope_out_text_id", "texts"),
                ("current_state_text_id", "texts"),
            ],
        )
        + foreign_keys(
            "initiative_projects", [("workstream_owner_member_id", "members"), ("next_step_text_id", "texts")]
        )
        + foreign_keys("initiative_contracts", [("description_text_id", "texts")])
        + foreign_keys("initiative_risks", [("mitigation_text_id", "texts")])
        + foreign_keys("policies", [("created_by_member_id", "members"), ("reason_text_id", "texts")])
        + foreign_keys("delivery_policies", [("reason_text_id", "texts")])
    )


def downgrade() -> None:
    forward_only()
