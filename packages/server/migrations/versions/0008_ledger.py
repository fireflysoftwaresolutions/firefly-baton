# ruff: noqa: E501
# The DDL is the text of docs/architecture/data-model.md, kept line for line.
"""Ledger: results, checks, approvals, the trace graph and active intervals.

Phase: expand.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-21
"""

from baton_ddl import app_grants, execute, foreign_keys, forward_only, tenant_tables

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

TABLES = r"""
CREATE TABLE results (
  org_id        uuid NOT NULL,
  id            uuid NOT NULL,
  kind          text NOT NULL CHECK (kind IN ('commit', 'pull_request', 'ci_run', 'release_tag', 'deployment', 'document_version', 'file', 'test_report')),
  natural_key   text NOT NULL CHECK (char_length(natural_key) <= 600),
      -- commit:<source uuid>:<sha> · pr:<url> · ci:<system>:<run id> · tag:<source uuid>:<tag> · deploy:<env>:<version>:<time>
      -- docv:<uri>#<version id> · file:<source uuid>:<path>:<content hash> · test:<digest>
  source        text NOT NULL CHECK (source IN ('observed', 'reported')),
  state         text NOT NULL DEFAULT 'recorded' CHECK (state IN ('recorded', 'passed', 'partial', 'failed', 'approved', 'rejected', 'superseded')),
  project_id    uuid,
  activity_id   uuid,
  step_id       uuid,
  item_id       uuid,
  session_id    uuid,
  lane_id       uuid,
  member_id     uuid, agent_id uuid, device_id uuid,
  claim_id      uuid,
  fencing_token bigint,                     -- the token the producer held, when one applies
  details       jsonb NOT NULL,             -- kind-specific fields of openapi.yaml ResultDetails; no contents
  superseded_by_result_id uuid,
  self_approved_single_member boolean NOT NULL DEFAULT false,
  recorded_at   timestamptz NOT NULL DEFAULT now(),
  version       integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, project_id) REFERENCES projects (org_id, id),
  FOREIGN KEY (org_id, activity_id) REFERENCES activities (org_id, id),
  FOREIGN KEY (org_id, item_id) REFERENCES work_items (org_id, id),
  FOREIGN KEY (org_id, session_id) REFERENCES sessions (org_id, id)
);
CREATE UNIQUE INDEX results_natural_uq ON results (org_id, natural_key) WHERE state <> 'superseded';
CREATE INDEX results_activity_ix ON results (org_id, activity_id) WHERE activity_id IS NOT NULL;
CREATE INDEX results_item_ix ON results (org_id, item_id) WHERE item_id IS NOT NULL;
CREATE INDEX results_project_ix ON results (org_id, project_id, recorded_at DESC);
CREATE INDEX results_unattributed_ix ON results (org_id, project_id) WHERE session_id IS NULL;   -- coverage

CREATE TABLE checks (
  org_id        uuid NOT NULL,
  id            uuid NOT NULL,
  result_id     uuid NOT NULL,
  command_safe  text NOT NULL CHECK (char_length(command_safe) <= 300),   -- R33.3 safe words
  outcome       text NOT NULL CHECK (outcome IN ('passed', 'partial', 'failed')),
  output_sha256 bytea CHECK (octet_length(output_sha256) = 32),
  summary_text_id uuid,
  ran_by_session_id uuid, ran_by_member_id uuid, ran_by_service_account_id uuid,
  ran_at        timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, result_id) REFERENCES results (org_id, id)
);
CREATE INDEX checks_result_ix ON checks (org_id, result_id, ran_at DESC);

CREATE TABLE approvals (
  org_id             uuid NOT NULL,
  id                 uuid NOT NULL,
  target_kind        text NOT NULL CHECK (target_kind IN ('result', 'step', 'plan', 'item')),
  target_id          uuid NOT NULL,
  verdict            text NOT NULL CHECK (verdict IN ('approved', 'rejected')),
  covers_version     integer,
  evidence_check_ids uuid[] NOT NULL DEFAULT '{}',
  reason_text_id     uuid,
  approver_member_id uuid NOT NULL,
  approver_agent_id  uuid,
  approver_session_id uuid,
  self_approved_single_member boolean NOT NULL DEFAULT false,
  created_at         timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, approver_member_id) REFERENCES members (org_id, id),
  CHECK (verdict = 'approved' OR reason_text_id IS NOT NULL)
);
CREATE INDEX approvals_target_ix ON approvals (org_id, target_kind, target_id, created_at DESC);

CREATE TABLE trace_edges (
  org_id     uuid NOT NULL,
  id         uuid NOT NULL,
  from_type  text NOT NULL CHECK (from_type ~ '^[a-z_]{2,20}$'),
  from_id    text NOT NULL CHECK (char_length(from_id) <= 300),
  relation   text NOT NULL CHECK (relation IN ('wasGeneratedBy', 'used', 'wasAssociatedWith', 'actedOnBehalfOf', 'wasAttributedTo', 'wasDerivedFrom', 'wasInformedBy',
                                                'baton:implements', 'baton:partOf', 'baton:checks', 'baton:approves', 'baton:decides', 'baton:carries', 'baton:ranOn', 'baton:retracts')),
  to_type    text NOT NULL CHECK (to_type ~ '^[a-z_]{2,20}$'),
  to_id      text NOT NULL CHECK (char_length(to_id) <= 300),
  plan_ref   text,                           -- wasAssociatedWith: the plan or item as PROV plan
  project_id uuid,
  entry_id   uuid NOT NULL,                  -- the journal entry that created it
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, id)
);
CREATE UNIQUE INDEX trace_edges_uq ON trace_edges (org_id, from_type, from_id, relation, to_type, to_id);
CREATE INDEX trace_edges_from_ix ON trace_edges (org_id, from_type, from_id, created_at DESC);
CREATE INDEX trace_edges_to_ix ON trace_edges (org_id, to_type, to_id, created_at DESC);

CREATE TABLE active_intervals (               -- R36.1; one row per active stretch of a session
  org_id        uuid NOT NULL,
  id            uuid NOT NULL,
  session_id    uuid NOT NULL,
  member_id     uuid,
  agent_id      uuid NOT NULL,
  project_id    uuid,
  item_id       uuid,
  activity_id   uuid,
  step_id       uuid,
  period        tstzrange NOT NULL CHECK (NOT isempty(period)),   -- [first event, last event + 5 minutes)
  last_event_at timestamptz NOT NULL,
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, session_id) REFERENCES sessions (org_id, id),
  CONSTRAINT active_intervals_no_overlap EXCLUDE USING gist (org_id WITH =, session_id WITH =, period WITH &&)
);
CREATE INDEX active_intervals_member_ix ON active_intervals USING gist (org_id, member_id, period);
CREATE INDEX active_intervals_project_ix ON active_intervals USING gist (org_id, project_id, period);
CREATE INDEX active_intervals_item_ix ON active_intervals (org_id, item_id) WHERE item_id IS NOT NULL;
CREATE INDEX active_intervals_age_ix ON active_intervals (last_event_at);  -- retention cleanup
"""

