# The DDL follows docs/architecture/data-model.md, "Execution" (sessions.end_reason).
"""A console sign-in's direct session ends with it: a step-up sign-in that replaces a live console session ends the
direct session the replaced sign-in opened, with ``end_reason = 'console_replaced'``, as ``consoleLogout`` ends it
with ``console_logout``.

Phase: expand; nothing to contract. The running version ends no session with ``console_replaced``; the server that
does ships with this revision.

1. **``sessions_end_reason_ck``** replaces revision 0006's unnamed check (``sessions_end_reason_check``): the same
   end reasons and ``console_replaced``, added ``NOT VALID`` and validated after the commit, so the revision scans
   nothing while it holds its lock; every existing row passes it already. ``sessions_history`` carries no checks.

The revision first locks ``sessions`` in ``ACCESS EXCLUSIVE`` mode with ``NOWAIT``, retried every 50 ms for at most 30
seconds: while a transaction of the running version writes a session (a heartbeat does), the revision waits without
a queued lock request, so reads and writes of sessions go on meanwhile.

Forward fix: a later revision widens or narrows the check again the same way.

Revision ID: 0078
Revises: 0077
Create Date: 2026-12-24
"""

from baton_ddl import ValidatedLater, execute, forward_only

revision = "0078"
down_revision = "0077"
branch_labels = None
depends_on = None

LATER = ValidatedLater()

END_REASONS = (
    "('host_end', 'cli', 'admin', 'stale_timeout', 'token_revoked', 'device_lost', 'member_removed', "
    "'console_logout', 'console_replaced')"
)
"""The domain's ``EndReason`` values (execution.domain.sessions)."""

LOCKS = r"""
-- The lock first, with NOWAIT; a busy table releases what the attempt took (the savepoint).
DO $locks$
DECLARE
  give_up timestamptz := clock_timestamp() + interval '30 seconds';
BEGIN
  LOOP
    BEGIN
      LOCK TABLE baton.sessions IN ACCESS EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0078 found sessions busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

REASONS = "ALTER TABLE baton.sessions DROP CONSTRAINT sessions_end_reason_check;\n" + LATER.check(
    "sessions", "sessions_end_reason_ck", f"end_reason IN {END_REASONS}"
)

VALIDATIONS = tuple(LATER.validations)


def upgrade() -> None:
    # Reviewed 2026-12-24: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + REASONS)


def downgrade() -> None:
    forward_only()
