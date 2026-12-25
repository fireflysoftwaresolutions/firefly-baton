# The DDL follows docs/architecture/data-model.md, "Coordination" (a document claim's address as sent).
"""A document claim in a case-insensitive library keeps the address as the person sent it.

Phase: expand; nothing to contract. The running version writes no display address; the server that writes one, and
answers it in the claim's ``resource.uri`` and the texts that name the document, ships with this revision.

1. **``claims.doc_display_uri``** (``text``, nullable), in ``claims_history`` too: a document or part claim's
   normalized address with its path's case as the person sent it, when the library it lies in (SharePoint, OneDrive:
   ``path_case`` insensitive) stores it under a casefolded key in ``doc_uri`` that differs from it; null otherwise,
   and for every claim stored before this revision, whose address as sent no row keeps. ``doc_uri`` stays the key
   every comparison, index and journal resource key reads. Only the catalog changes: no row is rewritten and no
   version ends. History gets the type alone, so an as_of read of a claim keeps the address it had then.

No index and no check: nothing reads claims by their display address, and ``doc_uri`` has no length check either
(the API caps a document URI at 2,048 characters).

The revision first locks ``claims`` and its history in ``ACCESS EXCLUSIVE`` mode with ``NOWAIT``, retried every 50 ms
for at most 30 seconds: while a transaction of the running version writes a claim, the revision waits without a queued
lock request, so reads and writes of claims go on meanwhile. Row-level security, the policies and the grants of
``claims`` stay as they are.

Forward fix: a column that proves wrong is left unused and dropped by a later contract revision once no server reads
it; a server that stops writing it reads every claim's address from ``doc_uri`` again.

Revision ID: 0083
Revises: 0082
Create Date: 2026-12-25
"""

from baton_ddl import Column, execute, forward_only, tracked_columns

revision = "0083"
down_revision = "0082"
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
        RAISE EXCEPTION 'revision 0083 found claims busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

DISPLAY = tracked_columns("claims", [Column("doc_display_uri", "text")])


def upgrade() -> None:
    # Reviewed 2026-12-25: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + DISPLAY)


def downgrade() -> None:
    forward_only()