TENANT_TABLES = ("results", "checks", "approvals", "trace_edges", "active_intervals")


def upgrade() -> None:
    execute(TABLES)
    execute(
        tenant_tables(TENANT_TABLES)
        + app_grants(TENANT_TABLES)
        + foreign_keys(
            "results",
            [
                ("step_id", "run_steps"),
                ("lane_id", "lanes"),
                ("member_id", "members"),
                ("agent_id", "agents"),
                ("device_id", "devices"),
                ("superseded_by_result_id", "results"),
            ],
        )
        + foreign_keys(
            "checks",
            [
                ("ran_by_session_id", "sessions"),
                ("ran_by_member_id", "members"),
                ("ran_by_service_account_id", "service_accounts"),
                ("summary_text_id", "texts"),
            ],
        )
        + foreign_keys(
            "approvals",
            [("approver_agent_id", "agents"), ("approver_session_id", "sessions"), ("reason_text_id", "texts")],
        )
        + foreign_keys(
            "active_intervals",
            [
                ("member_id", "members"),
                ("agent_id", "agents"),
                ("project_id", "projects"),
                ("item_id", "work_items"),
                ("activity_id", "activities"),
                ("step_id", "run_steps"),
            ],
        )
    )


def downgrade() -> None:
    forward_only()
