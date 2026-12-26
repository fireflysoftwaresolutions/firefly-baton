# The DDL follows docs/architecture/data-model.md, "Handoffs and inbox" (what a handoff carries).
"""A pending handoff keeps naming the claims a revocation released from it (ADR 0052, D356; AC-391).

Phase: expand; nothing to contract. The running version writes no row of the new kind; the server that writes one
when a revocation releases claims a pending handoff carried ships with this revision.

1. **``handoff_items.kind``** takes ``released_claim`` beside ``claim``, ``item`` and ``run``: a claim a revoked device
   or token released while the handoff was pending. It no longer travels with the handoff (an accept moves only the
   ``claim`` rows), but getHandoff still names it, in its state, so the receiver's Inbox row counts it among all the
   handoff carried ("All 7 claims released; the work and the context stay"). ``handoff_items_history`` has no check of
   its own (history tables copy the columns, never the checks), so it takes the new kind as it is.

The check is replaced by the wider one, added ``NOT VALID`` and validated after the commit (``VALIDATIONS``), so the
revision scans no row while it holds its lock; every stored row holds one of the three kinds already, so the
validation passes. The revision first locks ``handoff_items`` in
``ACCESS EXCLUSIVE`` mode with ``NOWAIT``, retried every 50 ms for at most 30 seconds: while a transaction of the
running version writes a handoff, the revision waits without a queued lock request, so reads and writes of handoffs
go on meanwhile. Row-level security, the policies and the grants of ``handoff_items`` stay as they are.

Forward fix: a kind that proves wrong is left unwritten, and a later contract revision narrows the check once no row
of it is left.

Revision ID: 0082
Revises: 0081
Create Date: 2026-12-24
"""

from baton_ddl import ValidatedLater, execute, forward_only

revision = "0082"
down_revision = "0081"
branch_labels = None
depends_on = None

LATER = ValidatedLater()

LOCKS = r"""
-- The lock first, with NOWAIT; a busy table releases what the attempt took (the savepoint).
DO $locks$
DECLARE
  give_up timestamptz := clock_timestamp() + interval '30 seconds';
BEGIN
  LOOP
    BEGIN
      LOCK TABLE baton.handoff_items IN ACCESS EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0082 found handoff_items busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

RELEASED_CLAIMS = "ALTER TABLE baton.handoff_items DROP CONSTRAINT handoff_items_kind_check;\n" + LATER.check(
    "handoff_items", "handoff_items_kind_check", "kind IN ('claim', 'item', 'run', 'released_claim')"
)

VALIDATIONS = tuple(LATER.validations)


def upgrade() -> None:
    # Reviewed 2026-12-24: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + RELEASED_CLAIMS)


def downgrade() -> None:
    forward_only()
