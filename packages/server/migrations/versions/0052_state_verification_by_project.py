"""Indexes for state verification narrowed to one project (ADR 0035 decision 8) and for the briefing's claims by
others of a source.

Phase: expand; nothing to contract. Every index is built concurrently after the revision commits (env.py), the
journal's partition by partition, so writes go on while they build; nothing changes in the revision's transaction.

A family too large for one walk's 20-second budget is verified one project at a time (the nightly job, the restore
drill), then over the subjects of no project. Measured on the NFR-6 data set (650,000 claims and 200,000 work items in
60 projects, 2.5 million journal entries), as baton_app under the tenant policy:

- ``journal_entries_project_subject_ix`` (``journal_entries (org_id, project_id, subject_type, subject_id,
  recorded_at DESC)`` where the entry has ``after``): the fold's skip scan of one project's subjects, one probe per
  subject; ``project_id IS NULL`` probes the subjects of no project. On the subject index the probe read past every
  other project's entries and checked each one in the table: a page of the largest project's claims took 72 ms, 5.9
  ms on this index. Partial: the entries without ``after`` (the tools a session ran, and every other entry that
  changes no verified state) are not in it.
- ``claims_project_id_ix``, ``work_items_project_id_ix``, ``handoffs_project_id_ix``, ``progress_runs_project_id_ix``
  (``(org_id, project_id, id)``): the state side's page of one project (or of none) in id order, which stops after
  its 500 rows. Without them a page read every row of the project after the page's start: 22 ms per page of the
  largest project's 30,000 claims, for each of its 60 pages, against 0.7 ms. The project indexes the tables had are
  partial (``work_items``, ``progress_runs``) or in another order (``claims_as_of_ix``, ``handoffs_as_of_ix``), and
  none serves a row of no project in order.
- ``claims_source_live_ix`` (``claims (org_id, source_id, requested_at DESC, id)`` where granted): the briefing's
  granted claims of a source held by others, newest first, with their count. Without it the read went through the
  organization's 49,000 granted claims on ``claims_project_live_ix`` and kept those of the source: 7.0 ms for a
  source with 497, 0.24 ms on this index.

Revision ID: 0052
Revises: 0051
Create Date: 2026-12-23
"""

from baton_ddl import ConcurrentIndex, forward_only

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None

CONCURRENT_INDEXES = (
    ConcurrentIndex(
        "journal_entries_project_subject_ix",
        "journal_entries",
        "(org_id, project_id, subject_type, subject_id, recorded_at DESC)",
        "payload ? 'after'",
    ),
    ConcurrentIndex("claims_project_id_ix", "claims", "(org_id, project_id, id)"),
    ConcurrentIndex("work_items_project_id_ix", "work_items", "(org_id, project_id, id)"),
    ConcurrentIndex("handoffs_project_id_ix", "handoffs", "(org_id, project_id, id)"),
    ConcurrentIndex("progress_runs_project_id_ix", "progress_runs", "(org_id, project_id, id)"),
    ConcurrentIndex(
        "claims_source_live_ix", "claims", "(org_id, source_id, requested_at DESC, id)", "state = 'granted'"
    ),
)


def upgrade() -> None:
    """Nothing in the revision's transaction: the indexes are built after it commits (env.py)."""


def downgrade() -> None:
    forward_only()
