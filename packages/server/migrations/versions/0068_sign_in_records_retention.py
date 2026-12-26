# The DDL follows docs/architecture/data-model.md, "Retention, partitions and erasure".
"""Console sessions, invitations nobody accepted and identity links go when their period ends (the Compliance
reviewer's finding on sign-in records, CO-38): the indexes their cleanups read.

Phase: expand; nothing to contract. Three indexes, built concurrently after the commit, so the tables stay writable
while they build; no row and no column changes:

- ``console_sessions_age_ix`` ``(expires_at)``: the hourly cleanup deletes a console session 30 days after its
  absolute end (12 hours after it began), so 30 days to 30 days and 12 hours after it ended, logged out or expired.
- ``invitations_age_ix`` ``(expires_at) WHERE accepted_at IS NULL``: the hourly cleanup deletes an invitation nobody
  accepted 30 days after it expired; an accepted one stays with its member, whose erasure deletes it, and stays out of
  the index, so a batch never reads the accepted ones, most of the table.
- ``identity_links_age_ix`` ``(expires_at, org_id)``: the nightly ``IdentityLinkRetention`` deletes an
  organization's links whose 7 days ended before its journal retention's cutoff, used, revoked or expired, and
  journals each batch as ``retention.state_removed`` (links are tracked: their last version stays in history). The
  end leads, so a batch reads the entries below the cutoff and checks the organization in the index, and a read of
  one organization's links (``identity_links_list_ix``) never takes it for the narrower index on ``org_id``.
  ``identity_links_expiry_ix`` holds only the open links the hourly expiry reads.

Revision ID: 0068
Revises: 0067
Create Date: 2026-12-23
"""

from baton_ddl import ConcurrentIndex, forward_only

revision = "0068"
down_revision = "0067"
branch_labels = None
depends_on = None

CONCURRENT_INDEXES = (
    # the hourly cleanup: console sessions 30 days past their absolute end
    ConcurrentIndex("console_sessions_age_ix", "console_sessions", "(expires_at)"),
    # the hourly cleanup: invitations nobody accepted, 30 days past their end
    ConcurrentIndex("invitations_age_ix", "invitations", "(expires_at)", "accepted_at IS NULL"),
    # the nightly retention of an organization's identity links, past its journal retention
    ConcurrentIndex("identity_links_age_ix", "identity_links", "(expires_at, org_id)"),
)


def upgrade() -> None:
    """Nothing in the revision's transaction: env.py builds the indexes after it commits."""


def downgrade() -> None:
    forward_only()
