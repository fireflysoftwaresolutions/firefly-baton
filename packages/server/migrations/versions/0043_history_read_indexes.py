"""History indexes for the reads of past moments (ADR 0036, R51): each list or lookup an ``as_of`` read runs on a
history table gets ``(org_id, <the column it reads by>, sys_to_at)``, as data-model.md asks of every history list.

Phase: expand; nothing to contract. Every index is declared in ``CONCURRENT_INDEXES``: env.py builds it after the
revision commits, on the parent only and then concurrently partition by partition, so the history inserts of every
write go on while it builds; a partition created later gets its own when it is attached. Without them the history
half of these reads walked the organization's whole primary key of the history table (its only index): at the
board data set with history (tests/integration/test_history_query_plans.py) the as_of list of a project's blocked
items ran past the statement timeout, and the others grew with the table instead of the answer.

- ``work_item_dependencies_history_blocked_id_ix``: an item's blockers as of a moment (``listItems`` with
  ``blocked``), one probe per item.
- ``work_items_history_milestone_id_ix``: a milestone's items (``milestone_counts`` as of a moment).
- ``plans_history_human_id_ix``: a plan by its human id as of a moment.
- ``progress_runs_history_plan_id_ix``, ``decisions_history_run_id_ix``, ``approvals_history_target_id_ix``: a plan's
  runs with their steps' decisions and approvals as of a moment.
- ``requests_history_from_member_id_ix``, ``requests_history_addressee_id_ix``, ``requests_history_subject_ref_ix``:
  ``listRequests`` sent or received, and the open requests about a subject, as of a moment.

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-22
"""

from baton_ddl import ConcurrentIndex, forward_only

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None

CONCURRENT_INDEXES = (
    ConcurrentIndex(
        "work_item_dependencies_history_blocked_id_ix",
        "work_item_dependencies_history",
        "(org_id, blocked_id, sys_to_at)",
    ),
    ConcurrentIndex(
        "work_items_history_milestone_id_ix",
        "work_items_history",
        "(org_id, milestone_id, sys_to_at)",
        "milestone_id IS NOT NULL",
    ),
    ConcurrentIndex("plans_history_human_id_ix", "plans_history", "(org_id, human_id, sys_to_at)"),
    ConcurrentIndex(
        "progress_runs_history_plan_id_ix",
        "progress_runs_history",
        "(org_id, plan_id, sys_to_at)",
        "plan_id IS NOT NULL",
    ),
    ConcurrentIndex(
        "decisions_history_run_id_ix", "decisions_history", "(org_id, run_id, sys_to_at)", "run_id IS NOT NULL"
    ),
    ConcurrentIndex("approvals_history_target_id_ix", "approvals_history", "(org_id, target_id, sys_to_at)"),
    ConcurrentIndex("requests_history_from_member_id_ix", "requests_history", "(org_id, from_member_id, sys_to_at)"),
    ConcurrentIndex("requests_history_addressee_id_ix", "requests_history", "(org_id, addressee_id, sys_to_at)"),
    ConcurrentIndex(
        "requests_history_subject_ref_ix",
        "requests_history",
        "(org_id, subject_ref, sys_to_at)",
        "subject_ref IS NOT NULL",
    ),
)


def upgrade() -> None:
    """Nothing in the revision's transaction: the indexes are built after it commits (env.py)."""


def downgrade() -> None:
    forward_only()
