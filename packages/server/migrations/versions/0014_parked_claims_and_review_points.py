# ruff: noqa: E501
# The DDL is the text of docs/architecture/data-model.md, kept line for line.
"""Parked claims after an accepted handoff, and the review points of the build.

Phase: expand; nothing to contract. Every change adds a column, a check value, a check, an index or a function,
or narrows a uniqueness the data model always meant (``devices_cloud_uq``):

- claims: lease class ``parked`` (ADR 0029), ``parked_from_handoff_id`` with ``claims_parked_handoff_fk``, the
  parked checks, ``claims_parked_due_ix`` (sweeper) and ``claims_parked_member_ix`` (adoption, claims.md P16);
- handoffs: ``claims_parked_until`` and its check;
- work_items: the check that only a closed item names who closed it;
- plan_revisions: the check that a changed body always has its reason;
- baton_search_documents: ``snippet`` after ``title``, taken from the limited rows only, and the contract's
  order (rank descending, then kind and record id), so the rows kept at the limit are always the same;
- devices_cloud_uq on ``coalesce(member_id, service_account_id)``;
- baton_due_organizations: organizations with a parked claim past its lapse, or a pending handoff whose reminder is due.

Checks are added ``NOT VALID`` and validated in a second statement, so the scan of an existing table holds a
``SHARE UPDATE EXCLUSIVE`` lock that lets reads and writes go on. The indexes are plain ``CREATE INDEX``: pyfly's
migration environment holds one transaction for every revision, where ``CONCURRENTLY`` cannot run, and no
deployment has rows in these tables yet.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-21
"""

from baton_ddl import execute, forward_only

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

PARKED_CLAIMS = r"""
ALTER TABLE baton.claims ADD COLUMN parked_from_handoff_id uuid;   -- parked: the accepted handoff
ALTER TABLE baton.handoffs ADD COLUMN claims_parked_until timestamptz;   -- the latest lapse of the claims an accept parked

ALTER TABLE baton.claims DROP CONSTRAINT claims_lease_class_check;
ALTER TABLE baton.claims ADD CONSTRAINT claims_lease_class_check
  CHECK (lease_class IN ('session', 'member', 'parked')) NOT VALID;
ALTER TABLE baton.claims ADD CONSTRAINT claims_parked_lease_end_ck
  CHECK (state <> 'granted' OR lease_class <> 'parked' OR lease_end IS NOT NULL) NOT VALID;
ALTER TABLE baton.claims ADD CONSTRAINT claims_parked_holder_ck
  CHECK (lease_class <> 'parked' OR (holder_session_id IS NULL AND holder_lane_id IS NULL AND holder_member_id IS NOT NULL
         AND project_id IS NOT NULL AND kind <> 'item' AND parked_from_handoff_id IS NOT NULL
         AND carried_by_handoff_id IS NULL AND hold_until IS NULL AND state NOT IN ('waiting', 'denied'))) NOT VALID;
ALTER TABLE baton.claims ADD CONSTRAINT claims_parked_handoff_ck
  CHECK (parked_from_handoff_id IS NULL OR lease_class = 'parked') NOT VALID;
ALTER TABLE baton.claims ADD CONSTRAINT claims_parked_handoff_fk
  FOREIGN KEY (org_id, parked_from_handoff_id) REFERENCES baton.handoffs (org_id, id) NOT VALID;
ALTER TABLE baton.handoffs ADD CONSTRAINT handoffs_claims_parked_until_ck
  CHECK (claims_parked_until IS NULL OR state = 'accepted') NOT VALID;   -- a split accept also names a session

ALTER TABLE baton.claims VALIDATE CONSTRAINT claims_lease_class_check;
ALTER TABLE baton.claims VALIDATE CONSTRAINT claims_parked_lease_end_ck;
ALTER TABLE baton.claims VALIDATE CONSTRAINT claims_parked_holder_ck;
ALTER TABLE baton.claims VALIDATE CONSTRAINT claims_parked_handoff_ck;
ALTER TABLE baton.claims VALIDATE CONSTRAINT claims_parked_handoff_fk;
ALTER TABLE baton.handoffs VALIDATE CONSTRAINT handoffs_claims_parked_until_ck;

CREATE INDEX claims_parked_due_ix ON baton.claims (lease_end) WHERE state = 'granted' AND lease_class = 'parked';       -- sweeper: lapse
CREATE INDEX claims_parked_member_ix ON baton.claims (org_id, holder_member_id, project_id)
  WHERE state = 'granted' AND lease_class = 'parked';                                                            -- adoption (P16)
"""

