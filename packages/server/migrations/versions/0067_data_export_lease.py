# The DDL follows docs/architecture/data-model.md, "Imports and data requests".
"""A data export is held by the replica that reads it: a lease on the request (D661, the Software architect's build
review of revision 0066).

Phase: expand; nothing to contract.

**``data_requests.lease_end``** ``timestamptz``, nullable: when the lease of the replica that took the export ends;
null while no replica holds it, and always on an erasure (``data_requests_lease_ck``, added ``NOT VALID`` and
validated after the commit). The job's take sets it past the export's 600-second transaction timeout and counts the
try there, and the job's due requests skip one whose lease has not ended: two replicas never read one export at
once, and a replica that dies during the read has counted its try, so a take that finds five ends the export
``failed``. A nullable column without a default changes only the catalog: no row is rewritten, and no request that
exists is held. ``data_requests_due_ix`` is unchanged: the lease is a filter on its rows, an organization's few due
requests.

``ADD COLUMN`` takes ``ACCESS EXCLUSIVE`` on ``data_requests``: it is taken first with ``NOWAIT``, retried every 50 ms
for at most 30 seconds, and held for that catalog change only.

Revision ID: 0067
Revises: 0066
Create Date: 2026-12-23
"""

from baton_ddl import Column, ValidatedLater, execute, forward_only

revision = "0067"
down_revision = "0066"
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
        RAISE EXCEPTION 'revision 0067 found its tables busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

LEASE = LATER.plain_columns(
    "data_requests",
    [
        Column(
            "lease_end", "timestamptz", "CONSTRAINT data_requests_lease_ck CHECK (lease_end IS NULL OR kind = 'export')"
        )
    ],
)

VALIDATIONS = tuple(LATER.validations)


def upgrade() -> None:
    # Reviewed 2026-12-23: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + LEASE)


def downgrade() -> None:
    forward_only()
