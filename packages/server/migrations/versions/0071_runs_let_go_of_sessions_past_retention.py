# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md, "Retention, partitions and erasure" (sessions).
"""A run lets go of an ended session past the retention, as handoffs and run steps do (D573; the processing notice
keeps sessions no longer than the journal).

Phase: expand; nothing to contract. A run's session becomes optional and the session retention lets go of it; the
running server still writes a session for every run it starts.

Revision 0057 kept every ended session a run named, because ``Run.session`` was required, so the sessions of every
run outlived the organization's retention for good. ``Run.session`` may be null (D573), and a run now follows the
rule handoffs and run steps follow: its session stays while the run changed since the cutoff, because its journal
entries still name the session and state verification compares the run's session; a run unchanged since before the
cutoff lets go of it and keeps its owner, state and goal.

1. **``progress_runs.session_id``** drops ``NOT NULL``. It changes the catalog only: no row is read or rewritten, and
   the lock it takes is held for the catalog change alone. ``progress_runs_history.session_id`` is nullable already
   (revision 0027 drops ``NOT NULL`` on every history column outside the key), so a later version of a run without a
   session goes to history as it is, and the version a retention batch replaces keeps its session there.
2. **``baton.baton_sessions_apply_retention(p_org uuid, p_limit integer)``** is replaced with the same signature,
   answer and grants, from revision 0058's text with two changes: a run that names the session keeps it only when it
   changed since the cutoff (``r.sys_from_at >= cutoff``, as the run steps and handoffs), and the tracked updates set
   ``progress_runs.session_id`` to null, so the run's earlier version goes to history and the caller's
   ``retention.state_removed`` entry and position cover it. ``progress_runs_session_id_ref_ix`` (revision 0057) still
   serves the probe and the foreign key check; it stays whole, as the runs a batch lets go of are few beside the runs
   that name a session.

The revision locks ``progress_runs`` in ``ACCESS EXCLUSIVE`` mode with ``NOWAIT``, retried every 50 ms for at most 30
seconds: while a transaction of the running version holds a run, the revision waits without a queued lock request,
so reads and writes of runs go on meanwhile instead of waiting behind it.

Rollout: a server of the previous version reads a run without a session only once a nightly batch has run on this
revision; the execution code that reads it as optional ships with this revision.

Forward fix: a later revision replaces the function again (``CREATE OR REPLACE``, same signature); the columns stay
nullable, since rows without a session may exist by then.

Revision ID: 0071
Revises: 0070
Create Date: 2026-12-24
"""

from baton_ddl import execute, forward_only

revision = "0071"
down_revision = "0070"
branch_labels = None
depends_on = None

OPTIONAL_SESSION = r"""
-- The lock first, with NOWAIT: a busy table releases what the attempt took (the block's savepoint), and no request
-- queues behind a lock the revision waits for.
DO $locks$
DECLARE
  give_up timestamptz := clock_timestamp() + interval '30 seconds';
BEGIN
  LOOP
    BEGIN
      LOCK TABLE baton.progress_runs IN ACCESS EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0071 found progress_runs busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
ALTER TABLE baton.progress_runs ALTER COLUMN session_id DROP NOT NULL;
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
    execute(OPTIONAL_SESSION)
    execute(RETENTION)


def downgrade() -> None:
    forward_only()
