# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md, "Plans, assignment, the board, projects and teams".
"""Take requests as requests of kind ``take``, and the inbox kinds of assignments and expiring locks (ADR 0044).

Phase: expand; nothing to contract. The two kind checks are replaced by wider ones, and the new columns' checks
added, ``NOT VALID`` (new rows are checked at once, with a brief lock and no scan) and validated after the commit. A take request names who it is
for (``take_for``), why its decider was chosen (``decider_basis``) and the deciders it passed over (``passed_over``:
member ids, reasons and dates only). ``requests_take_open_uq`` keeps one open take request per requester (a person,
or an agent) and unit (R56.7); the indexes count a requester's open take requests in a project against the
organization's limits; ``requests_open_subject_ix`` finds the open requests about one unit (a take request's other
requests, withdrawn on accept, and a step's approval requests), and ``requests_open_approvals_ix`` a project's open
approval requests. They are built concurrently.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-21
"""

from baton_ddl import Column, ConcurrentIndex, ValidatedLater, Validation, execute, forward_only

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None

INBOX_KINDS = (
    "('request', 'decision', 'approval', 'mention', 'handoff', 'delegated_item', 'team_assignment', 'contention', "
    "'break', 'session_ended', 'change_not_applied', 'notice', 'assignment', 'consulted', 'informed', 'lock_expiring')"
)

LATER = ValidatedLater()

SCRIPT = (
    "ALTER TABLE baton.requests DROP CONSTRAINT requests_kind_check;\n"
    "ALTER TABLE baton.requests ADD CONSTRAINT requests_kind_check\n"
    "  CHECK (kind IN ('question', 'review', 'approval', 'handoff', 'take')) NOT VALID;\n"
    + LATER.columns(
        "requests",
        [
            Column("take_for", "text", "CONSTRAINT requests_take_for_ck CHECK (take_for IN ('person', 'agent'))"),
            Column(
                "decider_basis",
                "text",
                "CONSTRAINT requests_decider_basis_ck CHECK (decider_basis IN ('accountable', 'plan_owner', 'maintainer'))",
            ),
            # [{"member": uuid, "reason": "away" | "no_role", "until": date | null}], in the order passed over
            Column(
                "passed_over",
                "jsonb",
                "NOT NULL DEFAULT '[]'::jsonb CONSTRAINT requests_passed_over_ck CHECK (jsonb_typeof(passed_over) = 'array' AND jsonb_array_length(passed_over) <= 50)",
            ),
        ],
    )
    + "ALTER TABLE baton.requests ADD CONSTRAINT requests_take_ck\n"
    "  CHECK ((kind = 'take') = (take_for IS NOT NULL AND decider_basis IS NOT NULL)) NOT VALID;\n"
    "ALTER TABLE baton.inbox_items DROP CONSTRAINT inbox_items_kind_check;\n"
    f"ALTER TABLE baton.inbox_items ADD CONSTRAINT inbox_items_kind_check CHECK (kind IN {INBOX_KINDS}) NOT VALID;\n"
)

TAKE_OPEN = "kind = 'take' AND state = 'open'"

CONCURRENT_INDEXES = (
    ConcurrentIndex(
        "requests_take_open_uq",
        "requests",
        "(org_id, from_member_id, coalesce(from_agent_id, from_member_id), subject_ref)",
        TAKE_OPEN,
        unique=True,
    ),
    ConcurrentIndex(
        "requests_take_requester_ix", "requests", "(org_id, project_id, from_member_id, from_agent_id)", TAKE_OPEN
    ),
    ConcurrentIndex(
        "requests_open_subject_ix",
        "requests",
        "(org_id, subject_ref, created_at, id)",
        "state = 'open' AND subject_ref IS NOT NULL",
    ),
    ConcurrentIndex(
        "requests_open_approvals_ix",
        "requests",
        "(org_id, project_id, created_at, id)",
        "kind = 'approval' AND state = 'open'",
    ),
)

VALIDATIONS = (
    Validation("requests", "requests_kind_check"),
    Validation("requests", "requests_take_ck"),
    Validation("inbox_items", "inbox_items_kind_check"),
    *LATER.validations,
)


def upgrade() -> None:
    execute(SCRIPT)


def downgrade() -> None:
    forward_only()
