# The DDL follows docs/architecture/data-model.md, "Imports and data requests" and "Hot queries and their indexes".
"""A member's data export reads their sessions and journal entries on an index each, and ends failed after bounded
tries (D647, the Code reviewer's review of data requests).

Phase: expand; nothing to contract.

1. **``data_requests.attempts``** ``integer NOT NULL DEFAULT 0``: the export's failed tries. A failed snapshot or
   finish locks the request in a unit of its own and adds one, and the fifth sets ``failed``; the bound stays in the
   job's code. The constant default changes only the catalog: every request that exists has made no attempt.
   ``data_requests_attempts_ck`` (never negative) is added ``NOT VALID`` and validated after the commit.
2. **``failed``** joins ``data_requests_state_check``, dropped and added again ``NOT VALID`` under its name and
   validated after the commit. ``data_requests_open_uq``'s predicate (requested, approved, running) leaves it out,
   so a member whose export failed may ask again; ``data_requests_due_ix`` is unchanged, since a failed try leaves
   the request due. A failed request keeps ``completed_at`` null; ``data_request.failed`` records when.
3. Three indexes, built concurrently after the commit, for the export's reads (``privacy/adapters/persistence/
   sources.py``), each a ``UNION ALL`` of what the member did and what was done on their behalf:
   ``sessions_member_ix`` (``sessions (org_id, member_id, started_at)``; ``sessions_live_member_ix`` holds only
   live sessions), ``sessions_on_behalf_ix`` (``sessions (org_id, on_behalf_member_id, started_at)`` where it is
   set) and ``journal_entries_on_behalf_ix`` (``journal_entries (org_id, on_behalf_member_id, recorded_at)`` where
   it is set, partition by partition; the member's own entries read ``journal_entries_member_ix``). Written as one
   ``OR`` of the two columns, neither read could use an index: the review found each scanning its table (2.5 million
   journal entries at the NFR-6 scale) into the 5-second statement timeout.

``ADD COLUMN`` and the check take ``ACCESS EXCLUSIVE`` on ``data_requests``: it is taken first with ``NOWAIT``,
retried every 50 ms for at most 30 seconds, and held for those catalog changes only.

Revision ID: 0066
Revises: 0065
Create Date: 2026-12-23
"""

from baton_ddl import Column, ConcurrentIndex, ValidatedLater, execute, forward_only

revision = "0066"
down_revision = "0065"
branch_labels = None
depends_on = None

LATER = ValidatedLater()

LOCKS = r"""
-- The one lock first, with NOWAIT; a busy table releases what the attempt took (the block's savepoint).
DO $locks$
DECLARE
  give_up timestamptz := clock_timestamp() + interval '30 seconds';
BEGIN
  LOOP
    BEGIN
      LOCK TABLE baton.data_requests IN ACCESS EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0066 found its tables busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

TRIES = LATER.plain_columns(
    "data_requests",
    [
        Column(
            "attempts",
            "integer",
            "NOT NULL DEFAULT 0 CONSTRAINT data_requests_attempts_ck CHECK (attempts >= 0)",
        )
    ],
)

FAILED = "ALTER TABLE baton.data_requests DROP CONSTRAINT data_requests_state_check;\n" + LATER.check(
    "data_requests",
    "data_requests_state_check",
    "state IN ('requested', 'approved', 'running', 'completed', 'refused', 'failed')",
)

VALIDATIONS = tuple(LATER.validations)

CONCURRENT_INDEXES = (
    # the export's sessions of the member, all of them (sessions_live_member_ix holds only the live ones)
    ConcurrentIndex("sessions_member_ix", "sessions", "(org_id, member_id, started_at)"),
    # the export's sessions on the member's behalf
    ConcurrentIndex(
        "sessions_on_behalf_ix",
        "sessions",
        "(org_id, on_behalf_member_id, started_at)",
        "on_behalf_member_id IS NOT NULL",
    ),
    # the export's journal entries on the member's behalf, partition by partition
    ConcurrentIndex(
        "journal_entries_on_behalf_ix",
        "journal_entries",
        "(org_id, on_behalf_member_id, recorded_at)",
        "on_behalf_member_id IS NOT NULL",
    ),
)


def upgrade() -> None:
    # Reviewed 2026-12-23: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + TRIES + FAILED)


def downgrade() -> None:
    forward_only()
