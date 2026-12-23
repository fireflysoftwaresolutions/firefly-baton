# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md (Execution; Identity and access; Live events, notices, idempotency
# keys) and ADR 0039.
"""baton watch's trust and notice, the admins' once-a-day sign-in notices, a session born offline, how a run ended,
and the pending sign-ins' unused broker request.

Phase: expand, except the drop of ``console_pending_sign_ins.broker_request``, a contract the code already made: no
model maps the column and nothing reads or writes it (the chooser's broker sign-in resumes through the broker
cookie's attempt).

1. **``device_watch`` in every trust check** (ADR 0039): the journal's ``journal_entries_trust_check``, which
   ``watch.observed`` and ``claim.conflict_observed`` need, and the 16 other checks that list the twelve trust levels
   (sessions, lessons, results, requests twice, handoffs, comments, approvals, checks, policies, projects, plan
   revisions, note and initiative sections, document aliases, corpus entries), so every table that records a trust
   accepts the kernel's thirteen. History tables carry no checks.
2. **``conflict_observed`` in ``session_notices_kind_check``** (D446): the holder session's notice when baton watch
   sees another member save inside its claim; the check lists the domain's ``NOTICE_KINDS``.
3. **``sign_in_notices_sent``** (D460, AC-395), a new tenant table: one mark per notice kind, member, provider and
   UTC day of database time, which the notices port inserts if absent (``ON CONFLICT ON CONSTRAINT
   sign_in_notices_sent_pkey DO NOTHING``) in the unit that tells the admins, so a restart or a second replica never
   tells them twice; the hourly job deletes the days before yesterday. Not tracked in history (the inbox notice is
   the record). Forced row-level security with the tenant policy; ``baton_app`` selects, inserts and deletes, never
   updates; deleting a provider deletes its marks (``ON DELETE CASCADE``). Ids, a fixed word and a date: no personal
   data, nothing for erasure.
4. **``console_pending_sign_ins.broker_request`` dropped**, with its check. Revision 0046 declared that check in its
   ``VALIDATIONS``; this revision lists it in ``RETIRED_VALIDATIONS``, so env.py no longer asks to validate it.
5. **``sessions.outage_from``** (D456): the start of the outage in which an outage replay created the session, which
   the later calls of a replay split over several calls fall back to (they bring no start, and the session has no
   live event before the replay). Null for a session started live. ``sessions_outage_from_ck``: never after the
   session's own start. The history table gets the column too.
6. **``client_events_live_ix``** (``client_events (org_id, session_id, client_seq) WHERE replayed IS FALSE``), built
   concurrently after the commit: ``received_before`` (the session's latest live event before a replay's first
   sequence) is one backward probe. On the primary key it read back over every event an earlier call of the same
   replay wrote: 18,994 rows removed by its filter for a replay of 19,000 events, one row on this index. The predicate
   is written as the statement writes it (``replayed IS false``): the planner does not prove that ``IS FALSE`` implies
   ``NOT replayed``, so an index on ``WHERE NOT replayed`` is never used by it.
7. **How a run ended** (D432, D453): ``progress_runs.ended_by_member_id`` with its foreign key to ``members`` (``NOT
   VALID``, validated after the commit) and the column on its history table; ``progress_runs_state_check`` accepts
   ``ended`` (``running``, ``blocked``, ``done``, ``ended``, ``orphaned``); ``progress_runs_ended_at_ck`` replaces
   ``progress_runs_check``: a ``done`` or ``ended`` run has an end time and no other has; ``progress_runs_ended_by_ck``:
   only a run with an end time names who ended it. ``end_reason_text_id`` exists already (it holds an end's reason).

Every check is dropped and added again ``NOT VALID`` under its own name (an earlier revision's ``VALIDATIONS`` may
name it), so each swap is a catalog change and new rows are checked at once; env.py validates them after the commit,
scanning under ``SHARE UPDATE EXCLUSIVE`` while reads and writes go on (the journal partition by partition). Every new
column is nullable without a default: only the catalog changes.

**Locks.** The revision first locks, in one order, every table it alters, with the history tables of the tracked
ones, in ``ACCESS EXCLUSIVE`` mode, then ``organizations``, ``members`` and ``identity_providers``, which the new
foreign keys reference, in ``SHARE ROW EXCLUSIVE`` mode. Each lock is asked with ``NOWAIT``: an attempt that finds a
table busy releases what it took and tries again 50 ms later, so the revision never waits for a lock while it holds
another, takes no part in a deadlock with the running version (which writes a session or a run, then its journal
entry), and no request queues behind a lock it waits for; requests wait only while it holds them all (the catalog
changes, well under a second). After 30 seconds of busy tables it fails, and the next ``alembic upgrade`` repeats it.

**Forward fix.** A rule here that proves wrong is changed by a new revision: a check dropped and added again with
the list it should have, ``DROP TABLE baton.sign_in_notices_sent`` (the marks only stop repeats within a day; the
port's in-process limiter takes over), ``ALTER TABLE … DROP COLUMN`` for a column nothing writes yet. The dropped
``broker_request`` held no value the running code reads; a new nullable column brings the shape back if a flow ever
needs it.

Revision ID: 0053
Revises: 0052
Create Date: 2026-12-23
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
)

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None

LATER = ValidatedLater()

TRUST_LEVELS = (
    "('system', 'device_hook', 'git_hook', 'device_cli', 'console', 'mcp_device', 'mcp_connector', 'cloud_runner', "
    "'cloud_reported', 'service', 'replayed', 'imported', 'device_watch')"
)
"""The kernel's ``TrustLevel`` values (contracts/events.md, "Trust levels")."""

