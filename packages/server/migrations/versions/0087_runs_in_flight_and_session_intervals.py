# The DDL follows docs/architecture/data-model.md, "Execution" (activities, progress_runs), "Ledger" (active_intervals)
# and "Hot queries and their indexes".
"""An activity keeps when it last started or resumed; a project's runs in flight, and a session's intervals around an
event, are read on indexes of their own, in the order their reads take them.

Phase: expand; nothing to contract. No row changes. The running version neither reads nor writes the new column; the
server that writes it ships with this revision. Each index is built concurrently after the revision commits (env.py),
so ``progress_runs`` and ``active_intervals`` stay writable while it builds; neither table is partitioned.

1. **``progress_runs_in_flight_ix``** ``(org_id, project_id, started_at DESC, id) WHERE state IN ('running',
   'blocked')``: a page of a project's running and blocked runs (``RunRepository.list`` with the project and both
   states, newest first by ``(started_at, id)``, 500 a page), which a project's overview, a member's open steps and
   archiving read, and the ids of a project's runs in flight (``RunRepository.in_flight_ids``, an index-only scan).
   Without it a page read every run in flight of the organization on ``progress_runs_live_uq`` ``(org_id,
   session_id)``, kept the project's and sorted them: with 2,000 runs in flight in one project, the overview of
   another project of 4 read 4,008 rows a page (0.23 ms) and a page of the first sorted 2,000 (0.95 ms). On this
   index the first reads its 4 runs (0.016 ms), the second its 501 in order with no sort (0.27 ms).
2. **``active_intervals_session_start_ix``** ``(org_id, session_id, lower(period))``: a session's interval that
   starts at or before an event and the next one (``IntervalStore.around``), read at each event of the session, in
   order and with no sort. Without it each read took the session's intervals whole and sorted them: 23 and 21 ms for
   an event in the middle of a session of 100,000 intervals. Under the tenant policy ``lower(period)`` is not
   leakproof, so the bound on the start stays a filter: a read walks the index from the session's end it starts at
   until an interval passes, 4.6 ms for each of those reads, and at a live event the interval before it is the first
   it reads (0.04 ms) while the one after reads every interval of the session (9.4 ms).
3. **``activities.running_since``** (``timestamptz``, nullable), in ``activities_history`` too: when the activity last
   started or resumed, kept while it is paused or ended; null for every activity stored before this revision. Only
   the catalog changes: no row is rewritten and no version ends.

The revision first locks ``activities`` and its history in ``ACCESS EXCLUSIVE`` mode with ``NOWAIT``, retried every
50 ms for at most 30 seconds: while a transaction of the running version writes an activity, the revision waits
without a queued lock request, so reads and writes of activities go on meanwhile. Row-level security, the policies
and the grants of ``activities`` stay as they are.

Forward fix: an index that proves wrong is replaced by a later revision (``drops`` of a replacement index); a column
that proves wrong is left unused and dropped by a later contract revision once no server reads it.

Revision ID: 0087
Revises: 0086
Create Date: 2026-12-25
"""

from baton_ddl import Column, ConcurrentIndex, execute, forward_only, tracked_columns

revision = "0087"
down_revision = "0086"
branch_labels = None
depends_on = None

LOCKS = r"""
-- The lock first, with NOWAIT; a busy table releases what the attempt took (the savepoint).
DO $locks$
DECLARE
  give_up timestamptz := clock_timestamp() + interval '30 seconds';
BEGIN
  LOOP
    BEGIN
      LOCK TABLE baton.activities, baton.activities_history IN ACCESS EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0087 found activities busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""
RUNNING_SINCE = tracked_columns("activities", [Column("running_since", "timestamptz")])

CONCURRENT_INDEXES = (
    ConcurrentIndex(
        "progress_runs_in_flight_ix",
        "progress_runs",
        "(org_id, project_id, started_at DESC, id)",
        "state IN ('running', 'blocked')",
    ),
    ConcurrentIndex("active_intervals_session_start_ix", "active_intervals", "(org_id, session_id, lower(period))"),
)


def upgrade() -> None:
    """The column in the revision's transaction; the indexes are built after it commits (env.py)."""
    # Reviewed 2026-12-25: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + RUNNING_SINCE)


def downgrade() -> None:
    forward_only()
