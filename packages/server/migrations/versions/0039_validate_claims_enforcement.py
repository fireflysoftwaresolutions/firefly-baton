"""``claims_enforcement_ck`` validated: a claim on a document, a part or a dataset is advisory (D90).

Phase: contract. Revision 0025 added the check ``NOT VALID``; 0038 marked the document claims written before it
advisory and asserted that no row fails it. env.py validates it after the commit, scanning ``claims`` under ``SHARE
UPDATE EXCLUSIVE``, so reads and writes go on meanwhile; a row that failed would stop the step with the check still
``NOT VALID`` and every new row still checked.

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-21
"""

from baton_ddl import Validation, forward_only

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None

VALIDATIONS = (Validation("claims", "claims_enforcement_ck"),)


def upgrade() -> None:
    """Nothing in the revision's transaction: the check is validated after it commits (env.py)."""


def downgrade() -> None:
    forward_only()
