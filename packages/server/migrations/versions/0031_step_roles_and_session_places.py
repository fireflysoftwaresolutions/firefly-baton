# The DDL follows docs/architecture/data-model.md, "Plans, assignment, the board, projects and teams".
"""A run's plan, a step's team, accountable, consulted and informed, and a session's place and surface (ADR 0044).

Phase: expand; nothing to contract in this release. The columns are nullable, added to each tracked table and its
history table; ``session_log_lines`` is insert-only, so it has no history table. Their checks and foreign keys are
added ``NOT VALID`` (no scan under the table's lock) and validated after the commit. ``run_steps.accountable_member_id``
stays null for steps of runs started before this revision (R28.11). ``sessions.branch`` and
``session_log_lines.branch`` stay: a git session writes its branch there and as its place's part of kind
``branch``. ``run_step_roles`` holds the consulted and the informed of a step, as ``work_item_roles`` of an item.

The indexes serve people's load over steps and a plan's runs; they are built concurrently after the commit.

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-21
"""

from baton_ddl import (
    Column,
    ConcurrentIndex,
    ValidatedLater,
    Validation,
    app_grants,
    execute,
    forward_only,
    tenant_tables,
    tracked_tables,
)

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None

PART_KINDS = "('folder', 'document', 'section', 'dataset', 'partition', 'path', 'branch', 'other')"


def place(table: str) -> list[Column]:
    return [
        Column("place_source_id", "uuid"),
        Column(
            "place_part_kind", "text", f"CONSTRAINT {table}_place_part_kind_ck CHECK (place_part_kind IN {PART_KINDS})"
        ),
        Column(
            "place_part_label",
            "text",
            f"CONSTRAINT {table}_place_part_label_ck CHECK (char_length(place_part_label) BETWEEN 1 AND 300)",
        ),
    ]


LATER = ValidatedLater()

RUNS = LATER.columns("progress_runs", [Column("plan_id", "uuid")]) + LATER.foreign_keys(
    "progress_runs", [("plan_id", "plans")]
)

STEPS = (
    LATER.columns("run_steps", [Column("assignee_team_id", "uuid"), Column("accountable_member_id", "uuid")])
    + LATER.foreign_keys("run_steps", [("assignee_team_id", "teams"), ("accountable_member_id", "members")])
    + "ALTER TABLE baton.run_steps ADD CONSTRAINT run_steps_assignee_ck\n"
    "  CHECK (num_nonnulls(assignee_member_id, assignee_team_id) <= 1) NOT VALID;\n"
)

SESSIONS = (
    LATER.columns(
        "sessions",
        [
            *place("sessions"),
            Column("surface", "text", "CONSTRAINT sessions_surface_ck CHECK (char_length(surface) BETWEEN 1 AND 60)"),
        ],
    )
    + LATER.foreign_keys("sessions", [("place_source_id", "sources")])
    + LATER.plain_columns("session_log_lines", place("session_log_lines"))
    + LATER.foreign_keys("session_log_lines", [("place_source_id", "sources")])
)

STEP_ROLES = r"""
CREATE TABLE baton.run_step_roles (            -- consulted and informed of a step (R28.11), as work_item_roles
  org_id      uuid NOT NULL,
  step_id     uuid NOT NULL,
  role        text NOT NULL CHECK (role IN ('consulted', 'informed')),
  member_id   uuid,
  team_id     uuid,
  agent_id    uuid,
  holder_id   uuid NOT NULL GENERATED ALWAYS AS (coalesce(member_id, team_id, agent_id)) STORED,
  created_at  timestamptz NOT NULL DEFAULT now(),
  created_by_member_id uuid,
  PRIMARY KEY (org_id, step_id, role, holder_id),
  FOREIGN KEY (org_id, step_id) REFERENCES baton.run_steps (org_id, id),
  FOREIGN KEY (org_id, member_id) REFERENCES baton.members (org_id, id),
  FOREIGN KEY (org_id, team_id) REFERENCES baton.teams (org_id, id),
  FOREIGN KEY (org_id, agent_id) REFERENCES baton.agents (org_id, id),
  FOREIGN KEY (org_id, created_by_member_id) REFERENCES baton.members (org_id, id),
  CONSTRAINT run_step_roles_holder_ck CHECK (num_nonnulls(member_id, team_id, agent_id) = 1)
);
CREATE INDEX run_step_roles_holder_ix ON baton.run_step_roles (org_id, holder_id, role, step_id);
-- at most 20 consulted and 50 informed per step: counted under the step row's lock
"""

OPEN_STEP = "state IN ('pending', 'running', 'blocked', 'unverified')"

CONCURRENT_INDEXES = (
    # people's load over steps (R59.6): open steps per responsible person, agent and team
    ConcurrentIndex(
        "run_steps_assignee_ix",
        "run_steps",
        "(org_id, assignee_member_id, state)",
        f"assignee_member_id IS NOT NULL AND {OPEN_STEP}",
    ),
    ConcurrentIndex(
        "run_steps_agent_ix",
        "run_steps",
        "(org_id, assignee_agent_id, state)",
        f"assignee_agent_id IS NOT NULL AND {OPEN_STEP}",
    ),
    ConcurrentIndex(
        "run_steps_team_ix",
        "run_steps",
        "(org_id, assignee_team_id, state)",
        f"assignee_team_id IS NOT NULL AND {OPEN_STEP}",
    ),
    # a plan's runs (Who does what, supersede moves)
    ConcurrentIndex("progress_runs_plan_ix", "progress_runs", "(org_id, plan_id, state)", "plan_id IS NOT NULL"),
)

VALIDATIONS = (Validation("run_steps", "run_steps_assignee_ck"), *LATER.validations)


def upgrade() -> None:
    execute(
        RUNS
        + STEPS
        + SESSIONS
        + STEP_ROLES
        + tenant_tables(["run_step_roles"])
        + app_grants(["run_step_roles"])
        + tracked_tables([("run_step_roles", (), ("step_id",))])
    )


def downgrade() -> None:
    forward_only()
