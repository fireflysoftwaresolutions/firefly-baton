"""A journal read by path that names no source (R9.6, AC-48): ``journal_paths (org_id, path_key, recorded_at DESC)``.

Phase: expand; nothing to contract. Declared in ``CONCURRENT_INDEXES``: env.py builds it after the revision commits,
on the parent only and then concurrently partition by partition, each attached to the parent, so the path inserts of
every write go on while it builds; a partition created later gets its own when it is attached.

``listJournalEntries`` with ``path`` probes ``journal_paths`` for the keys that overlap the path: the path, its
folders, and the range of keys under it (``path_key`` is ``COLLATE "C"``, so the range is an index range). The only
key index, ``journal_paths_key_ix``, leads with ``source_id``, so a read that names no source read the month's
partition whole for a file's path, with or without a project (60,000 of 60,000 rows in a probe); with the source it
took 0.08 ms.

Revision ID: 0048
Revises: 0047
Create Date: 2026-12-22
"""

from baton_ddl import ConcurrentIndex, forward_only

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None

CONCURRENT_INDEXES = (
    ConcurrentIndex("journal_paths_path_key_ix", "journal_paths", "(org_id, path_key, recorded_at DESC)"),
)


def upgrade() -> None:
    """Nothing in the revision's transaction: the index is built after it commits (env.py)."""


def downgrade() -> None:
    forward_only()
