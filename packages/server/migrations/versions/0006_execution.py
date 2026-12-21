# ruff: noqa: E501
# The DDL is the text of docs/architecture/data-model.md, kept line for line.
"""Execution: sessions, lanes, status blocks, session log, activities, progress runs, steps, decisions, messages.

Phase: expand. Also the references to sessions from earlier tables (tokens, console sessions, comments, plan
revisions). A session token and a console session are written with their session in one transaction, in either
order, so those two keys are checked at commit.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-21
"""

from baton_ddl import app_grants, execute, foreign_keys, forward_only, lookup_policies, tenant_tables

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

TABLES = r"""
CREATE TABLE sessions (
  org_id              uuid NOT NULL REFERENCES organizations (id),
  id                  uuid NOT NULL,
  member_id           uuid,                    -- the person, or null for a service account without one
  service_account_id  uuid,
  on_behalf_member_id uuid,                    -- delegated sessions
  agent_id            uuid NOT NULL,
  device_id           uuid,                    -- null = web console
  project_id          uuid,                    -- null = repository not coordinated
  source_id           uuid,
  host_kind           text NOT NULL CHECK (host_kind ~ '^(claude-code|codex|claude-agent-sdk|openai-agents-sdk|direct|unknown|mcp:[A-Za-z0-9._:-]{1,120})$'),
  host_session_id     text CHECK (char_length(host_session_id) <= 200),
  host_detected       text NOT NULL DEFAULT 'declared' CHECK (host_detected IN ('payload', 'environment', 'declared', 'unknown')),
  host_version        text CHECK (char_length(host_version) <= 40),
  hooks_state         text NOT NULL DEFAULT 'unknown' CHECK (hooks_state IN ('active', 'inactive', 'unknown', 'none')),
  liveness            text NOT NULL CHECK (liveness IN ('heartbeat', 'calls')),
      -- heartbeat: hooks and the background heartbeat; stale after 90 s without one
      -- calls: connectors and SDK clients; stale after the lease time without a call (R38.7, D28)
  enforcement_cap     text NOT NULL DEFAULT 'none' CHECK (enforcement_cap IN ('none', 'advise')),
      -- 'advise' for cloud sessions without a runner token: hooks never deny (R38.8, D30)
  trust               text NOT NULL CHECK (trust IN ('system', 'device_hook', 'git_hook', 'device_cli', 'console', 'mcp_device',
                        'mcp_connector', 'cloud_runner', 'cloud_reported', 'service', 'replayed', 'imported')),
                                               -- the trust level of its records (events.md)
  branch              text CHECK (char_length(branch) <= 255),
  state               text NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'idle', 'stale', 'ended')),
  started_at          timestamptz NOT NULL DEFAULT now(),
  last_heartbeat_at   timestamptz NOT NULL DEFAULT now(),
  last_activity_at    timestamptz NOT NULL DEFAULT now(),
  lease_end           timestamptz NOT NULL,    -- session-bound claims expire at LEAST(lease_end, hold_until)
  stale_since         timestamptz,
  turn_started_at     timestamptz,
  ended_at            timestamptz,
  end_reason          text CHECK (end_reason IN ('host_end', 'cli', 'admin', 'stale_timeout', 'token_revoked', 'device_lost', 'member_removed', 'console_logout')),
  forked_from_session_id uuid,
  client_seq_high     bigint NOT NULL DEFAULT 0,  -- highest replayed client sequence
  version             integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, member_id) REFERENCES members (org_id, id),
  FOREIGN KEY (org_id, agent_id) REFERENCES agents (org_id, id),
  FOREIGN KEY (org_id, device_id) REFERENCES devices (org_id, id),
  FOREIGN KEY (org_id, project_id) REFERENCES projects (org_id, id),
  CHECK ((state = 'ended') = (ended_at IS NOT NULL)),
  CHECK (member_id IS NOT NULL OR service_account_id IS NOT NULL)
);
CREATE UNIQUE INDEX sessions_host_uq ON sessions (org_id, device_id, host_kind, host_session_id)
  WHERE state <> 'ended' AND host_session_id IS NOT NULL;
CREATE INDEX sessions_live_project_ix ON sessions (org_id, project_id, state) WHERE state <> 'ended';
CREATE INDEX sessions_live_member_ix ON sessions (org_id, member_id) WHERE state <> 'ended';
CREATE INDEX sessions_lease_due_ix ON sessions (lease_end) WHERE state <> 'ended';          -- sweeper
CREATE INDEX sessions_heartbeat_ix ON sessions (last_heartbeat_at) WHERE state IN ('active', 'idle') AND liveness = 'heartbeat';  -- stale
CREATE INDEX sessions_stale_ix ON sessions (stale_since) WHERE state = 'stale';              -- end after timeout
CREATE INDEX sessions_device_ix ON sessions (org_id, device_id, started_at DESC);

CREATE TABLE lanes (
  org_id         uuid NOT NULL,
  id             uuid NOT NULL,
  session_id     uuid NOT NULL,
  label          text NOT NULL CHECK (char_length(label) BETWEEN 1 AND 120),
  agent_type     text CHECK (char_length(agent_type) <= 120),
  host_agent_id  text CHECK (char_length(host_agent_id) <= 200),
  step_id        uuid,
  scope_patterns text[] NOT NULL DEFAULT '{}',
  started_at     timestamptz NOT NULL DEFAULT now(),
  ended_at       timestamptz,
  outcome        text CHECK (outcome IN ('done', 'unverified', 'stopped', 'lost')),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, session_id) REFERENCES sessions (org_id, id),
  CHECK ((ended_at IS NULL) = (outcome IS NULL))
);
CREATE UNIQUE INDEX lanes_host_uq ON lanes (org_id, session_id, host_agent_id) WHERE ended_at IS NULL AND host_agent_id IS NOT NULL;

CREATE TABLE status_blocks (
  org_id     uuid NOT NULL,
  id         uuid NOT NULL,
  session_id uuid NOT NULL,
  project_id uuid,
  text_id    uuid NOT NULL,                     -- up to 2,000 characters
  posted_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, session_id) REFERENCES sessions (org_id, id)
);
CREATE INDEX status_blocks_session_ix ON status_blocks (org_id, session_id, posted_at DESC);
CREATE INDEX status_blocks_project_ix ON status_blocks (org_id, project_id, posted_at DESC);

CREATE TABLE session_log_lines (
  org_id          uuid NOT NULL,
  id              uuid NOT NULL,
  project_id      uuid NOT NULL,
  session_id      uuid,
  member_id       uuid,
  device_id       uuid,
  agent_id        uuid,
  branch          text,
  outcome_text_id uuid NOT NULL,
  commits         text[] NOT NULL DEFAULT '{}',
  at              timestamptz NOT NULL,
  imported        boolean NOT NULL DEFAULT false,
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, project_id) REFERENCES projects (org_id, id)
);
CREATE INDEX session_log_lines_project_ix ON session_log_lines (org_id, project_id, at DESC);

CREATE TABLE activities (
  org_id         uuid NOT NULL,
  id             uuid NOT NULL,
  session_id     uuid NOT NULL,
  lane_id        uuid,
  item_id        uuid NOT NULL,
  step_id        uuid,
  title          text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
  state          text NOT NULL DEFAULT 'running' CHECK (state IN ('running', 'paused', 'succeeded', 'failed', 'abandoned')),
  started_at     timestamptz NOT NULL DEFAULT now(),
  paused_at      timestamptz,
  ended_at       timestamptz,
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, session_id) REFERENCES sessions (org_id, id),
  FOREIGN KEY (org_id, item_id) REFERENCES work_items (org_id, id),
  CHECK ((state IN ('succeeded', 'failed', 'abandoned')) = (ended_at IS NOT NULL))
);
CREATE INDEX activities_session_ix ON activities (org_id, session_id) WHERE state IN ('running', 'paused');
CREATE INDEX activities_item_ix ON activities (org_id, item_id, started_at DESC);

CREATE TABLE progress_runs (
  org_id          uuid NOT NULL,
  id              uuid NOT NULL,
  session_id      uuid NOT NULL,                 -- the owning session
  owner_member_id uuid NOT NULL,
  project_id      uuid,
  goal_text_id    uuid NOT NULL,
  mode            text NOT NULL DEFAULT 'auto' CHECK (mode IN ('auto', 'guided')),
  kind_of_work    text CHECK (char_length(kind_of_work) <= 60),
  estimate_minutes integer CHECK (estimate_minutes BETWEEN 1 AND 100000),
  state           text NOT NULL DEFAULT 'running' CHECK (state IN ('running', 'blocked', 'done', 'orphaned')),
  started_at      timestamptz NOT NULL DEFAULT now(),
  ended_at        timestamptz,
  end_reason_text_id uuid,
  actual_active_minutes numeric(10, 1),
  version         integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, session_id) REFERENCES sessions (org_id, id),
  CHECK ((state = 'done') = (ended_at IS NOT NULL))
);
CREATE UNIQUE INDEX progress_runs_live_uq ON progress_runs (org_id, session_id) WHERE state IN ('running', 'blocked');
CREATE INDEX progress_runs_calibration_ix ON progress_runs (org_id, project_id, kind_of_work, ended_at DESC) WHERE state = 'done';

CREATE TABLE run_steps (
  org_id          uuid NOT NULL,
  id              uuid NOT NULL,
  run_id          uuid NOT NULL,
  number          integer NOT NULL CHECK (number BETWEEN 1 AND 500),
  name            text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 200),
  kind_of_work    text CHECK (char_length(kind_of_work) <= 60),
  estimate_minutes integer CHECK (estimate_minutes BETWEEN 1 AND 100000),
  state           text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'running', 'blocked', 'done', 'skipped', 'unverified')),
  assignee_member_id uuid,
  assignee_agent_id  uuid,
  assignee_lane_id   uuid,
  scope_patterns  text[] NOT NULL DEFAULT '{}',
  evidence        jsonb,                          -- {"glyph": "✓|⚠|✗", "text_id": "...", "result_ids": [...]}
  skip_reason_text_id uuid,
  needs_recheck   boolean NOT NULL DEFAULT false,
  started_at      timestamptz,
  closed_at       timestamptz,
  active_minutes  numeric(10, 1),
  version         integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, run_id) REFERENCES progress_runs (org_id, id),
  UNIQUE (org_id, run_id, number),
  CHECK (state NOT IN ('done') OR evidence IS NOT NULL)
);

CREATE TABLE step_dependencies (
  org_id     uuid NOT NULL,
  step_id    uuid NOT NULL,
  depends_on uuid NOT NULL,
  PRIMARY KEY (org_id, step_id, depends_on),
  FOREIGN KEY (org_id, step_id) REFERENCES run_steps (org_id, id),
  FOREIGN KEY (org_id, depends_on) REFERENCES run_steps (org_id, id),
  CHECK (step_id <> depends_on)
);

CREATE TABLE decisions (
  org_id              uuid NOT NULL,
  id                  uuid NOT NULL,
  run_id              uuid,
  project_id          uuid,
  question_text_id    uuid NOT NULL,             -- up to 300 characters
  options             jsonb NOT NULL,            -- [{"letter": "A", "text": "..."}], 2 to 4
  recommended         char(1) NOT NULL CHECK (recommended IN ('A', 'B', 'C', 'D')),
  mode                text NOT NULL CHECK (mode IN ('auto', 'guided')),
  addressee_member_id uuid,                      -- guided: the person who decides
  approves_step_ids   uuid[] NOT NULL DEFAULT '{}',
  state               text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'taken', 'withdrawn')),
  chosen              char(1) CHECK (chosen IN ('A', 'B', 'C', 'D')),
  automatic           boolean NOT NULL DEFAULT false,
  decided_by_member_id uuid,
  decided_at          timestamptz,
  asked_by_session_id uuid,
  asked_by_lane_id    uuid,
  created_at          timestamptz NOT NULL DEFAULT now(),
  version             integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, run_id) REFERENCES progress_runs (org_id, id),
  FOREIGN KEY (org_id, project_id) REFERENCES projects (org_id, id),
  CHECK (jsonb_array_length(options) BETWEEN 2 AND 4),
  CHECK ((state = 'taken') = (chosen IS NOT NULL)),
  CHECK (mode = 'auto' OR addressee_member_id IS NOT NULL)
);
CREATE INDEX decisions_open_ix ON decisions (org_id, addressee_member_id) WHERE state = 'open';
CREATE INDEX decisions_project_ix ON decisions (org_id, project_id, decided_at DESC);

CREATE TABLE run_messages (
  org_id           uuid NOT NULL,
  id               uuid NOT NULL,
  run_id           uuid NOT NULL,
  kind             text NOT NULL CHECK (kind IN ('question', 'answer', 'notice')),
  from_session_id  uuid, from_lane_id uuid, from_member_id uuid,
  to_lane_id       uuid, to_member_id uuid,  -- null both: the run owner
  in_reply_to      uuid,
  text_id          uuid NOT NULL,
  created_at       timestamptz NOT NULL DEFAULT now(),
  acknowledged_at  timestamptz,
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, run_id) REFERENCES progress_runs (org_id, id)
);
CREATE INDEX run_messages_unacked_ix ON run_messages (org_id, run_id, to_lane_id) WHERE acknowledged_at IS NULL;

CREATE TABLE client_events (                  -- outage replay idempotency (R8.11)
  org_id      uuid NOT NULL,
  session_id  uuid NOT NULL,
  client_seq  bigint NOT NULL CHECK (client_seq >= 1),
  kind        text NOT NULL,
  received_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, session_id, client_seq)
);
CREATE INDEX client_events_age_ix ON client_events (received_at);          -- 30-day cleanup
"""

