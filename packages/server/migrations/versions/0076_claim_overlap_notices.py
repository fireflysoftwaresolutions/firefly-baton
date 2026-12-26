# The DDL follows docs/architecture/data-model.md, "Live events, notices, idempotency keys" (session_notices.kind).
"""A session hears of others' claims on its place: a grant writes a ``claim_overlap`` notice to every live session
of the project whose place overlaps the claim, in the grant's own unit of work.

Phase: expand; nothing to contract. The running version writes no ``claim_overlap`` notice; the server that writes
them, with ``claim_overlap`` in the domain's ``NOTICE_KINDS``, ships with this revision.

1. **``claim_overlap`` in ``session_notices_kind_check``**: the check is dropped and added again with the domain's
   notice kinds, ``NOT VALID``, and validated after the commit, as revision 0053 did for ``conflict_observed``, so
   the revision scans nothing while it holds its lock. A ``claim_overlap`` notice keeps ids in its payload (the
   claim, the holder's member id, the scope), never a name, so erasure needs nothing here.

No index: the notices are read through ``session_notices_pending_ix`` and cleaned through
``session_notices_age_ix``.

The revision first locks ``session_notices`` in ``ACCESS EXCLUSIVE`` mode with ``NOWAIT``, retried every 50 ms for at
most 30 seconds: while a transaction of the running version writes a notice, the revision waits without a queued lock
request, so reads and writes of notices go on meanwhile.

Forward fix: a later revision widens or narrows the check again the same way.

Revision ID: 0076
Revises: 0075
Create Date: 2026-12-24
"""

from baton_ddl import ValidatedLater, execute, forward_only

revision = "0076"
down_revision = "0075"
branch_labels = None
depends_on = None

LATER = ValidatedLater()

NOTICE_KINDS = (
    "('granted_from_queue', 'claim_lost', 'broken', 'lease_warning', 'max_hold_warning', 'handoff', 'request', "
    "'decision', 'lesson', 'conflict_after_outage', 'policy_changed', 'message', 'conflict_observed', "
    "'claim_overlap')"
)
"""The domain's ``NOTICE_KINDS`` (execution.domain.work)."""

LOCKS = r"""
-- The lock first, with NOWAIT; a busy table releases what the attempt took (the savepoint).
DO $locks$
DECLARE
  give_up timestamptz := clock_timestamp() + interval '30 seconds';
BEGIN
  LOOP
    BEGIN
      LOCK TABLE baton.session_notices IN ACCESS EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0076 found session_notices busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

KINDS = "ALTER TABLE baton.session_notices DROP CONSTRAINT session_notices_kind_check;\n" + LATER.check(
    "session_notices", "session_notices_kind_check", f"kind IN {NOTICE_KINDS}"
)

VALIDATIONS = tuple(LATER.validations)


def upgrade() -> None:
    # Reviewed 2026-12-24: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + KINDS)


def downgrade() -> None:
    forward_only()
