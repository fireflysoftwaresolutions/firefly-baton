"""The whole Attribution of every record whose answer embeds one (data-model.md, Conventions, "Attribution columns").

Phase: expand; nothing to contract. Each record already stores its member and agent; this adds the rest of the
principal (device, device label, session, lane, service account, on-behalf member and trust), with the record's
prefix where it has several, so a sessionless write (the console, a device CLI call, a service account, a connector)
answers its trust and device too. The columns are nullable (rows written before this revision keep NULL) and carry
the journal's checks; like the journal's, they have no foreign keys.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-21
"""

from baton_ddl import execute, forward_only

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

TRUST = (
    "('system', 'device_hook', 'git_hook', 'device_cli', 'console', 'mcp_device', 'mcp_connector', 'cloud_runner', "
    "'cloud_reported', 'service', 'replayed', 'imported')"
)
DEVICE_LABEL = "('web_console', 'connector', 'cloud', 'runner')"

# (table, column prefix, the attribution columns the table does not have yet)
ADDED: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "requests",
        "from_",
        ("device_id", "device_label", "lane_id", "service_account_id", "on_behalf_member_id", "trust"),
    ),
    (
        "requests",
        "answered_by_",
        ("device_id", "device_label", "session_id", "lane_id", "service_account_id", "on_behalf_member_id", "trust"),
    ),
    ("comments", "", ("device_id", "device_label", "lane_id", "service_account_id", "on_behalf_member_id", "trust")),
    (
        "note_sections",
        "updated_by_",
        (
            "agent_id",
            "device_id",
            "device_label",
            "session_id",
            "lane_id",
            "service_account_id",
            "on_behalf_member_id",
            "trust",
        ),
    ),
    (
        "policies",
        "created_by_",
        (
            "agent_id",
            "device_id",
            "device_label",
            "session_id",
            "lane_id",
            "service_account_id",
            "on_behalf_member_id",
            "trust",
        ),
    ),
    ("plan_revisions", "", ("device_label", "lane_id", "service_account_id", "on_behalf_member_id", "trust")),
    (
        "approvals",
        "approver_",
        ("device_id", "device_label", "lane_id", "service_account_id", "on_behalf_member_id", "trust"),
    ),
    (
        "checks",
        "ran_by_",
        ("agent_id", "device_id", "device_label", "lane_id", "on_behalf_member_id", "trust"),
    ),
    ("results", "", ("device_label", "service_account_id", "on_behalf_member_id", "trust")),
)


def statements() -> str:
    lines = []
    for table, prefix, columns in ADDED:
        for name in columns:
            column = prefix + name
            if name == "trust":
                lines.append(
                    f"ALTER TABLE baton.{table} ADD COLUMN {column} text "
                    f"CONSTRAINT {table}_{column}_ck CHECK ({column} IN {TRUST});"
                )
            elif name == "device_label":
                lines.append(
                    f"ALTER TABLE baton.{table} ADD COLUMN {column} text "
                    f"CONSTRAINT {table}_{column}_ck CHECK ({column} IN {DEVICE_LABEL});"
                )
            else:
                lines.append(f"ALTER TABLE baton.{table} ADD COLUMN {column} uuid;")
    return "\n".join(lines) + "\n"


def upgrade() -> None:
    execute(statements())


def downgrade() -> None:
    forward_only()
