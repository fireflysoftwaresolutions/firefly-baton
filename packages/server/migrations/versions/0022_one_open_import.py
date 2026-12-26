"""One open import per organization (C-MG-03), in the schema.

Phase: expand; nothing to contract. ``imports_open_uq``, a partial unique index on the organization of open
imports, makes two concurrent opens agree: one inserts, the other's insert fails on the index. ``imports_created_ix``
lists an organization's imports newest first (``listImports``). Plain ``CREATE INDEX``, as revision 0014 explains;
no deployment has rows in ``imports`` yet, so no existing pair of open imports can stop the unique index.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-21
"""

from baton_ddl import execute, forward_only

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None

INDEXES = """
CREATE UNIQUE INDEX imports_open_uq ON baton.imports (org_id) WHERE state = 'open';
CREATE INDEX imports_created_ix ON baton.imports (org_id, created_at DESC, id);
"""


def upgrade() -> None:
    execute(INDEXES)


def downgrade() -> None:
    forward_only()
