# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md, "Ledger" (activity_retention_floors) and "Retention, partitions and
# erasure" (sessions, active_intervals).
"""Each organization keeps the furthest cutoff its retention of ended sessions and active intervals applied, so a read
of activity never sums a month that retention began removing, whatever the retention or a legal hold says later.

Phase: expand; nothing to contract. The running version neither reads nor writes the new table; the server that
raises the floor in the maintenance cleanup and reads it in the accounting reads ships with this revision.

1. **``activity_retention_floors``**: one row per organization, its ``cutoff`` the furthest any retention of its ended
   sessions or active intervals applied, and ``raised_at`` when it last moved. A retention raises it to the cutoff it
   applies in the unit that removes, never lowers it (``greatest``), so raising ``retention_months`` or setting a
   legal hold later never moves it back. Row-level security as every tenant table; the runtime role reads, inserts
   and updates (the hourly ``active_intervals`` cleanup runs as it); the read-only role reads. No foreign key to
   ``organizations``, which are never deleted: the revision takes no lock on a table the running version writes.
2. **``baton.baton_sessions_apply_retention(p_org uuid, p_limit integer)``** is replaced with the same signature,
   answer and grants, from revision 0071's text with one change: once it has its cutoff and no legal hold stops it,
   it raises the organization's floor to that cutoff before it chooses the sessions it removes.

Rollout: a server of the previous version runs the old cleanup beside the new function: the function raises the floor
nightly, and the hourly cleanup removes only intervals whose sessions the function's cutoff covers too (the same
expression, now() less retention_months), so the floor never trails what was removed by more than the hour between
them; the new server raises it in the cleanup as well.

Forward fix: a later revision replaces the function again (``CREATE OR REPLACE``, same signature); the table stays,
since floors once recorded are what keeps a removed month refused.

Revision ID: 0086
Revises: 0085
Create Date: 2026-12-25
"""

from baton_ddl import app_grants, execute, forward_only, tenant_tables

revision = "0086"
down_revision = "0085"
branch_labels = None
depends_on = None

TABLE = r"""
CREATE TABLE baton.activity_retention_floors (
  org_id    uuid PRIMARY KEY,
  cutoff    timestamptz NOT NULL,
  raised_at timestamptz NOT NULL DEFAULT now()
);
"""


