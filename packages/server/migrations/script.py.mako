"""${message}

Phase: expand | migrate | contract (data-model.md, "Migrations"). Contract allowed from: <release>.

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
Create Date: ${create_date}
"""

from baton_ddl import execute, forward_only

revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}
branch_labels = ${repr(branch_labels)}
depends_on = ${repr(depends_on)}


def upgrade() -> None:
    execute("""
""")


def downgrade() -> None:
    forward_only()
