"""A plan's first revision may have no reason: ``createPlan`` takes its reason as optional.

Phase: expand; nothing to contract. ``plan_revisions_reason_ck`` refused every revision whose body changed without a
reason, the first one too, so a plan created without a reason answered 409 although the contract accepts it. The
check now lets version 1 have none; every later revision whose body changed still keeps its reason. It is dropped and
added again with the wider expression ``NOT VALID`` in one transaction, so a new row is checked from the commit on
and the rule never lapses; env.py validates it after the commit, scanning under ``SHARE UPDATE EXCLUSIVE`` while
writes go on (every stored row passed the narrower check, so it passes this one).

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-22
"""

from baton_ddl import ValidatedLater, execute, forward_only

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None

LATER = ValidatedLater()

REASON = "ALTER TABLE baton.plan_revisions DROP CONSTRAINT plan_revisions_reason_ck;\n" + LATER.check(
    "plan_revisions",
    "plan_revisions_reason_ck",
    "reason_text_id IS NOT NULL OR NOT body_changed OR version = 1",  # a later changed body always has its reason
)

VALIDATIONS = tuple(LATER.validations)


def upgrade() -> None:
    execute(REASON)


def downgrade() -> None:
    forward_only()
