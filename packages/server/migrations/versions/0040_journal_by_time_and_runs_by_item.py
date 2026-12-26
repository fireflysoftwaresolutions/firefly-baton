"""Two read indexes: an organization's journal by time (D172, D198) and the latest run of a work item.

Phase: expand; nothing to contract. Both are built concurrently after the commit, partition by partition for the
journal.

- ``journal_entries_time_ix`` (``journal_entries (org_id, recorded_at)``): ``listJournalEntries`` without a filter (an
  admin's or an auditor's organization-wide journal) reads its page in commit-position order from the newest entries
  by recording time and a 30-second window before them; every other filter has its own index. Without it the planner
  read the month's partition whole for an hour's range (65 ms at the NFR-6 scale): the BRIN index on ``recorded_at``
  keeps no order.
- ``progress_runs_item_ix`` (``progress_runs (org_id, item_id, started_at DESC, id DESC)`` where an item is named): a
  board page reads the latest run of each of its cards (``BoardCard.steps``), one probe per card.

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-22
"""

from baton_ddl import ConcurrentIndex, forward_only

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None

CONCURRENT_INDEXES = (
    ConcurrentIndex("journal_entries_time_ix", "journal_entries", "(org_id, recorded_at)"),
    ConcurrentIndex(
        "progress_runs_item_ix",
        "progress_runs",
        "(org_id, item_id, started_at DESC, id DESC)",
        "item_id IS NOT NULL",
    ),
)


def upgrade() -> None:
    """Nothing in the revision's transaction: the indexes are built after it commits (env.py)."""


def downgrade() -> None:
    forward_only()
