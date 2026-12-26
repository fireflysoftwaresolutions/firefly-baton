"""Indexes on a project's work items for its counts and its board in priority order (data-model.md, "Hot queries
and their indexes").

Phase: expand; nothing to contract.

- ``work_items_project_ix`` on ``(org_id, project_id, state, bucket)``: the board index covers open items only, so
  a project's item counts (open, Now and done: the project list, the briefing) and its lists filtered to closed
  items read every item of the organization; this index answers the counts from the index alone.
- ``priority_rank``, a stored generated column (0 high, 1 normal, 2 low), and ``work_items_rank_ix`` on
  ``(org_id, project_id, priority_rank, updated_at DESC, id)`` over open items: ``listItems``' default order (high
  priority first, then the latest update, then the id) read in index order, so a page of a project's open items
  stops after its rows instead of sorting every open item. The text priority sorts alphabetically and cannot serve
  that order; an expression index would never match a query whose ``CASE`` arrives with bound values.

Adding a stored generated column rewrites the table under its lock and the indexes are plain ``CREATE INDEX``, as
revision 0014 explains: pyfly's migration environment holds one transaction for every revision, where
``CONCURRENTLY`` cannot run, and no deployment has rows in this table yet.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-21
"""

from baton_ddl import execute, forward_only

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

INDEXES = """
CREATE INDEX work_items_project_ix ON baton.work_items (org_id, project_id, state, bucket)
  WHERE project_id IS NOT NULL;

ALTER TABLE baton.work_items ADD COLUMN priority_rank smallint NOT NULL
  GENERATED ALWAYS AS (CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END) STORED;
CREATE INDEX work_items_rank_ix ON baton.work_items (org_id, project_id, priority_rank, updated_at DESC, id)
  WHERE project_id IS NOT NULL AND state NOT IN ('done', 'canceled');
"""


def upgrade() -> None:
    execute(INDEXES)


def downgrade() -> None:
    forward_only()
