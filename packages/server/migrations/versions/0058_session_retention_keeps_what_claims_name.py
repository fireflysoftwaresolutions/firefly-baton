# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md, "Retention, partitions and erasure" (sessions).
"""Ended sessions' retention keeps a session while a claim or another session's activity names one of its lanes or
activities (the Code reviewer's review of revision 0057).

Phase: expand; nothing to contract. ``baton.baton_sessions_apply_retention(p_org uuid, p_limit integer)`` is replaced
with the same signature, answer and grants; the running server calls it as before.

Revision 0057 skipped a session only when a claim named it as holder (``claims.holder_session_id``). A claim also
names a lane (``holder_lane_id``) and an activity (``activity_id``), with no delete action: an activity claim can be
held by another session, and a parked claim keeps its resource once its session ended. An activity of another
session can name one of the session's lanes (``activities.lane_id``). The batch, the organization's oldest 1,000
sessions, then failed on ``claims_activity_id_fk`` (or the lane's key) every night, and the organization's session
retention never moved. Now a session also stays while a claim names one of its activities or lanes, or another
session's activity names one of its lanes. Each check is a probe per candidate session (``OFFSET 0``): its
activities or lanes on ``activities_session_id_ref_ix`` or ``lanes_session_id_ref_ix``, then, for each of them,
``claims_activity_id_ref_ix``, ``claims_holder_lane_id_ref_ix`` or ``activities_lane_id_ref_ix`` (all of revision
0057). Written as plain anti joins, the planner read the claims whole for every candidate on the NFR-6 data set (it
has no lanes or activities), or hashed sessions and progress_runs whole; probed, a batch of 1,000 sessions took 0.80 s
there (0.81 s at 0057) and its selection 14 ms with 120,000 lanes and 240,000 activities added. Claims end and the
30-day cleanup removes them, and the other session's activities go with that session, so the session goes in a later
night.

A correction to revision 0057's text: the records that stay set their references to null as tracked changes, and
history keeps the versions that named the session, except for checks, plan revisions, run messages and run step
checkpoints, which are insert-only and have no history table: their earlier reference to the session, its lane or
its activity is not kept (the journal entries that recorded them still name it).

Revision ID: 0058
Revises: 0057
Create Date: 2026-12-23
"""

from baton_ddl import execute, forward_only

revision = "0058"
down_revision = "0057"
branch_labels = None
depends_on = None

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
  SELECT array_agg(x.id) INTO v_sessions FROM (
    SELECT s.id FROM baton.sessions s
     WHERE s.org_id = p_org AND s.state = 'ended' AND s.ended_at < cutoff
       AND NOT EXISTS (SELECT 1 FROM baton.progress_runs r WHERE r.org_id = p_org AND r.session_id = s.id)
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
    execute(RETENTION)


def downgrade() -> None:
    forward_only()
