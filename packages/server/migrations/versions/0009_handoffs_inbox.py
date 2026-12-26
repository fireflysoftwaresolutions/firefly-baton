# ruff: noqa: E501
# The DDL is the text of docs/architecture/data-model.md, kept line for line.
"""Handoffs and inbox: handoffs and what they carry, requests, inbox items; the sweeper's organization lookup.

Phase: expand. baton_due_organizations needs sessions, claims, handoffs and requests, so it is created here, once
all four exist.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-21
"""

from baton_ddl import app_grants, execute, foreign_keys, forward_only, lookup_policies, tenant_tables

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

TABLES = r"""
CREATE TABLE handoffs (
  org_id              uuid NOT NULL,
  id                  uuid NOT NULL,
  project_id          uuid,
  sender_kind         text NOT NULL CHECK (sender_kind IN ('session', 'member', 'agent', 'team')),
  sender_session_id   uuid,
  sender_member_id    uuid NOT NULL,
  sender_team_id      uuid,
  receiver_kind       text NOT NULL CHECK (receiver_kind IN ('session', 'member', 'next_session', 'agent', 'team')),
  receiver_session_id uuid,
  receiver_member_id  uuid,
  receiver_agent_id   uuid,
  receiver_team_id    uuid,
  state               text NOT NULL DEFAULT 'proposed' CHECK (state IN ('proposed', 'acknowledged', 'accepted', 'declined', 'expired', 'withdrawn')),
  context             jsonb NOT NULL,         -- {"current_state": "<text uuid>", "next_steps": ..., "decisions": ..., "open_questions": ..., "gotchas": ...}
  evidence            jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [{"kind": "result|check|url|plan", "ref": "..."}]
  expires_at          timestamptz NOT NULL,
  next_reminder_at    timestamptz,
  acknowledged_at     timestamptz,
  decided_at          timestamptz,
  decided_by_member_id uuid,
  accepting_session_id uuid,
  decline_reason_text_id uuid,
  dismissed_at        timestamptz,            -- receiver dismissed it from the briefing (R35.8)
  created_at          timestamptz NOT NULL DEFAULT now(),
  version             integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, sender_member_id) REFERENCES members (org_id, id),
  CHECK ((state IN ('accepted', 'declined', 'expired', 'withdrawn')) = (decided_at IS NOT NULL)),
  CHECK (state <> 'declined' OR decline_reason_text_id IS NOT NULL)
);
CREATE INDEX handoffs_pending_member_ix ON handoffs (org_id, receiver_member_id) WHERE state IN ('proposed', 'acknowledged');
CREATE INDEX handoffs_pending_team_ix ON handoffs (org_id, receiver_team_id) WHERE state IN ('proposed', 'acknowledged');
CREATE INDEX handoffs_expiry_ix ON handoffs (expires_at) WHERE state IN ('proposed', 'acknowledged');
CREATE INDEX handoffs_reminder_ix ON handoffs (next_reminder_at) WHERE state IN ('proposed', 'acknowledged');
CREATE INDEX handoffs_accepted_ix ON handoffs (org_id, receiver_member_id, project_id, decided_at DESC) WHERE state = 'accepted' AND dismissed_at IS NULL;

CREATE TABLE handoff_items (
  org_id     uuid NOT NULL,
  handoff_id uuid NOT NULL,
  kind       text NOT NULL CHECK (kind IN ('claim', 'item', 'run')),
  ref_id     uuid NOT NULL,
  PRIMARY KEY (org_id, handoff_id, kind, ref_id),
  FOREIGN KEY (org_id, handoff_id) REFERENCES handoffs (org_id, id)
);

CREATE TABLE requests (
  org_id          uuid NOT NULL,
  id              uuid NOT NULL,
  kind            text NOT NULL CHECK (kind IN ('question', 'review', 'approval', 'handoff')),
  project_id      uuid,
  subject_ref     text CHECK (char_length(subject_ref) <= 300),   -- claim:clm_..., item:T-..., result:res_..., plan:P-...
  from_member_id  uuid NOT NULL,
  from_session_id uuid,
  from_agent_id   uuid,
  to_member_id    uuid,
  to_team_id      uuid,
  to_agent_id     uuid,
  text_id         uuid NOT NULL,
  due_at          timestamptz NOT NULL,
  state           text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'answered', 'declined', 'expired', 'withdrawn')),
  answered_by_member_id uuid,
  answered_by_agent_id  uuid,
  answer_text_id  uuid,
  answered_at     timestamptz,
  created_at      timestamptz NOT NULL DEFAULT now(),
  version         integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, from_member_id) REFERENCES members (org_id, id),
  CHECK (num_nonnulls(to_member_id, to_team_id, to_agent_id) = 1)
);
CREATE INDEX requests_open_due_ix ON requests (due_at) WHERE state = 'open';
CREATE INDEX requests_to_member_ix ON requests (org_id, to_member_id) WHERE state = 'open';

CREATE TABLE inbox_items (
  org_id      uuid NOT NULL,
  id          uuid NOT NULL,
  member_id   uuid NOT NULL,
  kind        text NOT NULL CHECK (kind IN ('request', 'decision', 'approval', 'mention', 'handoff', 'delegated_item', 'team_assignment', 'contention', 'break', 'session_ended', 'change_not_applied', 'notice')),
  ref_type    text NOT NULL,
  ref_id      text NOT NULL,
  project_id  uuid,
  group_key   text,                        -- team fan-out: one taker closes the others (R37.1)
  summary     text NOT NULL CHECK (char_length(summary) <= 300),   -- fixed words and ids; names resolved when read
  created_at  timestamptz NOT NULL DEFAULT now(),
  taken_by_member_id uuid,
  done_at     timestamptz,
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, member_id) REFERENCES members (org_id, id)
);
CREATE INDEX inbox_items_open_ix ON inbox_items (org_id, member_id, created_at DESC) WHERE done_at IS NULL;
CREATE INDEX inbox_items_group_ix ON inbox_items (org_id, group_key) WHERE group_key IS NOT NULL AND done_at IS NULL;
"""

