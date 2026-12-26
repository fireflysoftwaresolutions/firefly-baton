# The DDL follows docs/architecture/data-model.md, "Plans, runs and steps" (run_steps).
"""A run step names the part of the work it works on (D761; ADR 0034 as amended): each instance of a many-instance
playbook step works on one part, such as one chapter of a report or one table of a dataset.

Phase: expand; nothing to contract. The running version writes no part; the server that starts many-instance steps
ships with this revision.

1. **``run_steps.part_text_id``** (nullable), in ``run_steps_history`` too: the text that names the step's part; null
   for a step of one instance. Only the catalog changes: no row is rewritten and no version ends. History gets the
   type alone, so an as_of read of an instance keeps its part.
2. **``run_steps_part_text_id_fk``** ``(org_id, part_text_id) REFERENCES texts (org_id, id)``, added ``NOT VALID``
   and validated after the commit (every row is null, so the scan finds nothing to check). Texts are erased in place,
   never deleted, so the reference never stands in an erasure's way.

No index: nothing reads steps by their part; a step is read with its run, and its part's text by id.

The revision first locks ``run_steps`` and its history in ``ACCESS EXCLUSIVE`` mode, then ``texts`` in ``SHARE ROW
EXCLUSIVE`` mode, which the new foreign key needs, each with ``NOWAIT``, retried every 50 ms for at most 30 seconds:
it never waits for a lock while it holds one, and no request queues behind a lock it waits for. Row-level security,
the policies and the grants of ``run_steps`` stay as they are.

Forward fix: a column that proves wrong is left unused and dropped by a later contract revision once no server reads
it.

Revision ID: 0072
Revises: 0071
Create Date: 2026-12-24
"""

from baton_ddl import Column, ValidatedLater, execute, forward_only

revision = "0072"
down_revision = "0071"
branch_labels = None
depends_on = None

LATER = ValidatedLater()

LOCKS = r"""
-- Every lock first, in one order, each with NOWAIT; a busy table releases what the attempt took (the savepoint).
DO $locks$
DECLARE
  give_up timestamptz := clock_timestamp() + interval '30 seconds';
BEGIN
  LOOP
    BEGIN
      LOCK TABLE baton.run_steps, baton.run_steps_history IN ACCESS EXCLUSIVE MODE NOWAIT;
      LOCK TABLE baton.texts IN SHARE ROW EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0072 found its tables busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

PART = LATER.columns("run_steps", [Column("part_text_id", "uuid")]) + LATER.foreign_keys(
    "run_steps", [("part_text_id", "texts")]
)

VALIDATIONS = tuple(LATER.validations)


def upgrade() -> None:
    # Reviewed 2026-12-24: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + PART)


def downgrade() -> None:
    forward_only()
