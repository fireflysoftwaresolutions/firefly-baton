# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md, "Plans, assignment, the board, projects and teams".
"""A work item's plan, milestone, accountable, capability and board rank; its consulted and informed; the board's
WIP limits (ADR 0044, ADR 0045).

Phase: expand. The new ``work_items`` columns are nullable, added to the table and to its history table; their
checks and foreign keys are added ``NOT VALID`` (no scan under the table's lock) and validated after the commit.

**The board rank** (D150) is a fractional key compared byte by byte (``COLLATE "C"``) over the base-62 digits
``0-9A-Za-z``, which sort in that order. A new item goes last on every board: its default is ``a`` followed by ten
digits of ``work_item_rank_seq`` (``baton_board_rank_key``), larger than every key handed out before it. A move
computes a key between its neighbors' keys, and a key before the first one sorts below ``a``. The column is not yet
``NOT NULL``: ``work_items_board_rank_ck`` (added ``NOT VALID``, so new rows are checked at once) is validated after
0035 ranks the existing items, and a later release turns it into ``NOT NULL`` (contract), which the valid check
makes a catalog change.

``work_item_roles`` holds the consulted and the informed of an item (R54.2); an item's informed are its watchers.
0035 copies every ``watchers`` row into it, and the work repository writes both tables until the release that drops
``watchers`` (contract). ``board_wip_limits`` holds one row per board (a project, a plan or a team) and column.

The indexes on ``work_items`` serve the board's cells and counts, the milestone's counts and people's load; they are
built concurrently after the revisions commit.

Revision ID: 0030
Revises: 0029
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

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None

STATES = "('backlog', 'ready', 'in_progress', 'blocked', 'in_review', 'done')"

RANK = r"""
CREATE SEQUENCE baton.work_item_rank_seq AS bigint START 1 INCREMENT 1 NO CYCLE;
GRANT USAGE ON SEQUENCE baton.work_item_rank_seq TO baton_app;

-- The counter as a board rank: 'a' and ten base-62 digits (62^10 keys), so every key it gives sorts after the keys
-- it gave before, and keys a move puts before the first item sort below 'a'.
CREATE FUNCTION baton.baton_board_rank_key(p_counter bigint) RETURNS text
  LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE
  SET search_path = pg_catalog, baton, pg_temp AS $$
DECLARE
  digits constant text := '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz';
  rest bigint := p_counter;
  key text := '';
BEGIN
  IF rest < 0 THEN
    RAISE EXCEPTION 'a board rank counter is never negative' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  FOR i IN 1 .. 10 LOOP
    key := substr(digits, (rest % 62)::int + 1, 1) || key;
    rest := rest / 62;
  END LOOP;
  IF rest > 0 THEN
    RAISE EXCEPTION 'the board rank counter passed 62^10' USING ERRCODE = 'numeric_value_out_of_range';
  END IF;
  RETURN 'a' || key;
