# The DDL follows docs/architecture/data-model.md, "Coordination" (a work item lock's last renewal).
"""A work item lock says when it was last renewed (AC-329): the contract's ``lock.last_renewed_at``.

Phase: expand; nothing to contract. The running version writes no renewal time; the server that sets it on each
renewal ships with this revision.

1. **``claims.last_renewed_at``** (``timestamptz``, nullable), in ``claims_history`` too: the database time a member
   lock's latest renewal counted its lease end from; null for a lock never renewed and for every other claim. Only the
   catalog changes: no row is rewritten and no version ends. History gets the type alone, so an as_of read of a lock
   keeps the renewal it had then.

No index: nothing reads claims by their last renewal; a lock is read by its item and its holder.

The revision first locks ``claims`` and its history in ``ACCESS EXCLUSIVE`` mode with ``NOWAIT``, retried every 50 ms
for at most 30 seconds: while a transaction of the running version writes a claim, the revision waits without a queued
lock request, so reads and writes of claims go on meanwhile. Row-level security, the policies and the grants of
``claims`` stay as they are.

Forward fix: a column that proves wrong is left unused and dropped by a later contract revision once no server reads
it.

Revision ID: 0081
Revises: 0080
Create Date: 2026-12-24
"""

from baton_ddl import Column, execute, forward_only, tracked_columns

revision = "0081"
down_revision = "0080"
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
      LOCK TABLE baton.claims, baton.claims_history IN ACCESS EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0081 found claims busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

LAST_RENEWED = tracked_columns("claims", [Column("last_renewed_at", "timestamptz")])


def upgrade() -> None:
    # Reviewed 2026-12-24: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + LAST_RENEWED)


def downgrade() -> None:
    forward_only()
