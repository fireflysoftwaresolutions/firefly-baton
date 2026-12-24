# The DDL follows docs/architecture/data-model.md, "Plans, runs and steps" (a decision's deadline).
"""A decision says by when it is needed: its deadline, which the inbox item of a guided decision ends at.

Phase: expand; nothing to contract. The running version writes no deadline; the server that takes one on
createDecision ships with this revision.

1. **``decisions.due_at``** (``timestamptz``, nullable), in ``decisions_history`` too: the moment the decision is
   needed by; null for one with no deadline. Only the catalog changes: no row is rewritten and no version ends.
   History gets the type alone, so an as_of read of a decision keeps its deadline.

No index: nothing reads decisions by their deadline; a decision is read by id, by its run and by its addressee.

The revision first locks ``decisions`` and its history in ``ACCESS EXCLUSIVE`` mode with ``NOWAIT``, retried every
50 ms for at most 30 seconds: while a transaction of the running version writes a decision, the revision waits
without a queued lock request, so reads and writes of decisions go on meanwhile. Row-level security, the policies
and the grants of ``decisions`` stay as they are.

Forward fix: a column that proves wrong is left unused and dropped by a later contract revision once no server reads
it.

Revision ID: 0073
Revises: 0072
Create Date: 2026-12-24
"""

from baton_ddl import Column, execute, forward_only, tracked_columns

revision = "0073"
down_revision = "0072"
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
      LOCK TABLE baton.decisions, baton.decisions_history IN ACCESS EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0073 found decisions busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

DEADLINE = tracked_columns("decisions", [Column("due_at", "timestamptz")])


def upgrade() -> None:
    # Reviewed 2026-12-24: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + DEADLINE)


def downgrade() -> None:
    forward_only()