REVIEW_CHECKS = r"""
ALTER TABLE baton.work_items ADD CONSTRAINT work_items_closed_by_ck
  CHECK (closed_by_member_id IS NULL OR state IN ('done', 'canceled')) NOT VALID;
ALTER TABLE baton.plan_revisions ADD CONSTRAINT plan_revisions_reason_ck
  CHECK (reason_text_id IS NOT NULL OR NOT body_changed) NOT VALID;   -- a changed body always has its reason
ALTER TABLE baton.work_items VALIDATE CONSTRAINT work_items_closed_by_ck;
ALTER TABLE baton.plan_revisions VALIDATE CONSTRAINT plan_revisions_reason_ck;

-- A service account's active cloud devices have no member: keyed on the member alone, two of one service account
-- in one environment were both allowed. Built under a new name, then swapped, so the rule holds throughout.
CREATE UNIQUE INDEX devices_cloud_owner_uq ON baton.devices (org_id, coalesce(member_id, service_account_id), runner_environment_id)
  WHERE kind = 'cloud' AND status = 'active';
DROP INDEX baton.devices_cloud_uq;
ALTER INDEX baton.devices_cloud_owner_uq RENAME TO devices_cloud_uq;

"""

SEARCH = r"""
SET LOCAL ROLE baton_search;

-- The result columns change order (snippet after title), which CREATE OR REPLACE cannot do: the function is
-- dropped and created again in this transaction, so no caller ever sees it missing.
DROP FUNCTION baton.baton_search_documents(text, uuid[], text[], int);

-- Words, accent-insensitive, ranked; p_projects is the reader's visible project set and is never widened.
-- The inner query ranks and limits in the contract's order (rank, then kind and record id); the snippet is the
-- body's first 200 characters of the kept rows only.
CREATE FUNCTION baton.baton_search_documents(p_query text, p_projects uuid[], p_kinds text[], p_limit int)
  RETURNS TABLE (kind text, record_id uuid, project_id uuid, initiative_id uuid, title text,
                 snippet text, updated_at timestamptz, rank real)
  LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path = pg_catalog, baton, extensions, pg_temp AS $$
  SELECT m.kind, m.record_id, m.project_id, m.initiative_id, m.title, left(m.body, 200), m.updated_at, m.rank
    FROM (SELECT d.kind, d.record_id, d.project_id, d.initiative_id, d.title, d.body, d.updated_at,
                 ts_rank_cd(d.tsv, q.query) AS rank
            FROM baton.search_documents d,
                 websearch_to_tsquery('simple', baton.baton_immutable_unaccent(p_query)) AS q (query)
           WHERE d.org_id = nullif(current_setting('baton.org_id', true), '')::uuid
             AND d.tsv @@ q.query
             AND (d.project_id = ANY (p_projects) OR d.project_id IS NULL)
             AND d.kind = ANY (p_kinds)
           ORDER BY 8 DESC, d.kind, d.record_id
           LIMIT least(greatest(coalesce(p_limit, 20), 1), 100)) AS m
   ORDER BY m.rank DESC, m.kind, m.record_id
$$;
REVOKE ALL ON FUNCTION baton.baton_search_documents(text, uuid[], text[], int) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_search_documents(text, uuid[], text[], int) TO baton_app;
RESET ROLE;
"""

RESOLVER = r"""
SET LOCAL ROLE baton_resolver;

-- The sweeper's list of organizations with something due, now with parked claims past their lapse and pending
-- handoffs whose reminder is due.
CREATE OR REPLACE FUNCTION baton.baton_due_organizations() RETURNS SETOF uuid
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
                  WHERE c.org_id = o.id AND c.state = 'granted' AND c.lease_class = 'parked' AND c.lease_end <= now())
      OR EXISTS (SELECT 1 FROM baton.claims c
                  WHERE c.org_id = o.id AND c.state = 'waiting' AND c.wait_until <= now())
      OR EXISTS (SELECT 1 FROM baton.handoffs h
                  WHERE h.org_id = o.id AND h.state IN ('proposed', 'acknowledged') AND h.expires_at <= now())
      OR EXISTS (SELECT 1 FROM baton.handoffs h
                  WHERE h.org_id = o.id AND h.state IN ('proposed', 'acknowledged') AND h.next_reminder_at <= now())
      OR EXISTS (SELECT 1 FROM baton.requests r
                  WHERE r.org_id = o.id AND r.state = 'open' AND r.due_at <= now())
   ORDER BY o.id
$$;
RESET ROLE;
"""


def upgrade() -> None:
    execute(PARKED_CLAIMS)
    execute(REVIEW_CHECKS)
    execute(SEARCH)
    execute(RESOLVER)


def downgrade() -> None:
    forward_only()
