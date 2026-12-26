"""An organization's claims by member, whatever their state (the board's first time).

Phase: expand; nothing to contract.

- ``claims_member_ix`` (``claims (org_id, holder_member_id)``), built concurrently after the commit: whether a member
  ever held or waited for a claim in the organization, in any state and any project (``EXISTS`` on the organization
  and the member), which the board asks on every poll to tell a first-time member. ``claims_member_live_ix`` holds
  only granted and waiting claims, and nine claims in ten have ended (600,000 of the NFR-6 data set's 650,000), so
  the read scanned the claims table: a Seq Scan in ``test_revision_0064.py`` with an index over the live states only.
  On this index it is one probe of the member's first entry, or of none. On the NFR-6 data set
  (``test_query_plans.py``) a member who never held a claim, the read the board makes, takes 3 buffers and 0.010 ms;
  a member with live claims, whom the board answers without the read, 4 buffers and 0.023 ms.
- One index over every state, not a partial one over the ended states read beside the live index by two ``EXISTS``:
  on the same data set that alternative took 5 buffers and 0.019 ms for the member who never held a claim (3 buffers
  and 0.020 ms with live claims), and the plain index is 4.98 MB against 4.43 MB. ``state`` already sits in the live
  index's predicate, so no state change is a HOT update either way, and one ``EXISTS`` needs no predicate the
  planner must match. The index also serves the key from claims to their member when a member is erased.

Revision ID: 0064
Revises: 0063
Create Date: 2026-12-23
"""

from baton_ddl import ConcurrentIndex, forward_only

revision = "0064"
down_revision = "0063"
branch_labels = None
depends_on = None

CONCURRENT_INDEXES = (ConcurrentIndex("claims_member_ix", "claims", "(org_id, holder_member_id)"),)


def upgrade() -> None:
    """Nothing in the revision's transaction: the index is built after it commits (env.py)."""


def downgrade() -> None:
    forward_only()
