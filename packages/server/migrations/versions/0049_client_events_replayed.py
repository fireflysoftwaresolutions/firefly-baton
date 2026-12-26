"""An outage replay's events that were replayed (D367): ``client_events.replayed``.

Phase: expand; nothing to contract. ``replayed boolean NOT NULL DEFAULT false``: a constant default, so adding the
column changes the catalog only (no rewrite, no scan) and every existing row reads false. ``ACCESS EXCLUSIVE`` is held
for that moment only, with a lock timeout, so a long transaction on the table makes the revision fail and be retried
rather than queue the table's writes behind it. Marking replayed rows, and leaving them out of what a replay counts
as received before it, is the hook service's change.

Revision ID: 0049
Revises: 0048
Create Date: 2026-12-22
"""

from baton_ddl import Column, ValidatedLater, execute, forward_only

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None

LATER = ValidatedLater()

REPLAYED = LATER.plain_columns("client_events", [Column("replayed", "boolean", "NOT NULL DEFAULT false")])

VALIDATIONS = tuple(LATER.validations)


def upgrade() -> None:
    # Reviewed 2026-12-23: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute("SET LOCAL lock_timeout = '5s';\n" + REPLAYED)


def downgrade() -> None:
    forward_only()
