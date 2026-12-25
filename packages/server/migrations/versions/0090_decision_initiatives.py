# The DDL follows docs/architecture/data-model.md, "Plans, runs and steps" (decisions) and "Handoffs and inbox"
# (inbox_items).
"""A decision can be asked in an initiative, and an inbox item can be about one.

Phase: expand; nothing to contract. Both columns are nullable and every stored row names no initiative, so no row is
rewritten and no version ends. The running version neither reads nor writes them; the server that takes
``DecisionCreate.initiative`` and answers ``Decision.initiative`` and ``InboxItem.initiative`` ships with this
revision.

1. **``decisions.initiative_id``** (``uuid``, nullable), in ``decisions_history`` too: the initiative a decision was
   asked in, with a foreign key ``(org_id, initiative_id)`` to ``initiatives`` and the check
   ``decisions_initiative_ck``: a decision asked in an initiative names no run and no project. History gets the type
   alone, so an as_of read of a decision keeps its initiative.
2. **``inbox_items.initiative_id``** (``uuid``, nullable): the initiative an item is about, with a foreign key to
   ``initiatives`` and the check ``inbox_items_initiative_ck``: an item is about a project or an initiative, never
   both. No index: an item is read with its member, and initiatives are archived, never deleted, so the foreign key
   never looks items up by their initiative.
3. **``decisions_initiative_ix``** ``(org_id, initiative_id, created_at DESC, id) WHERE initiative_id IS NOT NULL``:
   a page of the decisions asked in the initiatives a reader sees (``listDecisions``), newest first by ``(created_at,
   id)`` as its ``x-baton-sort`` declares, with no sort for one initiative. Partial, so it holds only those decisions
   and none of the runs' and projects'. Built concurrently after the revision commits (env.py), so decisions stay
   writable while it builds.

The foreign keys and checks are added ``NOT VALID``, so the revision scans no row while it holds its locks, and are
validated after the commit (``VALIDATIONS``), scanning under ``SHARE UPDATE EXCLUSIVE`` while reads and writes go on;
every stored row names no initiative, so each validation passes.

The revision first locks ``decisions``, its history and ``inbox_items`` in ``ACCESS EXCLUSIVE`` mode and
``initiatives`` in ``SHARE ROW EXCLUSIVE`` mode (what a foreign key to it takes, which every initiative write
conflicts with), all with ``NOWAIT``, retried every 50 ms for at most 30 seconds: while a transaction of the running
version writes one of them, the revision waits without a queued lock request and holds none of the four between its
attempts, so reads and writes of decisions, inbox items and initiatives go on meanwhile. Row-level security, the
policies and the grants of the three tables stay as they are.

Forward fix: a column that proves wrong is left unused and dropped by a later contract revision once no server reads
it; an index that proves wrong is replaced by a later revision (``drops`` of a replacement index).

Revision ID: 0090
Revises: 0089
Create Date: 2026-12-25
"""

from baton_ddl import Column, ConcurrentIndex, ValidatedLater, execute, forward_only, tracked_columns

revision = "0090"
down_revision = "0089"
branch_labels = None
depends_on = None

LATER = ValidatedLater()

LOCKS = r"""
-- The locks first, with NOWAIT; a busy table releases what the attempt took (the savepoint).
DO $locks$
DECLARE
  give_up timestamptz := clock_timestamp() + interval '30 seconds';
BEGIN
  LOOP
    BEGIN
      LOCK TABLE baton.decisions, baton.decisions_history, baton.inbox_items IN ACCESS EXCLUSIVE MODE NOWAIT;
      LOCK TABLE baton.initiatives IN SHARE ROW EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION
          'revision 0090 found decisions, inbox items or initiatives busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

INITIATIVE = Column("initiative_id", "uuid")

DECISIONS = (
    tracked_columns("decisions", [INITIATIVE])
    + LATER.foreign_keys("decisions", [("initiative_id", "initiatives")])
    + LATER.check(
        "decisions", "decisions_initiative_ck", "initiative_id IS NULL OR (run_id IS NULL AND project_id IS NULL)"
    )
)

INBOX_ITEMS = (
    LATER.plain_columns("inbox_items", [INITIATIVE])
    + LATER.foreign_keys("inbox_items", [("initiative_id", "initiatives")])
    + LATER.check("inbox_items", "inbox_items_initiative_ck", "project_id IS NULL OR initiative_id IS NULL")
)

VALIDATIONS = tuple(LATER.validations)

CONCURRENT_INDEXES = (
    ConcurrentIndex(
        "decisions_initiative_ix",
        "decisions",
        "(org_id, initiative_id, created_at DESC, id)",
        "initiative_id IS NOT NULL",
    ),
)


def upgrade() -> None:
    """The columns and their constraints in the revision's transaction; the index is built and the constraints are
    validated after it commits (env.py)."""
    # Reviewed 2026-12-25: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + DECISIONS + INBOX_ITEMS)


def downgrade() -> None:
    forward_only()
