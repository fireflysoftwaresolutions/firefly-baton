"""A result names its successor before the successor's row exists (R33: superseding a result).

Phase: a constraint change; nothing to contract.

Superseding writes the old result first (state ``superseded``, ``superseded_by_result_id`` the new id), because
while it is live the new result's natural key is taken (``results_natural_uq``), and then inserts the new one. The
foreign key on ``superseded_by_result_id`` was checked at once, so every supersede failed on its first statement.
It is now checked at commit (``DEFERRABLE INITIALLY DEFERRED``), when both rows exist; a unit that never inserts the
successor still fails, at its commit. ``ALTER CONSTRAINT`` changes only the catalog: no scan and a short lock.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-21
"""

from baton_ddl import execute, forward_only

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

DEFERRED = """
ALTER TABLE baton.results ALTER CONSTRAINT results_superseded_by_result_id_fk DEFERRABLE INITIALLY DEFERRED;
"""


def upgrade() -> None:
    execute(DEFERRED)


def downgrade() -> None:
    forward_only()