TRUST_CHECKS = (
    ("approvals", "approvals_approver_trust_ck", "approver_trust"),
    ("checks", "checks_ran_by_trust_ck", "ran_by_trust"),
    ("comments", "comments_trust_ck", "trust"),
    ("corpus_entries", "corpus_entries_added_by_trust_ck", "added_by_trust"),
    ("document_aliases", "document_aliases_reported_by_trust_ck", "reported_by_trust"),
    ("handoffs", "handoffs_sender_trust_ck", "sender_trust"),
    ("initiative_sections", "initiative_sections_updated_by_trust_ck", "updated_by_trust"),
    ("journal_entries", "journal_entries_trust_check", "trust"),
    ("lessons", "lessons_recorded_trust_check", "recorded_trust"),
    ("note_sections", "note_sections_updated_by_trust_ck", "updated_by_trust"),
    ("plan_revisions", "plan_revisions_trust_ck", "trust"),
    ("policies", "policies_created_by_trust_ck", "created_by_trust"),
    ("projects", "projects_archived_by_trust_ck", "archived_by_trust"),
    ("requests", "requests_answered_by_trust_ck", "answered_by_trust"),
    ("requests", "requests_from_trust_ck", "from_trust"),
    ("results", "results_trust_ck", "trust"),
    ("sessions", "sessions_trust_check", "trust"),
)
"""(table, check, column): every check that listed the twelve trust levels at 0052."""

NOTICE_KINDS = (
    "('granted_from_queue', 'claim_lost', 'broken', 'lease_warning', 'max_hold_warning', 'handoff', 'request', "
    "'decision', 'lesson', 'conflict_after_outage', 'policy_changed', 'message', 'conflict_observed')"
)
"""The domain's ``NOTICE_KINDS`` (execution.domain.work)."""

LOCKED = (
    "sessions",
    "sessions_history",
    "progress_runs",
    "progress_runs_history",
    "session_notices",
    "console_pending_sign_ins",
    "journal_entries",
    *sorted({table for table, _, _ in TRUST_CHECKS} - {"sessions", "journal_entries"}),
)
"""The tables the revision alters (with the history of the tracked ones), locked ``ACCESS EXCLUSIVE``, in order."""

REFERENCED = ("organizations", "members", "identity_providers")
"""The tables the new foreign keys reference and the revision does not alter, locked ``SHARE ROW EXCLUSIVE``."""