RETENTION = r"""
CREATE OR REPLACE FUNCTION baton.baton_sessions_apply_retention(p_org uuid, p_limit integer)
  RETURNS TABLE (removed integer, cutoff timestamptz)
  LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp
  SET lock_timeout = '2s' AS $$
DECLARE
  org record;
  v_sessions uuid[];
  v_lanes uuid[];
  v_activities uuid[];
BEGIN
  IF p_org IS NULL OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 5000 THEN
    RAISE EXCEPTION 'an organization and a limit of 1 to 5,000 sessions are required' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  IF nullif(current_setting('baton.org_id', true), '')::uuid IS DISTINCT FROM p_org THEN
    RAISE EXCEPTION 'baton.org_id must be the organization whose sessions are removed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT o.legal_hold, o.retention_months INTO org FROM baton.organizations o WHERE o.id = p_org FOR SHARE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'unknown organization' USING ERRCODE = 'no_data_found';
  END IF;
  cutoff := now() - make_interval(months => org.retention_months);
  IF org.legal_hold THEN
    removed := 0;
    RETURN NEXT;
    RETURN;
  END IF;
  -- the floor first, in this unit: the furthest cutoff applied, never lowered, so a month this run may begin to
  -- remove stays refused to the accounting reads whatever the retention or a legal hold says later
  INSERT INTO baton.activity_retention_floors AS f (org_id, cutoff) VALUES (p_org, cutoff)
  ON CONFLICT (org_id) DO UPDATE SET cutoff = EXCLUDED.cutoff, raised_at = now() WHERE f.cutoff < EXCLUDED.cutoff;
  SELECT array_agg(x.id) INTO v_sessions FROM (
    SELECT s.id FROM baton.sessions s
     WHERE s.org_id = p_org AND s.state = 'ended' AND s.ended_at < cutoff
       AND NOT EXISTS (SELECT 1 FROM baton.progress_runs r WHERE r.org_id = p_org AND r.session_id = s.id AND r.sys_from_at >= cutoff)
       AND NOT EXISTS (SELECT 1 FROM baton.claims c WHERE c.org_id = p_org AND c.holder_session_id = s.id)
       -- a claim that names one of its activities (an activity claim another session holds; a parked claim, which
       -- keeps its resource) or one of its lanes, and another session's activity in one of its lanes: none of them
       -- lets go of what it names, so the session stays with its lanes and activities until they are gone. Each is a
       -- probe per candidate (OFFSET 0), the claims and activities by what they name: flattened into anti joins, the
       -- planner read the claims whole for every candidate, or turned the selection into hash joins over sessions
       -- and progress_runs (138 ms against 4 ms on the NFR-6 data set)
       AND NOT EXISTS (SELECT 1 FROM baton.activities a WHERE a.org_id = p_org AND a.session_id = s.id
                          AND EXISTS (SELECT 1 FROM baton.claims c WHERE c.org_id = p_org AND c.activity_id = a.id OFFSET 0)
                       OFFSET 0)
       AND NOT EXISTS (SELECT 1 FROM baton.lanes l WHERE l.org_id = p_org AND l.session_id = s.id
                          AND (EXISTS (SELECT 1 FROM baton.claims c WHERE c.org_id = p_org AND c.holder_lane_id = l.id OFFSET 0)
                               OR EXISTS (SELECT 1 FROM baton.activities a
                                           WHERE a.org_id = p_org AND a.lane_id = l.id AND a.session_id <> s.id OFFSET 0))
                       OFFSET 0)
       AND NOT EXISTS (SELECT 1 FROM baton.run_steps t WHERE t.org_id = p_org AND t.session_id = s.id AND t.sys_from_at >= cutoff)
       AND NOT EXISTS (SELECT 1 FROM baton.handoffs h WHERE h.org_id = p_org AND h.sender_session_id = s.id AND h.sys_from_at >= cutoff)
       AND NOT EXISTS (SELECT 1 FROM baton.handoffs h WHERE h.org_id = p_org AND h.receiver_session_id = s.id AND h.sys_from_at >= cutoff)
       AND NOT EXISTS (SELECT 1 FROM baton.handoffs h WHERE h.org_id = p_org AND h.accepting_session_id = s.id AND h.sys_from_at >= cutoff)
     ORDER BY s.ended_at, s.id
     LIMIT p_limit
     FOR UPDATE OF s SKIP LOCKED) x;
  IF v_sessions IS NULL THEN
    removed := 0;
    RETURN NEXT;
    RETURN;
  END IF;
  SELECT array_agg(l.id) INTO v_lanes FROM baton.lanes l WHERE l.org_id = p_org AND l.session_id = ANY (v_sessions);
  SELECT array_agg(a.id) INTO v_activities FROM baton.activities a WHERE a.org_id = p_org AND a.session_id = ANY (v_sessions);
  v_lanes := coalesce(v_lanes, '{}');
  v_activities := coalesce(v_activities, '{}');

  -- the records that stay let go of the session, its lanes and its activities: tracked changes, whose history keeps
  -- the versions that named them, but for checks, plan revisions, run messages and run step checkpoints, which are
  -- insert-only and have no history: their reference is set to null in place
  UPDATE baton.results SET session_id = NULL WHERE org_id = p_org AND session_id = ANY (v_sessions);
  UPDATE baton.results SET lane_id = NULL WHERE org_id = p_org AND lane_id = ANY (v_lanes);
  UPDATE baton.results SET activity_id = NULL WHERE org_id = p_org AND activity_id = ANY (v_activities);
  UPDATE baton.approvals SET approver_session_id = NULL WHERE org_id = p_org AND approver_session_id = ANY (v_sessions);
  UPDATE baton.checks SET ran_by_session_id = NULL WHERE org_id = p_org AND ran_by_session_id = ANY (v_sessions);
  UPDATE baton.comments SET session_id = NULL WHERE org_id = p_org AND session_id = ANY (v_sessions);
  UPDATE baton.decisions SET asked_by_session_id = NULL WHERE org_id = p_org AND asked_by_session_id = ANY (v_sessions);
  UPDATE baton.decisions SET asked_by_lane_id = NULL WHERE org_id = p_org AND asked_by_lane_id = ANY (v_lanes);
  UPDATE baton.handoffs SET sender_session_id = NULL WHERE org_id = p_org AND sender_session_id = ANY (v_sessions);
  UPDATE baton.handoffs SET receiver_session_id = NULL WHERE org_id = p_org AND receiver_session_id = ANY (v_sessions);
  UPDATE baton.handoffs SET accepting_session_id = NULL WHERE org_id = p_org AND accepting_session_id = ANY (v_sessions);
  UPDATE baton.plan_revisions SET session_id = NULL WHERE org_id = p_org AND session_id = ANY (v_sessions);
  UPDATE baton.progress_runs SET session_id = NULL WHERE org_id = p_org AND session_id = ANY (v_sessions);
  UPDATE baton.requests SET from_session_id = NULL WHERE org_id = p_org AND from_session_id = ANY (v_sessions);
  UPDATE baton.run_messages SET from_session_id = NULL WHERE org_id = p_org AND from_session_id = ANY (v_sessions);
  UPDATE baton.run_messages SET from_lane_id = NULL WHERE org_id = p_org AND from_lane_id = ANY (v_lanes);
  UPDATE baton.run_messages SET to_lane_id = NULL WHERE org_id = p_org AND to_lane_id = ANY (v_lanes);
  UPDATE baton.run_steps SET session_id = NULL WHERE org_id = p_org AND session_id = ANY (v_sessions);
  UPDATE baton.run_steps SET assignee_lane_id = NULL WHERE org_id = p_org AND assignee_lane_id = ANY (v_lanes);
  UPDATE baton.run_step_checkpoints SET session_id = NULL WHERE org_id = p_org AND session_id = ANY (v_sessions);
  UPDATE baton.run_step_checkpoints SET activity_id = NULL WHERE org_id = p_org AND activity_id = ANY (v_activities);
  UPDATE baton.tokens SET session_id = NULL WHERE org_id = p_org AND session_id = ANY (v_sessions) AND kind <> 'session';
  UPDATE baton.sessions SET forked_from_session_id = NULL WHERE org_id = p_org AND forked_from_session_id = ANY (v_sessions);

  -- the rows that are only the session's, past the retention as the session is: no history copy
  PERFORM set_config('baton.journal_maintenance', 'on', true);
  DELETE FROM baton.tokens WHERE org_id = p_org AND session_id = ANY (v_sessions) AND kind = 'session';
  DELETE FROM baton.console_sessions WHERE org_id = p_org AND baton_session_id = ANY (v_sessions);
  DELETE FROM baton.lesson_recall_marks WHERE org_id = p_org AND session_id = ANY (v_sessions);
  DELETE FROM baton.status_blocks WHERE org_id = p_org AND session_id = ANY (v_sessions);
  DELETE FROM baton.session_log_lines WHERE org_id = p_org AND session_id = ANY (v_sessions);
  DELETE FROM baton.client_events WHERE org_id = p_org AND session_id = ANY (v_sessions);
  DELETE FROM baton.active_intervals WHERE org_id = p_org AND (session_id = ANY (v_sessions) OR activity_id = ANY (v_activities));
  DELETE FROM baton.activities WHERE org_id = p_org AND id = ANY (v_activities);
  DELETE FROM baton.lanes WHERE org_id = p_org AND id = ANY (v_lanes);
  DELETE FROM baton.sessions WHERE org_id = p_org AND id = ANY (v_sessions);
  GET DIAGNOSTICS removed = ROW_COUNT;
  PERFORM set_config('baton.journal_maintenance', 'off', true);
  RETURN NEXT;
END $$;
REVOKE ALL ON FUNCTION baton.baton_sessions_apply_retention(uuid, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_sessions_apply_retention(uuid, integer) TO baton_app;
"""


def upgrade() -> None:
    # Reviewed 2026-12-25: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(
        TABLE
        + tenant_tables(["activity_retention_floors"])
        + app_grants(["activity_retention_floors"], "SELECT, INSERT, UPDATE")
        + RETENTION
    )


def downgrade() -> None:
    forward_only()