END $$;
REVOKE ALL ON FUNCTION baton.baton_board_rank_key(bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_board_rank_key(bigint) TO baton_app, baton_readonly;

CREATE FUNCTION baton.baton_next_board_rank() RETURNS text
  LANGUAGE sql VOLATILE
  SET search_path = pg_catalog, baton, pg_temp AS $$
  SELECT baton.baton_board_rank_key(nextval('baton.work_item_rank_seq'))
$$;
REVOKE ALL ON FUNCTION baton.baton_next_board_rank() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_next_board_rank() TO baton_app;
"""

LATER = ValidatedLater()

WORK_ITEMS = (
    LATER.columns(
        "work_items",
        [
            Column("plan_id", "uuid"),  # at most one plan (R26.9)
            Column("milestone_id", "uuid"),
            Column("accountable_member_id", "uuid"),  # R54.2
            Column(
                "capability",
                "text",
                "CONSTRAINT work_items_capability_ck CHECK (capability ~ '^[a-z][a-z0-9_]{0,39}$')",
            ),
            Column("board_rank", 'text COLLATE "C"'),
            Column(
                "lock_renewed_by",
                "text",
                "CONSTRAINT work_items_lock_renewed_by_ck CHECK (lock_renewed_by IN ('activity', 'step', 'claim', 'branch', 'action', 'watch'))",
            ),
        ],
    )
    + LATER.foreign_keys(
        "work_items",
        [("plan_id", "plans"), ("milestone_id", "milestones"), ("accountable_member_id", "members")],
    )
    + "ALTER TABLE baton.work_items ALTER COLUMN board_rank SET DEFAULT baton.baton_next_board_rank();\n"
    + "ALTER TABLE baton.work_items ADD CONSTRAINT work_items_board_rank_ck CHECK (board_rank IS NOT NULL) NOT VALID;\n"
    # an agent assignee keeps assignee_member_id = the agent's person (R54.1): a member and a team never together
    + "ALTER TABLE baton.work_items ADD CONSTRAINT work_items_assignee_ck\n"
    "  CHECK (num_nonnulls(assignee_member_id, assignee_team_id) <= 1) NOT VALID;\n"
)

TABLES = rf"""
CREATE TABLE baton.work_item_roles (           -- consulted and informed of an item (R54.2); watchers are informed people
  org_id      uuid NOT NULL,
  item_id     uuid NOT NULL,
  role        text NOT NULL CHECK (role IN ('consulted', 'informed')),
  member_id   uuid,
  team_id     uuid,
  agent_id    uuid,
  holder_id   uuid NOT NULL GENERATED ALWAYS AS (coalesce(member_id, team_id, agent_id)) STORED,
  created_at  timestamptz NOT NULL DEFAULT now(),
  created_by_member_id uuid,
  PRIMARY KEY (org_id, item_id, role, holder_id),
  FOREIGN KEY (org_id, item_id) REFERENCES baton.work_items (org_id, id),
  FOREIGN KEY (org_id, member_id) REFERENCES baton.members (org_id, id),
  FOREIGN KEY (org_id, team_id) REFERENCES baton.teams (org_id, id),
  FOREIGN KEY (org_id, agent_id) REFERENCES baton.agents (org_id, id),
  FOREIGN KEY (org_id, created_by_member_id) REFERENCES baton.members (org_id, id),
  CONSTRAINT work_item_roles_holder_ck CHECK (num_nonnulls(member_id, team_id, agent_id) = 1)
);
CREATE INDEX work_item_roles_holder_ix ON baton.work_item_roles (org_id, holder_id, role, item_id);
-- at most 20 consulted and 50 informed per item: counted under the item row's lock

CREATE TABLE baton.board_wip_limits (          -- R57.6, D140; one row per board and column
  org_id       uuid NOT NULL,
  project_id   uuid,
  plan_id      uuid,
  team_id      uuid,
  scope_id     uuid NOT NULL GENERATED ALWAYS AS (coalesce(project_id, plan_id, team_id)) STORED,
  state        text NOT NULL CHECK (state IN {STATES}),
  column_limit smallint NOT NULL CHECK (column_limit BETWEEN 1 AND 999),
  lane_limit   smallint CHECK (lane_limit BETWEEN 1 AND 999),
  version      integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, scope_id, state),
  FOREIGN KEY (org_id, project_id) REFERENCES baton.projects (org_id, id),
  FOREIGN KEY (org_id, plan_id) REFERENCES baton.plans (org_id, id),
  FOREIGN KEY (org_id, team_id) REFERENCES baton.teams (org_id, id),
  CONSTRAINT board_wip_limits_scope_ck CHECK (num_nonnulls(project_id, plan_id, team_id) = 1)
);
-- putBoardLimits replaces a board's rows in one transaction; BoardLimits.version is the highest row version
"""

OPEN = "state NOT IN ('done', 'canceled')"

CONCURRENT_INDEXES = (
    # the board's cells and counts (R57.12, NFR-17): a scope, a state, then the shared rank
    ConcurrentIndex(
        "work_items_board_project_ix",
        "work_items",
        "(org_id, project_id, state, board_rank, id)",
        "project_id IS NOT NULL",
    ),
    ConcurrentIndex(
        "work_items_board_plan_ix", "work_items", "(org_id, plan_id, state, board_rank, id)", "plan_id IS NOT NULL"
    ),
    ConcurrentIndex(
        "work_items_board_team_ix",
        "work_items",
        "(org_id, assignee_team_id, state, board_rank, id)",
        "assignee_team_id IS NOT NULL",
    ),
    ConcurrentIndex(
        "work_items_board_member_ix",
        "work_items",
        "(org_id, assignee_member_id, state, board_rank, id)",
        "assignee_member_id IS NOT NULL",
    ),
    # a milestone's counts, the accountable's work, people's load over agents
    ConcurrentIndex(
        "work_items_milestone_ix", "work_items", "(org_id, milestone_id, state)", "milestone_id IS NOT NULL"
    ),
    ConcurrentIndex(
        "work_items_accountable_ix",
        "work_items",
        "(org_id, accountable_member_id, state)",
        "accountable_member_id IS NOT NULL",
    ),
    ConcurrentIndex(
        "work_items_agent_ix",
        "work_items",
        "(org_id, assignee_agent_id, state)",
        f"assignee_agent_id IS NOT NULL AND {OPEN}",
    ),
    # as_of reads of a plan's work (ADR 0036: a history index per list column)
    ConcurrentIndex("work_items_history_plan_id_ix", "work_items_history", "(org_id, plan_id, sys_to_at)"),
)

VALIDATIONS = (Validation("work_items", "work_items_assignee_ck"), *LATER.validations)
# work_items_board_rank_ck is validated by 0035, after it ranks the existing items.


def upgrade() -> None:
    execute(
        RANK
        + WORK_ITEMS
        + TABLES
        + tenant_tables(["work_item_roles", "board_wip_limits"])
        + app_grants(["work_item_roles", "board_wip_limits"])
        + tracked_tables([("work_item_roles", (), ("item_id",)), ("board_wip_limits", (), ())])
    )


def downgrade() -> None:
    forward_only()
