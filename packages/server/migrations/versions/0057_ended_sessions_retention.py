# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md, "Retention, partitions and erasure" (sessions).
"""Ended sessions follow the organization's journal retention (D548, D573): a daily batch removes the sessions that
ended before the cutoff, with the rows that are only theirs, and lets go of them in the records that stay.

Phase: expand; nothing to contract. The running version never deletes a session; the function is new and only the
job that ships with this revision calls it.

1. **``baton.baton_sessions_apply_retention(p_org uuid, p_limit integer)``** returns the sessions it removed and the
   cutoff (``now()`` less the organization's ``retention_months``), for the organization the transaction set, as the
   owner. It reads the organization ``FOR SHARE``, so a legal hold committed while the batch runs waits for it and a
   held organization removes nothing. A batch is at most ``p_limit`` (1 to 5,000) sessions ended before the cutoff,
   oldest first (``sessions_ended_ix``), locked ``FOR UPDATE SKIP LOCKED``. A session stays while a run names it
   (``Run.session`` is required, D573), while a claim names it (the 30-day cleanup removes those first), and while
   a handoff or a run step that names it changed since the cutoff: their journal entries still name the session
   and state verification compares them. For the rest:

   - the records that stay let go of the session, its lanes and its activities: results, approvals, checks,
     comments, decisions, handoffs, plan revisions, requests, run messages, run steps, run step checkpoints, the
     tokens of other kinds that name it and sessions forked from it set the reference to null, as tracked changes
     (their earlier versions go to history, and the caller's ``retention.state_removed`` entry and position cover
     them);
   - the rows that are only the session's go: its session tokens (a session token names its session, 12 hours at
     most), console session links, lesson recall marks, status blocks, session log lines, client events, active
     intervals, notices (by cascade), activities and lanes, then the session; with ``baton.journal_maintenance`` on,
     so none of them is copied to history: they are past the retention, as the session's own earlier versions are.

   It waits at most 2 s for a lock (``lock_timeout``, set on the function), and the call is one statement of the
   runtime role, so its 5-second ``statement_timeout`` bounds the batch: 1,000 sessions took about 0.14 s on the
   NFR-6 data set. ``baton_app`` alone may execute it.
2. **Indexes** for the batch and for the foreign key checks of its deletes, each built concurrently after the
   commit: the ended sessions by end (``sessions_ended_ix``), and every column that names a session, a lane, an
   activity or a token and had no index a check could use (partial on ``IS NOT NULL`` where the column may be null). Without
   them each deleted row's check reads the whole referencing table.
3. **``device_authorizations_age_ix``** (``expires_at``): the hourly cleanup of device sign-ins reads the requests a
   day past their expiry on it, every status, where the table's only other ``expires_at`` index covers the pending
   ones; a burst of sign-ins no longer makes it a scan.

Revision ID: 0057
Revises: 0056
Create Date: 2026-12-23
"""

from baton_ddl import ConcurrentIndex, execute, forward_only

revision = "0057"
down_revision = "0056"
branch_labels = None
depends_on = None

RETENTION = r"""
CREATE FUNCTION baton.baton_sessions_apply_retention(p_org uuid, p_limit integer)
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

  -- the records that stay let go of the session, its lanes and its activities (tracked changes: history keeps the
  -- versions that named them)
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


def _named(table: str, column: str, nullable: bool = True) -> ConcurrentIndex:
    return ConcurrentIndex(
        f"{table}_{column}_ref_ix", table, f"(org_id, {column})", f"{column} IS NOT NULL" if nullable else None
    )


CONCURRENT_INDEXES = (
    ConcurrentIndex("sessions_ended_ix", "sessions", "(org_id, ended_at, id)", "state = 'ended'"),
    ConcurrentIndex("device_authorizations_age_ix", "device_authorizations", "(expires_at)"),
    # what names a session
    _named("approvals", "approver_session_id"),
    _named("checks", "ran_by_session_id"),
    _named("claims", "holder_session_id"),
    _named("comments", "session_id"),
    _named("console_sessions", "baton_session_id", nullable=False),
    _named("decisions", "asked_by_session_id"),
    _named("handoffs", "sender_session_id"),
    _named("handoffs", "receiver_session_id"),
    _named("handoffs", "accepting_session_id"),
    _named("lanes", "session_id", nullable=False),
    _named("activities", "session_id", nullable=False),
    _named("plan_revisions", "session_id"),
    _named("progress_runs", "session_id", nullable=False),
    _named("requests", "from_session_id"),
    _named("run_messages", "from_session_id"),
    _named("run_steps", "session_id"),
    _named("run_step_checkpoints", "session_id"),
    _named("session_log_lines", "session_id"),
    _named("session_notices", "session_id", nullable=False),
    _named("sessions", "forked_from_session_id"),
    _named("tokens", "session_id"),
    # what names a token, for the checks of the session tokens' deletes
    _named("tokens", "family_id", nullable=False),
    _named("tokens", "successor_token_id"),
    _named("tokens", "rotated_from_token_id"),
    # what names a lane
    _named("activities", "lane_id"),
    _named("claims", "holder_lane_id"),
    _named("decisions", "asked_by_lane_id"),
    _named("results", "lane_id"),
    _named("run_messages", "from_lane_id"),
    _named("run_messages", "to_lane_id"),
    _named("run_steps", "assignee_lane_id"),
    # what names an activity
    _named("active_intervals", "activity_id"),
    _named("claims", "activity_id"),
)


def upgrade() -> None:
    execute(RETENTION)


def downgrade() -> None:
    forward_only()
