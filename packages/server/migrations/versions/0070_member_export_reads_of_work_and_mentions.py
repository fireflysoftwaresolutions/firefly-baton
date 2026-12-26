# The DDL follows docs/architecture/data-model.md, "Hot queries and their indexes".
"""A member's data export finds the work that names her and the mentions of her on indexes (D708, D716, D720).

Phase: expand; nothing to contract. No row and no column changes. Each index is built concurrently after the commit
(env.py), so the tables stay writable while it builds; none of the tables is partitioned.

The export reads, per member and in every state, what names her: ``named_in_work`` (a ``UNION ALL`` of one read per
record and role) and her mentions with their sources' texts. The indexes these tables had serve the open states only
(``run_steps_assignee_ix``, ``decisions_open_ix``) or other columns, so each read below took the organization's rows
whole. On the privacy plan data set (``test_privacy_query_plans.py``: 90,000 run steps, 30,000 runs, 20,000
decisions, 102,000 mentions in one organization of 200 people), as generic plans: ``named_in_work`` scanned run
steps, runs, decisions and, in parallel, watchers whole (20.3 ms); the mentions read scanned the mentions whole
(13.2 ms). On these indexes the first reads Ana's 3,110 records by index probes only in 10.0 ms, and the second her
500 mentions with their sources' texts in 9.5 ms: both follow her own rows, not the tables' size.

1. **``mentions_member_ix``** ``(org_id, member_id, created_at, id) WHERE member_id IS NOT NULL``: the mentions of a
   person in the read's order (a team's mention names no member and stays out). On ``(org_id, member_id)`` alone the
   index plan needed a sort, and the per-mention text reads made it cost within 1 % of a parallel scan of the table,
   which the planner then took for its lower start-up cost.
2. **``run_steps_member_ix``** ``(org_id, assignee_member_id) WHERE assignee_member_id IS NOT NULL``: the steps she is
   responsible for in every state; ``run_steps_assignee_ix`` holds the open states only, for the board and the briefing.
3. **``run_steps_accountable_ix``** ``(org_id, accountable_member_id) WHERE accountable_member_id IS NOT NULL``: the
   steps she is accountable for, as ``work_items_accountable_ix`` serves the items.
4. **``progress_runs_owner_ix``** ``(org_id, owner_member_id)``: the runs she owns; every run has an owner.
5. **``progress_runs_ended_by_ix``** ``(org_id, ended_by_member_id) WHERE ended_by_member_id IS NOT NULL``: the runs she
   ended.
6. **``decisions_addressee_ix``** ``(org_id, addressee_member_id) WHERE addressee_member_id IS NOT NULL``: the decisions
   addressed to her in every state; ``decisions_open_ix`` holds the open ones only.
7. **``inbox_items_reason_ix``** ``(org_id, reason_text_id) WHERE reason_text_id IS NOT NULL``: for the erasure's
   sweep (D719), whether another member's notice carries the same reason as hers (a team fan-out stores one text for
   all its notices). Without it the check read the 200,000 inbox items whole; few notices carry a reason, so the
   index is small.

The item and step roles and the requests need no index: their member is also their holder and their addressee
(generated columns), so the export's reads name both and take ``work_item_roles_holder_ix``,
``run_step_roles_holder_ix`` and ``requests_addressee_ix``; a step's project is read on its run's key. Plans (3,000),
lessons (6,000) and workstreams stay below the plan check's 10,000 rows and are read by the organization.

Forward fix: an index that proves wrong is replaced by a later revision (``drops`` of a replacement index). Nothing
else depends on them.

Revision ID: 0070
Revises: 0069
Create Date: 2026-12-23
"""

from baton_ddl import ConcurrentIndex, forward_only

revision = "0070"
down_revision = "0069"
branch_labels = None
depends_on = None

CONCURRENT_INDEXES = (
    ConcurrentIndex("mentions_member_ix", "mentions", "(org_id, member_id, created_at, id)", "member_id IS NOT NULL"),
    ConcurrentIndex(
        "run_steps_member_ix", "run_steps", "(org_id, assignee_member_id)", "assignee_member_id IS NOT NULL"
    ),
    ConcurrentIndex(
        "run_steps_accountable_ix", "run_steps", "(org_id, accountable_member_id)", "accountable_member_id IS NOT NULL"
    ),
    ConcurrentIndex("progress_runs_owner_ix", "progress_runs", "(org_id, owner_member_id)"),
    ConcurrentIndex(
        "progress_runs_ended_by_ix", "progress_runs", "(org_id, ended_by_member_id)", "ended_by_member_id IS NOT NULL"
    ),
    ConcurrentIndex(
        "decisions_addressee_ix", "decisions", "(org_id, addressee_member_id)", "addressee_member_id IS NOT NULL"
    ),
    ConcurrentIndex("inbox_items_reason_ix", "inbox_items", "(org_id, reason_text_id)", "reason_text_id IS NOT NULL"),
)


def upgrade() -> None:
    """Nothing in the revision's transaction: the indexes are built after it commits (env.py)."""


def downgrade() -> None:
    forward_only()