TENANT_TABLES = ("handoffs", "handoff_items", "requests", "inbox_items")

DUE_ORGANIZATIONS = r"""
-- The sweeper's list of organizations with something due; owned by baton_resolver like the other lookups. Each
-- branch is served by the partial index of its due column.
SET LOCAL ROLE baton_resolver;
CREATE FUNCTION baton.baton_due_organizations() RETURNS SETOF uuid
  LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
  SELECT o.id FROM baton.organizations o
   WHERE EXISTS (SELECT 1 FROM baton.sessions s
                  WHERE s.org_id = o.id AND s.state <> 'ended' AND s.lease_end <= now())
      OR EXISTS (SELECT 1 FROM baton.sessions s
                  WHERE s.org_id = o.id AND s.state IN ('active', 'idle') AND s.liveness = 'heartbeat'
                    AND s.last_heartbeat_at < now() - interval '90 seconds')
      OR EXISTS (SELECT 1 FROM baton.claims c
                  WHERE c.org_id = o.id AND c.state = 'granted' AND c.lease_class = 'session' AND c.hold_until <= now())
      OR EXISTS (SELECT 1 FROM baton.claims c
                  WHERE c.org_id = o.id AND c.state = 'granted' AND c.lease_class = 'member' AND c.lease_end <= now())
      OR EXISTS (SELECT 1 FROM baton.claims c
                  WHERE c.org_id = o.id AND c.state = 'waiting' AND c.wait_until <= now())
      OR EXISTS (SELECT 1 FROM baton.handoffs h
                  WHERE h.org_id = o.id AND h.state IN ('proposed', 'acknowledged') AND h.expires_at <= now())
      OR EXISTS (SELECT 1 FROM baton.requests r
                  WHERE r.org_id = o.id AND r.state = 'open' AND r.due_at <= now())
   ORDER BY o.id
$$;
REVOKE ALL ON FUNCTION baton.baton_due_organizations() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_due_organizations() TO baton_app;
RESET ROLE;
"""


def upgrade() -> None:
    execute(TABLES)
    execute(
        tenant_tables(TENANT_TABLES)
        + app_grants(TENANT_TABLES)
        + lookup_policies("baton_resolver", "resolver_read", ["handoffs", "requests"])
        + foreign_keys(
            "handoffs",
            [
                ("project_id", "projects"),
                ("sender_session_id", "sessions"),
                ("sender_team_id", "teams"),
                ("receiver_session_id", "sessions"),
                ("receiver_member_id", "members"),
                ("receiver_agent_id", "agents"),
                ("receiver_team_id", "teams"),
                ("decided_by_member_id", "members"),
                ("accepting_session_id", "sessions"),
                ("decline_reason_text_id", "texts"),
            ],
        )
        + foreign_keys("claims", [("carried_by_handoff_id", "handoffs")])
        + foreign_keys(
            "requests",
            [
                ("project_id", "projects"),
                ("from_session_id", "sessions"),
                ("from_agent_id", "agents"),
                ("to_member_id", "members"),
                ("to_team_id", "teams"),
                ("to_agent_id", "agents"),
                ("text_id", "texts"),
                ("answered_by_member_id", "members"),
                ("answered_by_agent_id", "agents"),
                ("answer_text_id", "texts"),
            ],
        )
        + foreign_keys("inbox_items", [("project_id", "projects"), ("taken_by_member_id", "members")])
    )
    execute(DUE_ORGANIZATIONS)


def downgrade() -> None:
    forward_only()
