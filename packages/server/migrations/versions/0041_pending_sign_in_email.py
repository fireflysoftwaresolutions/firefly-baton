"""A pending sign-in keeps the provider's verified email (D181), so the organization chooser can say who signed in.

Phase: expand; nothing to contract. ``console_pending_sign_ins.email`` is nullable (an unverified or absent email is
not kept) and lives as long as its row: five minutes at most, then the cleanup job removes it with the row. The
length check is added ``NOT VALID`` and validated after the commit, as every constraint on a table that holds rows.

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-22
"""

from baton_ddl import Column, ValidatedLater, execute, forward_only

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None

LATER = ValidatedLater()

EMAIL = LATER.plain_columns(
    "console_pending_sign_ins",
    [
        Column(
            "email",
            "text",
            "CONSTRAINT console_pending_sign_ins_email_ck "
            "CHECK (email IS NULL OR char_length(email) BETWEEN 3 AND 320)",
        )
    ],
)

VALIDATIONS = tuple(LATER.validations)


def upgrade() -> None:
    execute(EMAIL)


def downgrade() -> None:
    forward_only()
