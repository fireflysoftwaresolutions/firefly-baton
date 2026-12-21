"""The past queue of a claim scope (ADR 0036): ``claims_history`` by scope key.

Phase: expand; nothing to contract. An ``as_of`` read of a claim's queue, or of the waiters of the scopes of a page of
claims, reads the waiting claims of those scopes as they stood: the current rows on ``claims_scope_live_ix`` and the
versions that ended after the moment on ``claims_history_scope_ix`` (a history index per list column, as revision
0027 gives the project), built concurrently after the commit, partition by partition.

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-21
"""

from baton_ddl import ConcurrentIndex, forward_only

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None

CONCURRENT_INDEXES = (ConcurrentIndex("claims_history_scope_ix", "claims_history", "(org_id, scope_key, sys_to_at)"),)


def upgrade() -> None:
    """Nothing in the revision's transaction: the index is built after it commits (env.py)."""


def downgrade() -> None:
    forward_only()
