"""Viewers and a grant's reason (ADR 0048, D200).

Phase: expand; nothing to contract. Every change widens what the tables accept, so the code that writes the new
values can follow at any time and the code before it keeps working:

- **Viewer roles:** ``project_grants.role``, ``team_members.role`` and ``invitations.team_role`` accept ``viewer``,
  the lowest project role. Each check is dropped and added again with the new list ``NOT VALID``, then validated
  after the commit (every existing value is in the new list), so the swap holds an ``ACCESS EXCLUSIVE`` lock for a
  catalog change only and the validation scans under ``SHARE UPDATE EXCLUSIVE`` while writes go on.
- **A grant's reason:** ``project_grants.reason_text_id``, the reason of the latest grant change in ``texts`` (erased
  with its author's data), null for grants set before reasons were kept; the history table gets the column too, and
  its reference to ``texts`` is validated after the commit.

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-22
"""

from baton_ddl import Column, ValidatedLater, execute, forward_only

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None

LATER = ValidatedLater()


def _widened(table: str, name: str, expression: str) -> str:
    """Drop the check ``name`` and add it again as ``expression``, ``NOT VALID`` until env.py validates it."""
    return f"ALTER TABLE baton.{table} DROP CONSTRAINT {name};\n" + LATER.check(table, name, expression)


ROLES = (
    _widened("project_grants", "project_grants_role_check", "role IN ('viewer', 'contributor', 'maintainer')")
    + _widened("team_members", "team_members_role_check", "role IN ('lead', 'member', 'viewer')")
    + _widened("invitations", "invitations_team_role_check", "team_role IN ('lead', 'member', 'viewer')")
)

GRANT_REASON = LATER.columns("project_grants", [Column("reason_text_id", "uuid")]) + LATER.foreign_keys(
    "project_grants", [("reason_text_id", "texts")]
)

VALIDATIONS = tuple(LATER.validations)


def upgrade() -> None:
    execute(ROLES + GRANT_REASON)


def downgrade() -> None:
    forward_only()
