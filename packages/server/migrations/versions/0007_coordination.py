# ruff: noqa: E501
# The DDL is the text of docs/architecture/data-model.md, kept line for line.
"""Coordination: claims and their patterns.

Phase: expand. The scope key of a claim is checked against its scope, so a code path that computed it differently
from the advisory lock key cannot store a claim the lock does not serialize. claim_patterns.live mirrors the claim's
state through two triggers, so the candidate index holds only granted and waiting claims.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-21
"""

from baton_ddl import app_grants, execute, foreign_keys, forward_only, lookup_policies, tenant_tables

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

TABLES = r"""
CREATE TABLE claims (
  org_id             uuid NOT NULL REFERENCES organizations (id),
  id                 uuid NOT NULL,
  kind               text NOT NULL CHECK (kind IN ('path', 'doc', 'named', 'item', 'activity')),
  scope              text NOT NULL,                       -- claims.md "Scopes and lock keys"
  scope_key          bigint NOT NULL,                     -- hashtextextended('baton:claim-scope:'||org||':'||scope, 0)
  project_id         uuid,                                -- the project whose policy and visibility apply
  lease_class        text NOT NULL CHECK (lease_class IN ('session', 'member')),
  holder_session_id  uuid,                                -- session-bound holder; for locks, the starting session
  holder_member_id   uuid,                                -- the member (always set except service-account sessions)
  holder_service_account_id uuid,
  holder_lane_id     uuid,
  mode               text NOT NULL CHECK (mode IN ('exclusive', 'shared', 'intent')),
  state              text NOT NULL CHECK (state IN ('waiting', 'granted', 'released', 'expired', 'transferred', 'broken', 'denied')),
  source_id          uuid,                                -- kind 'path'
  branch_scope       text NOT NULL DEFAULT '**',          -- kind 'path'
  branch_key         text NOT NULL DEFAULT '**',
  doc_uri            text,                                -- kind 'doc', normalized
  named_key          text CHECK (char_length(named_key) BETWEEN 3 AND 200),  -- kind 'named': 'kind:name'
  item_id            uuid,                                -- kind 'item'
  activity_id        uuid,                                -- kind 'activity'
  reason_text_id     uuid,
  auto               boolean NOT NULL DEFAULT false,
  created_via        text NOT NULL CHECK (created_via IN ('hook', 'git_hook', 'mcp', 'cli', 'console', 'api', 'queue', 'handoff', 'import')),
  fencing_token      bigint,
  requested_at       timestamptz NOT NULL DEFAULT now(),
  queued_at          timestamptz,
  wait_until         timestamptz,
  granted_at         timestamptz,
  hold_until         timestamptz,                         -- session-bound: granted_at + max hold
  lease_end          timestamptz,                         -- member-bound only
  linked_branch      text,                                -- member-bound locks
  carried_by_handoff_id uuid,
  ended_at           timestamptz,
  ended_reason       text CHECK (ended_reason IN ('released', 'session_end', 'lease', 'max_hold', 'handoff_window', 'wait_time', 'withdrawn', 'broken', 'transferred', 'returned', 'denied', 'queue_full', 'member_removed', 'device_lost', 'token_revoked', 'item_closed')),
  predecessor_claim_id uuid,
  successor_claim_id uuid,
  version            integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, holder_session_id) REFERENCES sessions (org_id, id),
  FOREIGN KEY (org_id, holder_member_id) REFERENCES members (org_id, id),
  FOREIGN KEY (org_id, source_id) REFERENCES sources (org_id, id),
  FOREIGN KEY (org_id, item_id) REFERENCES work_items (org_id, id),
  FOREIGN KEY (org_id, project_id) REFERENCES projects (org_id, id),
  CHECK (state NOT IN ('granted', 'transferred', 'broken') OR (granted_at IS NOT NULL AND fencing_token IS NOT NULL)),
  CHECK (state <> 'waiting' OR (queued_at IS NOT NULL AND wait_until IS NOT NULL)),
  CHECK ((state IN ('waiting', 'granted')) = (ended_at IS NULL)),
  CHECK (lease_class <> 'session' OR holder_session_id IS NOT NULL),
  CHECK (lease_class <> 'member' OR (kind = 'item' AND holder_member_id IS NOT NULL)),
  CHECK (state <> 'granted' OR lease_class <> 'session' OR hold_until IS NOT NULL),
  CHECK (state <> 'granted' OR lease_class <> 'member' OR lease_end IS NOT NULL),
  CHECK (kind <> 'path' OR source_id IS NOT NULL),
  CHECK (kind <> 'doc' OR doc_uri IS NOT NULL),
  CHECK (kind <> 'named' OR named_key IS NOT NULL),
  CHECK (kind <> 'item' OR item_id IS NOT NULL),
  CHECK (kind <> 'activity' OR activity_id IS NOT NULL),
  CONSTRAINT claims_scope_key_ck CHECK (scope_key = hashtextextended('baton:claim-scope:' || org_id::text || ':' || scope, 0))
);
CREATE UNIQUE INDEX claims_fencing_uq ON claims (fencing_token) WHERE fencing_token IS NOT NULL;
CREATE INDEX claims_scope_live_ix ON claims (org_id, scope_key, state, queued_at) WHERE state IN ('granted', 'waiting');
CREATE INDEX claims_session_live_ix ON claims (org_id, holder_session_id) WHERE state IN ('granted', 'waiting');
CREATE INDEX claims_member_live_ix ON claims (org_id, holder_member_id) WHERE state IN ('granted', 'waiting');
CREATE INDEX claims_project_live_ix ON claims (org_id, project_id, kind) WHERE state = 'granted';
CREATE INDEX claims_hold_due_ix ON claims (hold_until) WHERE state = 'granted' AND lease_class = 'session';
CREATE INDEX claims_lock_due_ix ON claims (lease_end) WHERE state = 'granted' AND lease_class = 'member';
CREATE INDEX claims_wait_due_ix ON claims (wait_until) WHERE state = 'waiting';
CREATE INDEX claims_carried_ix ON claims (org_id, carried_by_handoff_id) WHERE carried_by_handoff_id IS NOT NULL;
CREATE INDEX claims_doc_ix ON claims (org_id, doc_uri text_pattern_ops) WHERE kind = 'doc' AND state IN ('granted', 'waiting');
CREATE INDEX claims_item_ix ON claims (org_id, item_id) WHERE kind = 'item' AND state IN ('granted', 'waiting');
CREATE INDEX claims_ended_ix ON claims (ended_at) WHERE ended_at IS NOT NULL;      -- 30-day cleanup

CREATE TABLE claim_patterns (
  org_id       uuid NOT NULL,
  claim_id     uuid NOT NULL,
  ord          smallint NOT NULL CHECK (ord BETWEEN 0 AND 199),   -- up to 100 requested, plus move extensions
  source_id    uuid NOT NULL,
  pattern      text NOT NULL CHECK (char_length(pattern) BETWEEN 1 AND 4096),
  pattern_key  text NOT NULL COLLATE "C",
  prefix_key   text NOT NULL COLLATE "C",          -- '' for root-like patterns
  is_literal   boolean NOT NULL,
  exempt_exact boolean NOT NULL DEFAULT false,     -- explicit literal claim on an exempt path
  live         boolean NOT NULL DEFAULT true,      -- mirrors claims.state IN ('granted','waiting'); same transaction
  PRIMARY KEY (org_id, claim_id, ord),
  FOREIGN KEY (org_id, claim_id) REFERENCES claims (org_id, id) ON DELETE CASCADE
);
CREATE INDEX claim_patterns_candidates_ix ON claim_patterns (org_id, source_id, prefix_key) WHERE live;
"""

