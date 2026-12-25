# The DDL follows docs/architecture/data-model.md, "Plans, runs and steps" (run_steps).
"""A run step keeps its first close, so the accounting reads count a reopened step in the month it first closed
(C-SN-07, ADR 0058).

Phase: expand; nothing to contract. The running version writes no first close; the server that writes it on a step's
first close, keeps it through a reopen, and reads the estimates' months by it ships with this revision.

1. **``run_steps.first_closed_at``** (``timestamptz``, nullable), in ``run_steps_history`` too: when the step first
   closed (done, skipped or unverified); a reopen, a resume or a transition that sends the run back to the step
   clears ``closed_at`` and leaves it. Only the catalog changes: no row is rewritten and no version ends. History gets
   the type alone, so an as_of read of a step keeps the first close it had then.

No backfill. A step closed before this revision has a null first close and its ``closed_at`` is that close, unless
it was reopened before the revision (that first close only the journal keeps). The reads take
``coalesce(first_closed_at, closed_at)`` as a step's first close, and the server copies ``closed_at`` into
``first_closed_at`` before a reopen clears it, so no step's close is lost and no row of the table is written here.

No index. The estimates read a month's steps through the project's runs and each run's steps
(``progress_runs_project_id_ix``, ``run_steps (org_id, run_id, number)``) and count a kind's samples the same way
and through ``progress_runs_calibration_ix``: 3 to 5 ms on PostgreSQL 17 with 8,000 runs and 24,000 steps. An index
on ``coalesce(first_closed_at, closed_at)`` is never used there: under row-level security the planner keeps the
expression out of index conditions (EXPLAIN as ``baton_app``), so an index of the first close needs a plain column
that every closed step fills, which takes a backfill.

The revision first locks ``run_steps`` and its history in ``ACCESS EXCLUSIVE`` mode with ``NOWAIT``, retried every
50 ms for at most 30 seconds: while a transaction of the running version writes a step, the revision waits without a
queued lock request, so reads and writes of steps go on meanwhile. Row-level security, the policies and the grants
of ``run_steps`` stay as they are.

Forward fix: a column that proves wrong is left unused and dropped by a later contract revision once no server reads
it; a server that stops writing it reads every step's first close from ``closed_at`` again.

Revision ID: 0084
Revises: 0083
Create Date: 2026-12-25
"""

from baton_ddl import Column, execute, forward_only, tracked_columns

revision = "0084"
down_revision = "0083"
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
      LOCK TABLE baton.run_steps, baton.run_steps_history IN ACCESS EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0084 found run_steps busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

FIRST_CLOSE = tracked_columns("run_steps", [Column("first_closed_at", "timestamptz")])


def upgrade() -> None:
    # Reviewed 2026-12-25: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + FIRST_CLOSE)


def downgrade() -> None:
    forward_only()
