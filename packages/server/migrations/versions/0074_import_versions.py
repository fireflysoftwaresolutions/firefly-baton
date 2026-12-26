# The DDL follows docs/architecture/data-model.md, "Imports" (imports.version).
"""An import is a versioned record: updateImport changes its identity map against the version it read, and the
erasure sweep that rewrites the map raises it too.

Phase: expand; nothing to contract. The running version reads no version; the server that answers it and checks it
on updateImport ships with this revision.

1. **``imports.version``** ``integer NOT NULL DEFAULT 1``: every import, the existing ones included, starts at
   version 1. A constant default fills the existing rows from the catalog, so no row is rewritten. ``imports`` keeps
   no history (an import is followed by its journal entries), so there is no history column.
2. **``imports_version_check``** ``CHECK (version >= 1)``, added ``NOT VALID`` and validated after the commit, so the
   revision scans nothing while it holds its lock.

The revision first locks ``imports`` in ``ACCESS EXCLUSIVE`` mode with ``NOWAIT``, retried every 50 ms for at most 30
seconds: while a transaction of the running version writes an import, the revision waits without a queued lock
request, so reads and writes of imports go on meanwhile.

Forward fix: a later revision changes the check; the column stays, as answers name the version by then.

Revision ID: 0074
Revises: 0073
Create Date: 2026-12-24
"""

from baton_ddl import Column, ValidatedLater, execute, forward_only

revision = "0074"
down_revision = "0073"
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
      LOCK TABLE baton.imports IN ACCESS EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0074 found imports busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

VERSION = LATER.plain_columns(
    "imports",
    [Column("version", "integer", "NOT NULL DEFAULT 1 CONSTRAINT imports_version_check CHECK (version >= 1)")],
)

VALIDATIONS = tuple(LATER.validations)


def upgrade() -> None:
    # Reviewed 2026-12-24: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + VERSION)


def downgrade() -> None:
    forward_only()