EXTRA = r"""
ALTER TABLE baton.run_messages ADD CONSTRAINT run_messages_in_reply_to_fk
  FOREIGN KEY (org_id, in_reply_to) REFERENCES baton.run_messages (org_id, id);
ALTER TABLE baton.console_sessions ADD CONSTRAINT console_sessions_baton_session_id_fk
  FOREIGN KEY (org_id, baton_session_id) REFERENCES baton.sessions (org_id, id) DEFERRABLE INITIALLY DEFERRED;
"""

TENANT_TABLES = (
    "sessions",
    "lanes",
    "status_blocks",
    "session_log_lines",
    "activities",
    "progress_runs",
    "run_steps",
    "step_dependencies",
    "decisions",
    "run_messages",
    "client_events",
)


def upgrade() -> None:
    execute(TABLES + EXTRA)
    execute(
        tenant_tables(TENANT_TABLES)
        + app_grants(TENANT_TABLES)
        + lookup_policies("baton_resolver", "resolver_read", ["sessions"])
        + foreign_keys(
            "sessions",
            [
                ("service_account_id", "service_accounts"),
                ("on_behalf_member_id", "members"),
                ("source_id", "sources"),
                ("forked_from_session_id", "sessions"),
            ],
        )
        + foreign_keys("tokens", [("session_id", "sessions")], deferred=True)
        + foreign_keys("comments", [("session_id", "sessions")])
        + foreign_keys("plan_revisions", [("session_id", "sessions")])
        + foreign_keys("lanes", [("step_id", "run_steps")])
        + foreign_keys("status_blocks", [("project_id", "projects"), ("text_id", "texts")])
        + foreign_keys(
            "session_log_lines",
            [
                ("session_id", "sessions"),
                ("member_id", "members"),
                ("device_id", "devices"),
                ("agent_id", "agents"),
                ("outcome_text_id", "texts"),
            ],
        )
        + foreign_keys("activities", [("lane_id", "lanes"), ("step_id", "run_steps")])
        + foreign_keys(
            "progress_runs",
            [
                ("owner_member_id", "members"),
                ("project_id", "projects"),
                ("goal_text_id", "texts"),
                ("end_reason_text_id", "texts"),
            ],
        )
        + foreign_keys(
            "run_steps",
            [
                ("assignee_member_id", "members"),
                ("assignee_agent_id", "agents"),
                ("assignee_lane_id", "lanes"),
                ("skip_reason_text_id", "texts"),
            ],
        )
        + foreign_keys(
            "decisions",
            [
                ("addressee_member_id", "members"),
                ("decided_by_member_id", "members"),
                ("asked_by_session_id", "sessions"),
                ("asked_by_lane_id", "lanes"),
                ("question_text_id", "texts"),
            ],
        )
        + foreign_keys(
            "run_messages",
            [
                ("from_session_id", "sessions"),
                ("from_lane_id", "lanes"),
                ("from_member_id", "members"),
                ("to_lane_id", "lanes"),
                ("to_member_id", "members"),
                ("text_id", "texts"),
            ],
        )
        + foreign_keys("client_events", [("session_id", "sessions")])
    )


def downgrade() -> None:
    forward_only()
