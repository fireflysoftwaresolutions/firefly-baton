"""Indexes for the request, inbox and lesson lists in their declared order (``listRequests``, ``listInbox``,
``listLessons``: newest first).

Phase: expand; nothing to contract.

``listRequests`` shows what a member sent and what it, its teams or its agents received, in every state; the only
index named the open requests of a member. ``addressee_id``, a stored generated column, is the one addressee each
request has (exactly one of ``to_member_id``, ``to_team_id``, ``to_agent_id``; ids never repeat across kinds), so
"received by any of these" is one ``= ANY`` on one index. ``requests_from_ix`` and ``requests_addressee_ix`` read
both sides newest first. ``listInbox`` without ``done`` (or with ``done=true``) read every item of the organization:
``inbox_items_member_ix`` reads a member's items newest first. ``listLessons`` sorted every lesson of the
organization: ``lessons_created_ix`` reads them newest first and stops at the page.

The generated column rewrites ``requests`` under its lock and the indexes are plain ``CREATE INDEX``, as revision
0014 explains: pyfly's migration environment holds one transaction for every revision, where ``CONCURRENTLY`` cannot
run, and no deployment has rows in these tables yet.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-21
"""

from baton_ddl import execute, forward_only

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

LISTS = """
ALTER TABLE baton.requests ADD COLUMN addressee_id uuid NOT NULL
  GENERATED ALWAYS AS (coalesce(to_member_id, to_team_id, to_agent_id)) STORED;
CREATE INDEX requests_from_ix ON baton.requests (org_id, from_member_id, created_at DESC, id);
CREATE INDEX requests_addressee_ix ON baton.requests (org_id, addressee_id, created_at DESC, id);
CREATE INDEX inbox_items_member_ix ON baton.inbox_items (org_id, member_id, created_at DESC, id);
CREATE INDEX lessons_created_ix ON baton.lessons (org_id, created_at DESC, id);
"""


def upgrade() -> None:
    execute(LISTS)


def downgrade() -> None:
    forward_only()
