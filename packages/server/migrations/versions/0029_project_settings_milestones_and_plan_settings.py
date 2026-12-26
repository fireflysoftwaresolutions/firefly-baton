# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md, "Plans, assignment, the board, projects and teams".
"""A project's settings, time zone and archive, its milestones, the reason of a note section's last change, and a
plan's owner, settings and body drift (ADR 0044, ADR 0045, ADR 0046).

Phase: expand. Every column is nullable or has a constant default, added to the tracked table and its history
table, so the running version keeps writing rows it knows; the checks and foreign keys of the new columns of
``projects``, ``note_sections`` and ``plans`` are added ``NOT VALID`` (no scan under the table's lock) and validated
after the commit. ``milestones`` (R58.5, D142) is a tracked tenant table.

Two checks of data-model.md wait for the code that writes their columns, in the revision that ships with it:
``projects_archive_ck`` (``archived_from_status`` set exactly while archived) and ``plans_owner_ck`` (an owner for
every plan but ADR and doc plans). Added now, they would refuse the archive and the plan creation of the running
version. The data revision 0035 backfills both columns, so the later checks validate without a fix.

``projects.milestone`` stays for v1 clients and is read from ``milestones`` from now on; 0035 turns each non-empty
value into an open milestone of that name, and the release after the next drops the column (contract).

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-21
"""

from baton_ddl import (
    Column,
    ValidatedLater,
    app_grants,
    execute,
    forward_only,
    tenant_tables,
    tracked_tables,
)

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None

TRUST = (
    "('system', 'device_hook', 'git_hook', 'device_cli', 'console', 'mcp_device', 'mcp_connector', 'cloud_runner', "
    "'cloud_reported', 'service', 'replayed', 'imported')"
)
DEVICE_LABEL = "('web_console', 'connector', 'cloud', 'runner')"


def archived_by() -> list[Column]:
    """The whole attribution of who archived the project (data-model.md, Conventions, "Attribution columns")."""
    return [
        Column("archived_by_member_id", "uuid"),
        Column("archived_by_agent_id", "uuid"),
        Column("archived_by_device_id", "uuid"),
        Column(
            "archived_by_device_label",
            "text",
            f"CONSTRAINT projects_archived_by_device_label_ck CHECK (archived_by_device_label IN {DEVICE_LABEL})",
        ),
        Column("archived_by_session_id", "uuid"),
        Column("archived_by_lane_id", "uuid"),
        Column("archived_by_service_account_id", "uuid"),
        Column("archived_by_on_behalf_member_id", "uuid"),
        Column(
            "archived_by_trust",
            "text",
            f"CONSTRAINT projects_archived_by_trust_ck CHECK (archived_by_trust IN {TRUST})",
        ),
    ]


LATER = ValidatedLater()

PROJECTS = LATER.columns(
    "projects",
    [
        Column(
            "time_zone", "text", "CONSTRAINT projects_time_zone_ck CHECK (char_length(time_zone) BETWEEN 1 AND 60)"
        ),  # null: the organization's
        Column("default_item_type", "text"),
        Column("open_to_take_default", "boolean", "NOT NULL DEFAULT false"),
        Column(
            "archived_from_status",
            "text",
            "CONSTRAINT projects_archived_from_status_ck CHECK (archived_from_status IN ('active', 'paused', 'blocked', 'done'))",
        ),
        Column("archived_reason_text_id", "uuid"),
        *archived_by(),
    ],
) + (
    LATER.foreign_keys("projects", [("archived_reason_text_id", "texts"), ("archived_by_member_id", "members")])
    + LATER.reference(
        "projects", "projects_default_item_type_fk", "(org_id, default_item_type)", "item_types", "(org_id, key)"
    )
)

MILESTONES = r"""
CREATE TABLE baton.milestones (                -- R58.5, D142
  org_id              uuid NOT NULL,
  id                  uuid NOT NULL,           -- mst_ at the edge
  project_id          uuid NOT NULL,
  name                text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 100),   -- stored in NFC (R3.2)
  due_date            date,
  description_text_id uuid,
  state               text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'done', 'canceled')),
  closed_at           timestamptz,
  created_at          timestamptz NOT NULL DEFAULT now(),
  version             integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, project_id) REFERENCES baton.projects (org_id, id),
  FOREIGN KEY (org_id, description_text_id) REFERENCES baton.texts (org_id, id),
  CONSTRAINT milestones_closed_ck CHECK ((state = 'open') = (closed_at IS NULL))
);
CREATE UNIQUE INDEX milestones_name_uq ON baton.milestones (org_id, project_id, name);   -- names arrive NFC-normalized (EC-120)
CREATE INDEX milestones_next_ix ON baton.milestones (org_id, project_id, due_date, name, id) WHERE state = 'open';
CREATE INDEX milestones_project_ix ON baton.milestones (org_id, project_id, state, due_date, name, id);
-- at most 200 per project: counted under the project row's lock
"""

NOTE_SECTIONS = LATER.columns("note_sections", [Column("reason_text_id", "uuid")]) + LATER.foreign_keys(
    "note_sections", [("reason_text_id", "texts")]
)

PLANS = LATER.columns(
    "plans",
    [
        Column("owner_member_id", "uuid"),  # null only for adr and doc plans, once plans_owner_ck lands
        Column("open_to_take", "boolean", "NOT NULL DEFAULT false"),
        Column("default_accountable_member_id", "uuid"),  # null: the owner
        Column("milestone_id", "uuid"),
        Column(
            "settings_version",
            "integer",
            "NOT NULL DEFAULT 1 CONSTRAINT plans_settings_version_ck CHECK (settings_version >= 1)",
        ),
        Column("body_drift_detected_at", "timestamptz"),
        Column(
            "body_drift_sha256",
            "bytea",
            "CONSTRAINT plans_body_drift_sha256_ck CHECK (octet_length(body_drift_sha256) = 32)",
        ),
    ],
) + (
    LATER.foreign_keys(
        "plans",
        [
            ("owner_member_id", "members"),
            ("default_accountable_member_id", "members"),
            ("milestone_id", "milestones"),
        ],
    )
    + LATER.check("plans", "plans_body_drift_ck", "(body_drift_detected_at IS NULL) = (body_drift_sha256 IS NULL)")
)
# A settings change updates settings_version, never current_version (the body's) or the approval (R26.9).


VALIDATIONS = tuple(LATER.validations)


def upgrade() -> None:
    execute(
        PROJECTS
        + MILESTONES
        + tenant_tables(["milestones"])
        + app_grants(["milestones"])
        + tracked_tables([("milestones", (), ("project_id",))])
        + NOTE_SECTIONS
        + PLANS
    )


def downgrade() -> None:
    forward_only()