LOCKS = r"""
-- Every lock first, in one order, each with NOWAIT; a busy table releases what the attempt took (the block's savepoint).
DO $locks$
DECLARE
  give_up timestamptz := clock_timestamp() + interval '30 seconds';
BEGIN
  LOOP
    BEGIN
      LOCK TABLE @LOCKED@ IN ACCESS EXCLUSIVE MODE NOWAIT;
      LOCK TABLE @REFERENCED@ IN SHARE ROW EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0053 found its tables busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
""".replace("@LOCKED@", ", ".join(f"baton.{name}" for name in LOCKED)).replace(
    "@REFERENCED@", ", ".join(f"baton.{name}" for name in REFERENCED)
)


def _widened(table: str, name: str, expression: str) -> str:
    """Drop the check ``name`` and add it again as ``expression``, ``NOT VALID`` until env.py validates it."""
    return f"ALTER TABLE baton.{table} DROP CONSTRAINT {name};\n" + LATER.check(table, name, expression)


TRUST = "".join(_widened(table, name, f"{column} IN {TRUST_LEVELS}") for table, name, column in TRUST_CHECKS)

NOTICES = _widened("session_notices", "session_notices_kind_check", f"kind IN {NOTICE_KINDS}")

SIGN_IN_NOTICES = r"""
CREATE TABLE baton.sign_in_notices_sent (    -- not tracked in history: the admins' inbox notice is the record
  org_id      uuid NOT NULL REFERENCES baton.organizations (id),
  kind        text NOT NULL CHECK (kind IN ('email_of_member', 'groups_unread')),
  member_id   uuid NOT NULL,
  provider_id uuid NOT NULL,
  day         date NOT NULL,                  -- the UTC day of database time the notice went out
  -- the notices port's INSERT ... ON CONFLICT DO NOTHING, and the hourly job's delete of the days before yesterday
  CONSTRAINT sign_in_notices_sent_pkey PRIMARY KEY (org_id, kind, member_id, provider_id, day),
  FOREIGN KEY (org_id, member_id) REFERENCES baton.members (org_id, id),
  FOREIGN KEY (org_id, provider_id) REFERENCES baton.identity_providers (org_id, id) ON DELETE CASCADE
);
"""

BROKER_REQUEST = "ALTER TABLE baton.console_pending_sign_ins DROP COLUMN broker_request;\n"

RETIRED_VALIDATIONS = (Validation("console_pending_sign_ins", "console_pending_sign_ins_broker_request_check"),)
"""Validations of earlier revisions whose constraint this one drops (with ``broker_request``): env.py skips them."""

OUTAGE = LATER.columns(
    "sessions",
    [Column("outage_from", "timestamptz", "CONSTRAINT sessions_outage_from_ck CHECK (outage_from <= started_at)")],
)

RUN_ENDS = (
    LATER.columns(
        "progress_runs",
        [
            Column(
                "ended_by_member_id",
                "uuid",
                "CONSTRAINT progress_runs_ended_by_ck CHECK (ended_by_member_id IS NULL OR ended_at IS NOT NULL)",
            )
        ],
    )
    + LATER.foreign_keys("progress_runs", [("ended_by_member_id", "members")])
    + _widened(
        "progress_runs",
        "progress_runs_state_check",
        "state IN ('running', 'blocked', 'done', 'ended', 'orphaned')",
    )
    + "ALTER TABLE baton.progress_runs DROP CONSTRAINT progress_runs_check;\n"
    + LATER.check("progress_runs", "progress_runs_ended_at_ck", "(state IN ('done', 'ended')) = (ended_at IS NOT NULL)")
)

VALIDATIONS = tuple(LATER.validations)

CONCURRENT_INDEXES = (
    # received_before: the session's latest live event before a replay's first sequence, one backward probe
    ConcurrentIndex("client_events_live_ix", "client_events", "(org_id, session_id, client_seq)", "replayed IS FALSE"),
)


def upgrade() -> None:
    # Reviewed 2026-12-23: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(
        LOCKS
        + TRUST
        + NOTICES
        + SIGN_IN_NOTICES
        + tenant_tables(["sign_in_notices_sent"])
        + app_grants(["sign_in_notices_sent"], "SELECT, INSERT, DELETE")
        + BROKER_REQUEST
        + OUTAGE
        + RUN_ENDS
    )


def downgrade() -> None:
    forward_only()