TRIGGERS = r"""
-- A pattern row starts live only when its claim is granted or waiting: patterns of a denied claim never enter the
-- candidate index.
CREATE FUNCTION baton.claim_patterns_live_on_insert() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
BEGIN
  SELECT c.state IN ('granted', 'waiting') INTO NEW.live
    FROM baton.claims c WHERE c.org_id = NEW.org_id AND c.id = NEW.claim_id;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION baton.claim_patterns_live_on_insert() FROM PUBLIC;
CREATE TRIGGER claim_patterns_live_on_insert BEFORE INSERT ON baton.claim_patterns
  FOR EACH ROW EXECUTE FUNCTION baton.claim_patterns_live_on_insert();

-- When a claim ends, its patterns leave the candidate index in the same transaction.
CREATE FUNCTION baton.claim_patterns_follow_state() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
BEGIN
  IF NEW.state NOT IN ('granted', 'waiting') AND OLD.state IN ('granted', 'waiting') THEN
    UPDATE baton.claim_patterns SET live = false WHERE org_id = NEW.org_id AND claim_id = NEW.id AND live;
  END IF;
  RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION baton.claim_patterns_follow_state() FROM PUBLIC;
CREATE TRIGGER claim_patterns_follow_state AFTER UPDATE OF state ON baton.claims
  FOR EACH ROW EXECUTE FUNCTION baton.claim_patterns_follow_state();
"""


def upgrade() -> None:
    execute(TABLES)
    execute(
        tenant_tables(["claims", "claim_patterns"])
        + app_grants(["claims", "claim_patterns"])
        + lookup_policies("baton_resolver", "resolver_read", ["claims"])
        + foreign_keys(
            "claims",
            [
                ("activity_id", "activities"),
                ("holder_lane_id", "lanes"),
                ("holder_service_account_id", "service_accounts"),
                ("reason_text_id", "texts"),
            ],
        )
        + foreign_keys("claim_patterns", [("source_id", "sources")])
    )
    execute(TRIGGERS)


def downgrade() -> None:
    forward_only()
