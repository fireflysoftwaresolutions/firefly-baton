# The DDL follows docs/architecture/data-model.md, "Ledger" (approvals.approver_wrote).
"""An approval keeps the inputs its approver wrote of what they approved: the count and the first 20, each by result
id and version, written in the approval's unit and never changed. Result ids only, never titles or text, so erasure
has nothing to scrub there.

Phase: expand; nothing to contract. The running version writes no approver_wrote; the server that writes it with an
approval of a result or a step, and answers it, ships with this revision.

1. **``approvals.approver_wrote``** ``jsonb``, nullable: null for every existing approval, for a rejection, a plan or
   an item. Nullable without a default, so only the catalog changes and no row is rewritten. ``approvals_history``
   gets the column too, so the trigger that copies an ended version keeps it.
2. **``approvals_approver_wrote_check``** ``CHECK (approver_wrote IS NULL OR jsonb_typeof(approver_wrote) =
   'object')``, added ``NOT VALID`` and validated after the commit, so the revision scans nothing while it holds its
   lock.

No index: an approval is read with its target, through ``approvals_target_ix``.

The revision first locks ``approvals`` and its history in ``ACCESS EXCLUSIVE`` mode with ``NOWAIT``, retried every 50
ms for at most 30 seconds: while a transaction of the running version writes an approval, the revision waits without
a queued lock request, so reads and writes of approvals go on meanwhile.

Forward fix: a later revision changes the check; the column stays, as answers name the inputs by then.

Revision ID: 0075
Revises: 0074
Create Date: 2026-12-24
"""

from baton_ddl import Column, ValidatedLater, execute, forward_only

revision = "0075"
down_revision = "0074"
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
      LOCK TABLE baton.approvals, baton.approvals_history IN ACCESS EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0075 found approvals busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

APPROVER_WROTE = LATER.columns(
    "approvals",
    [
        Column(
            "approver_wrote",
            "jsonb",
            "CONSTRAINT approvals_approver_wrote_check "
            "CHECK (approver_wrote IS NULL OR jsonb_typeof(approver_wrote) = 'object')",
        )
    ],
)

VALIDATIONS = tuple(LATER.validations)


def upgrade() -> None:
    # Reviewed 2026-12-24: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + APPROVER_WROTE)


def downgrade() -> None:
    forward_only()
