"""A handoff keeps its sender whole (data-model.md, Conventions, "Attribution columns"), and its lists read their
indexes in order.

Phase: expand; nothing to contract. The handoff body embeds its sender as an Attribution, while ``handoffs`` stored
only the sender's member and session; this adds the rest of the principal under the ``sender_`` prefix: agent,
device, device label, lane, service account, on-behalf member and trust. The columns are nullable (rows written
before this revision keep NULL), carry the journal's checks and, like the journal's, have no foreign keys.

``listHandoffs`` is newest first, as sent or received, in every state; the indexes named pending handoffs only.
``handoffs_sender_ix``, ``handoffs_receiver_ix`` and ``handoffs_receiver_team_ix`` read a member's (or a team's)
handoffs newest first. Plain ``CREATE INDEX``, as revision 0014 explains.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-21
"""

from baton_ddl import execute, forward_only

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

TRUST = (
    "('system', 'device_hook', 'git_hook', 'device_cli', 'console', 'mcp_device', 'mcp_connector', 'cloud_runner', "
    "'cloud_reported', 'service', 'replayed', 'imported')"
)
DEVICE_LABEL = "('web_console', 'connector', 'cloud', 'runner')"

SENDER = f"""
ALTER TABLE baton.handoffs
  ADD COLUMN sender_agent_id uuid,
  ADD COLUMN sender_device_id uuid,
  ADD COLUMN sender_device_label text
    CONSTRAINT handoffs_sender_device_label_ck CHECK (sender_device_label IN {DEVICE_LABEL}),
  ADD COLUMN sender_lane_id uuid,
  ADD COLUMN sender_service_account_id uuid,
  ADD COLUMN sender_on_behalf_member_id uuid,
  ADD COLUMN sender_trust text CONSTRAINT handoffs_sender_trust_ck CHECK (sender_trust IN {TRUST});

CREATE INDEX handoffs_sender_ix ON baton.handoffs (org_id, sender_member_id, created_at DESC, id);
CREATE INDEX handoffs_receiver_ix ON baton.handoffs (org_id, receiver_member_id, created_at DESC, id)
  WHERE receiver_member_id IS NOT NULL;
CREATE INDEX handoffs_receiver_team_ix ON baton.handoffs (org_id, receiver_team_id, created_at DESC, id)
  WHERE receiver_team_id IS NOT NULL;
"""


def upgrade() -> None:
    execute(SENDER)


def downgrade() -> None:
    forward_only()
