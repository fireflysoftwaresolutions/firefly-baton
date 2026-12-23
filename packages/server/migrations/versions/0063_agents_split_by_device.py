# ruff: noqa: E501, S608
# S608: the SQL is assembled from this file's constant table and column names; no value ever comes from input.
# The DDL follows docs/architecture/data-model.md, "Identity and access" (agents) and "Migrations".
"""One agent per person or service account, host kind and device or connector (R46.9, D559, D624): the agents the
label found are split and merged by device, and the full key replaces the label key and ``agents_device_uq``.

Phase: migrate and contract, with the server that finds and inserts agents by device (D624), whose readiness waits
for this revision. Revision 0056 added ``agents.device_id`` (expand); this revision ends what it began, in order:

1. **``agents_identity_uq``** (the label key) is dropped, in the revision's transaction, after ``agents`` is locked
   ``ACCESS EXCLUSIVE`` with ``NOWAIT``, retried every 50 ms for at most 30 seconds: the split gives one label to two
   or more agents of a person, which that key refuses. A server that still names it as its insert's conflict target
   (``SqlAgents.add`` before 0063) can register no new agent from then on; its existing agents go on working.
2. **The split and the merge**, by ``baton_split_agents_by_device(batch)``, created here, called outside the revision's
   transaction (``autocommit_block``) and dropped, once per organization (``baton_organizations()``; row-level
   security is forced for the owner too), under ``baton.history_backfill`` (revision 0034): every row keeps its
   version, nothing goes to history but the versions of the agents a merge removes, and no journal entry is written
   (the revision is the record; the journal keeps the agent ids it recorded). The procedure first writes the
   organization's plan to ``agent_split_plan`` (a table this revision creates and drops), so a run that stopped goes
   on with the plan it made:

   - Each agent's device is the one it names, else the one its first session (by start, then id) ran on, else none.
     Per person or service account, host kind and device (none included), the oldest agent there (by creation, then
     id) keeps it; the others merge into it.
   - A device the sessions of a person's agents of a host kind ran on, with no agent there, gets a new agent: a copy
     of the oldest agent that ran there (its person or service account, host kind, label, capacity, surfaces and
     capabilities, its creation and its version), with a UUIDv7 id.
   - A run that resumes adds what the plan lacks by the same rule: the agents, and the devices of the sessions the
     previous server began while the split stood still. Every row the plan holds stays as it is, since the steps
     that committed followed it: an agent keeps the device the plan gave it, and a keeper the plan names stays the
     keeper there, even for an agent the plan lacks whose creation sorts first.

   Then, in this order: the new agents; the open take requests that would become one agent's duplicates are
   withdrawn but the oldest (D642); every session follows the agent of its device, a batch of ``batch`` sessions per
   transaction by id, with each record that names an agent beside the session it was made in (results, checks,
   tokens, active intervals, log lines, run steps, plan revisions, comments, the sender and answerer of requests and
   handoffs, approvals, and the attribution of lessons, notes, policies, projects, corpus entries and aliases); in
   one transaction per organization, the sessions a merged agent still has, its capabilities (added to the agent it
   merges into), its roles (but those the other already holds), its assignments and every other column that names
   it go to the agent it merges into, the merged agent is deleted, and each agent that stays names its device. What
   names an agent and no session (an assignment, a role, a request's or handoff's addressee) stays with the agent
   that keeps the id. The last transaction per organization fails the revision when an agent has a session that
   began 30 seconds or more before the split began on another device than its own, or two agents share a person or
   service account, host kind and device, and names the first ten.
3. **``agents_owner_device_uq``** ``(org_id, coalesce(member_id, service_account_id), host_kind, device_id) NULLS NOT
   DISTINCT``, unique, built concurrently after the commit: one agent per person or service account, host kind and
   device, and one on no device. Once it is valid, env.py drops ``agents_device_uq`` concurrently, and this revision
   retires it (``RETIRED_INDEXES``), so no later ``alembic upgrade`` builds it again. The server's insert names
   ``ON CONFLICT (org_id, coalesce(member_id, service_account_id), host_kind, device_id) WHERE device_id IS NOT
   NULL``, which infers ``agents_device_uq`` until the full key is valid and the full key after, the agent on no
   device included. ``agents_history`` keeps ``device_id``; the policies and grants of ``agents`` stay as they are.

Revision ID: 0063
Revises: 0062
Create Date: 2026-12-23
"""

from alembic import context, op
from baton_ddl import ConcurrentIndex, execute, execute_outside_transaction, forward_only

revision = "0063"
down_revision = "0062"
branch_labels = None
depends_on = None

BATCH = 1000
"""Sessions per transaction of the split, unless ``alembic -x backfill_batch=<n>`` names another (the suite runs it
a session at a time, so the split crosses its batches)."""

UUID7 = (
    "encode(set_bit(set_bit(overlay(uuid_send(gen_random_uuid()) placing "
    "substring(int8send((extract(epoch FROM clock_timestamp()) * 1000)::bigint) FROM 3) FROM 1 FOR 6), 52, 1), 53, 1), "
    "'hex')::uuid"
)
"""A UUIDv7 from the database clock, as ``baton_ddl`` writes the backfill of plans and teams."""

SESSION_RECORDS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("active_intervals", (("agent_id", "session_id"),)),
    ("approvals", (("approver_agent_id", "approver_session_id"),)),
    ("checks", (("ran_by_agent_id", "ran_by_session_id"),)),
    ("comments", (("agent_id", "session_id"),)),
    ("corpus_entries", (("added_by_agent_id", "added_by_session_id"),)),
    ("document_aliases", (("reported_by_agent_id", "reported_by_session_id"),)),
    ("handoffs", (("sender_agent_id", "sender_session_id"), ("receiver_agent_id", "receiver_session_id"))),
    ("initiative_sections", (("updated_by_agent_id", "updated_by_session_id"),)),
    ("lessons", (("recorded_by_agent_id", "recorded_by_session_id"),)),
    ("note_sections", (("updated_by_agent_id", "updated_by_session_id"),)),
    ("plan_revisions", (("agent_id", "session_id"),)),
    ("policies", (("created_by_agent_id", "created_by_session_id"),)),
    ("projects", (("archived_by_agent_id", "archived_by_session_id"),)),
    ("requests", (("from_agent_id", "from_session_id"), ("answered_by_agent_id", "answered_by_session_id"))),
    ("results", (("agent_id", "session_id"),)),
    ("run_steps", (("assignee_agent_id", "session_id"),)),
    ("session_log_lines", (("agent_id", "session_id"),)),
    ("tokens", (("actor_agent_id", "session_id"),)),
)
"""Each table's columns that name an agent beside the session it acted in: they follow that session's agent."""

AGENT_ONLY: tuple[tuple[str, str], ...] = (
    ("requests", "to_agent_id"),
    ("run_step_roles", "agent_id"),
    ("work_item_roles", "agent_id"),
    ("work_items", "assignee_agent_id"),
)
"""The columns that name an agent with no session: they stay with the agent that keeps the id, and a merge moves
them. ``lanes.host_agent_id`` is the host's own text, ``journal_entries.agent_id`` is never rewritten, and
``agent_capabilities`` is merged by capability."""

KEEPER_OF_SESSION = (
    "JOIN baton.agent_split_plan p ON p.org_id = o AND p.agent_id = s.agent_id\n"
    "          LEFT JOIN baton.agent_split_plan k ON k.org_id = o AND k.agent_id = k.keeper_id AND k.owner_id = p.owner_id\n"
    "                AND k.host_kind = p.host_kind AND k.device_id IS NOT DISTINCT FROM s.device_id"
)
"""The plan row of a session's agent (``p``) and the agent that keeps the session's device for its person or service
account and host kind (``k``)."""


def follow_sessions(moves: str) -> str:
    """One statement: the sessions ``moves`` names (session, old agent, new agent) and every record that names their
    old agent beside them take the new agent; a table with two such pairs is updated once."""
    updates = []
    for table, pairs in SESSION_RECORDS:
        if len(pairs) == 1:
            ((agent, session),) = pairs
            updates.append(
                f"  moved_{table} AS (UPDATE baton.{table} t SET {agent} = m.new_agent FROM moves m\n"
                f"     WHERE t.org_id = o AND t.{session} = m.session_id AND t.{agent} = m.old_agent RETURNING 1),\n"
            )
            continue
        sets = ",\n".join(
            f"         {agent} = coalesce((SELECT m.new_agent FROM moves m WHERE m.session_id = t.{session} "
            f"AND m.old_agent = t.{agent}), t.{agent})"
            for agent, session in pairs
        )
        named = " OR ".join(f"t.{session} IN (SELECT m.session_id FROM moves m)" for _, session in pairs)
        updates.append(
            f"  moved_{table} AS (UPDATE baton.{table} t SET\n{sets}\n     WHERE t.org_id = o AND ({named}) RETURNING 1),\n"
        )
    return (
        f"WITH moves AS MATERIALIZED (\n{moves}),\n"
        + "".join(updates)
        + "  moved_sessions AS (UPDATE baton.sessions s SET agent_id = m.new_agent FROM moves m\n"
        "     WHERE s.org_id = o AND s.id = m.session_id AND s.agent_id = m.old_agent RETURNING 1)\n"
        "SELECT count(*) INTO moved FROM moved_sessions;\n"
    )


BATCH_MOVES = f"""
        SELECT s.id AS session_id, s.agent_id AS old_agent, k.keeper_id AS new_agent
          FROM baton.sessions s
          {KEEPER_OF_SESSION}
         WHERE s.org_id = o AND s.id > last_id AND s.id <= next_id AND k.keeper_id IS NOT NULL
           AND k.keeper_id <> s.agent_id
"""

MERGED_MOVES = f"""
        SELECT s.id AS session_id, s.agent_id AS old_agent, coalesce(k.keeper_id, p.keeper_id) AS new_agent
          FROM baton.sessions s
          {KEEPER_OF_SESSION}
         WHERE s.org_id = o AND p.agent_id <> p.keeper_id
"""
"""A merged agent's sessions the batches left (the previous version started them meanwhile): the agent of their
device, else the agent it merges into, so no session keeps it."""


def merge_columns() -> str:
    """Every column that names a merged agent takes the agent it merges into."""
    columns = [(table, agent) for table, pairs in SESSION_RECORDS for agent, _ in pairs] + list(AGENT_ONLY)
    return "".join(
        f"      UPDATE baton.{table} t SET {agent} = p.keeper_id FROM baton.agent_split_plan p\n"
        f"       WHERE t.org_id = o AND p.org_id = o AND t.{agent} = p.agent_id AND p.agent_id <> p.keeper_id;\n"
        for table, agent in columns
    )


def one_role_each(table: str, subject: str) -> str:
    """A role the agent a merged agent merges into would hold twice: the row of the agent that stays is kept, else
    the oldest."""
    return f"""
      DELETE FROM baton.{table} r
       USING (SELECT x.{subject}, x.role, x.agent_id,
                     row_number() OVER (PARTITION BY x.{subject}, x.role, coalesce(p.keeper_id, x.agent_id)
                                        ORDER BY (p.keeper_id IS NULL OR p.keeper_id = x.agent_id) DESC,
                                                 x.created_at, x.agent_id) AS n
                FROM baton.{table} x
                LEFT JOIN baton.agent_split_plan p ON p.org_id = o AND p.agent_id = x.agent_id
               WHERE x.org_id = o AND x.agent_id IS NOT NULL) d
       WHERE r.org_id = o AND r.{subject} = d.{subject} AND r.role = d.role AND r.agent_id = d.agent_id AND d.n > 1;
"""


LOCKS = r"""
-- The one lock first, with NOWAIT; a busy table releases what the attempt took (the block's savepoint).
DO $locks$
DECLARE
  give_up timestamptz := clock_timestamp() + interval '30 seconds';
BEGIN
  LOOP
    BEGIN
      LOCK TABLE baton.agents IN ACCESS EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0063 found its tables busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

LABEL_KEY = """
-- the label only names an agent (R46.9); a run that failed after this transaction committed dropped it already
DROP INDEX IF EXISTS baton.agents_identity_uq;
"""

PLAN = """
-- Each agent of an organization and the agent it becomes (itself when it stays), with the device a keeper names; a
-- row whose template is set is an agent the split adds. Kept across the split's commits, so a run that stopped goes
-- on with the plan it made (and adds what it lacks), and dropped with the procedure. Created, not replaced: a failed
-- run left it behind.
CREATE TABLE IF NOT EXISTS baton.agent_split_plan (
  org_id      uuid NOT NULL,
  agent_id    uuid NOT NULL,
  keeper_id   uuid NOT NULL,
  owner_id    uuid NOT NULL,
  host_kind   text NOT NULL,
  device_id   uuid,
  template_id uuid,
  PRIMARY KEY (org_id, agent_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS agent_split_plan_keeper_uq
  ON baton.agent_split_plan (org_id, owner_id, host_kind, device_id) NULLS NOT DISTINCT WHERE agent_id = keeper_id;
REVOKE ALL ON baton.agent_split_plan FROM PUBLIC;
"""

SPLIT = (
    r"""
-- No SET clause: a procedure with one cannot commit. Every name is qualified; the functions it calls set their own
-- path. Owned by baton_owner and callable by it only; session_user must be baton_owner for the backfill flag.
-- Replaced, not created: a run that failed after this revision's first transaction committed left it behind.
CREATE OR REPLACE PROCEDURE baton.baton_split_agents_by_device(p_batch integer)
  LANGUAGE plpgsql SECURITY INVOKER AS $split$
DECLARE
  o uuid;
  last_id uuid;
  next_id uuid;
  moved bigint;
  missing bigint;
  named text;
  -- Sessions that began before this were committed before the split started (no transaction runs longer than 30
  -- seconds), so the plan and the batches saw them.
  existed_before timestamptz := clock_timestamp() - interval '30 seconds';
BEGIN
  IF p_batch IS NULL OR p_batch < 1 THEN
    RAISE EXCEPTION 'a split batch holds at least one session' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  FOR o IN SELECT baton.baton_organizations() LOOP
    -- 1. the plan: on the first run the whole of it; on a run that resumes, what it lacks, by the same rule (the
    --    agents and the devices of sessions the previous server added while the split stood still), with every row
    --    it holds kept as it is, since the steps that committed already followed them
    PERFORM set_config('baton.history_backfill', 'on', true);
    PERFORM set_config('baton.org_id', o::text, true);
    INSERT INTO baton.agent_split_plan (org_id, agent_id, keeper_id, owner_id, host_kind, device_id, template_id)
    WITH planned AS MATERIALIZED (
      SELECT p.agent_id, p.keeper_id, p.owner_id, p.host_kind, p.device_id
        FROM baton.agent_split_plan p WHERE p.org_id = o),
    seat AS MATERIALIZED (
      SELECT a.id, coalesce(a.member_id, a.service_account_id) AS owner_id, a.host_kind, a.device_id, a.created_at
        FROM baton.agents a WHERE a.org_id = o),
    first_session AS MATERIALIZED (
      SELECT DISTINCT ON (s.agent_id) s.agent_id, s.device_id
        FROM baton.sessions s WHERE s.org_id = o
       ORDER BY s.agent_id, s.started_at, s.id),
    -- the device an agent names, else its first session's, else none; the plan's own rows stay as they are
    homed AS MATERIALIZED (
      SELECT a.id, a.owner_id, a.host_kind, a.created_at, p.agent_id IS NOT NULL AS planned,
             CASE WHEN a.device_id IS NOT NULL THEN a.device_id ELSE f.device_id END AS home
        FROM seat a
        LEFT JOIN planned p ON p.agent_id = a.id
        LEFT JOIN first_session f ON f.agent_id = a.id),
    -- per person or service account, host kind and device: the keeper the plan names (an agent it adds included),
    -- else the oldest agent there
    kept AS MATERIALIZED (
      SELECT DISTINCT ON (c.owner_id, c.host_kind, c.home) c.owner_id, c.host_kind, c.home, c.keeper_id
        FROM (SELECT p.owner_id, p.host_kind, p.device_id AS home, p.agent_id AS keeper_id, true AS planned,
                     NULL::timestamptz AS created_at
                FROM planned p WHERE p.agent_id = p.keeper_id
              UNION ALL
              SELECT h.owner_id, h.host_kind, h.home, h.id, false, h.created_at FROM homed h WHERE NOT h.planned) c
       ORDER BY c.owner_id, c.host_kind, c.home, c.planned DESC, c.created_at, c.keeper_id),
    used AS MATERIALIZED (          -- each device (none included) the sessions ran on, and the oldest agent there
      SELECT DISTINCT ON (h.owner_id, h.host_kind, s.device_id) h.owner_id, h.host_kind, s.device_id,
             h.id AS template_id
        FROM baton.sessions s JOIN homed h ON h.id = s.agent_id
       WHERE s.org_id = o
       ORDER BY h.owner_id, h.host_kind, s.device_id, h.created_at, h.id),
    added AS MATERIALIZED (         -- a device no agent of the seat is at home on: a new agent
      SELECT u.owner_id, u.host_kind, u.device_id, u.template_id, @UUID7@ AS id
        FROM used u
       WHERE NOT EXISTS (SELECT 1 FROM kept k WHERE k.owner_id = u.owner_id AND k.host_kind = u.host_kind
                           AND k.home IS NOT DISTINCT FROM u.device_id))
    SELECT o, h.id, k.keeper_id, h.owner_id, h.host_kind, h.home, NULL::uuid
      FROM homed h
      JOIN kept k ON k.owner_id = h.owner_id AND k.host_kind = h.host_kind AND k.home IS NOT DISTINCT FROM h.home
     WHERE NOT h.planned
    UNION ALL
    SELECT o, d.id, d.id, d.owner_id, d.host_kind, d.device_id, d.template_id FROM added d;
    COMMIT;

    -- 2. the new agents, as the agent they copy is (its creation and its version: no version begins)
    PERFORM set_config('baton.history_backfill', 'on', true);
    PERFORM set_config('baton.org_id', o::text, true);
    INSERT INTO baton.agents (org_id, id, member_id, service_account_id, host_kind, label, surfaces, capacity,
                              device_id, created_at, version, sys_from_txn, sys_from_at)
    SELECT t.org_id, p.agent_id, t.member_id, t.service_account_id, t.host_kind, t.label, t.surfaces, t.capacity,
           p.device_id, t.created_at, 1, t.sys_from_txn, t.sys_from_at
      FROM baton.agent_split_plan p JOIN baton.agents t ON t.org_id = o AND t.id = p.template_id
     WHERE p.org_id = o AND p.template_id IS NOT NULL
    ON CONFLICT (org_id, id) DO NOTHING;
    INSERT INTO baton.agent_capabilities (org_id, agent_id, capability, sys_from_txn, sys_from_at)
    SELECT c.org_id, p.agent_id, c.capability, c.sys_from_txn, c.sys_from_at
      FROM baton.agent_split_plan p JOIN baton.agent_capabilities c ON c.org_id = o AND c.agent_id = p.template_id
     WHERE p.org_id = o AND p.template_id IS NOT NULL
    ON CONFLICT DO NOTHING;
    COMMIT;

    -- 3. open take requests one agent would hold twice for the same work: the oldest stands, the others are withdrawn
    PERFORM set_config('baton.history_backfill', 'on', true);
    PERFORM set_config('baton.org_id', o::text, true);
    WITH ranked AS (
      SELECT r.id, row_number() OVER (PARTITION BY r.from_member_id, r.subject_ref,
                                                   coalesce(k.keeper_id, p.keeper_id)
                                      ORDER BY r.created_at, r.id) AS n
        FROM baton.requests r
        JOIN baton.agent_split_plan p ON p.org_id = o AND p.agent_id = r.from_agent_id
        LEFT JOIN baton.sessions s ON s.org_id = o AND s.id = r.from_session_id
        LEFT JOIN baton.agent_split_plan k ON k.org_id = o AND k.agent_id = k.keeper_id AND k.owner_id = p.owner_id
              AND k.host_kind = p.host_kind AND s.id IS NOT NULL AND k.device_id IS NOT DISTINCT FROM s.device_id
       WHERE r.org_id = o AND r.kind = 'take' AND r.state = 'open')
    UPDATE baton.requests r SET state = 'withdrawn'
      FROM ranked f
     WHERE r.org_id = o AND r.id = f.id AND f.n > 1;
    COMMIT;

    -- 4. sessions follow the agent of their device, with what was recorded in them, by session id
    last_id := '00000000-0000-0000-0000-000000000000';
    LOOP
      PERFORM set_config('baton.history_backfill', 'on', true);
      PERFORM set_config('baton.org_id', o::text, true);
      next_id := NULL;
      SELECT b.id INTO next_id
        FROM (SELECT s.id FROM baton.sessions s WHERE s.org_id = o AND s.id > last_id ORDER BY s.id LIMIT p_batch) b
       ORDER BY b.id DESC LIMIT 1;
      EXIT WHEN next_id IS NULL;
@BATCH_MOVES@
      last_id := next_id;
      COMMIT;
    END LOOP;

    -- 5. the merged agents: what still names them goes to the agent they merge into, then they go; 6. each agent
    -- that stays names its device (after the merge, so no two agents share one even for a moment)
    PERFORM set_config('baton.history_backfill', 'on', true);
    PERFORM set_config('baton.org_id', o::text, true);
    IF EXISTS (SELECT 1 FROM baton.agent_split_plan p JOIN baton.agents a ON a.org_id = o AND a.id = p.agent_id
                WHERE p.org_id = o AND p.agent_id <> p.keeper_id) THEN
@MERGED_MOVES@
      INSERT INTO baton.agent_capabilities (org_id, agent_id, capability, sys_from_txn, sys_from_at)
      SELECT c.org_id, p.keeper_id, c.capability, c.sys_from_txn, c.sys_from_at
        FROM baton.agent_split_plan p JOIN baton.agent_capabilities c ON c.org_id = o AND c.agent_id = p.agent_id
       WHERE p.org_id = o AND p.agent_id <> p.keeper_id
      ON CONFLICT DO NOTHING;
@ROLES@
@COLUMNS@
      DELETE FROM baton.agents a USING baton.agent_split_plan p
       WHERE a.org_id = o AND p.org_id = o AND a.id = p.agent_id AND p.agent_id <> p.keeper_id;
    END IF;
    UPDATE baton.agents a SET device_id = p.device_id
      FROM baton.agent_split_plan p
     WHERE a.org_id = o AND p.org_id = o AND a.id = p.agent_id AND p.agent_id = p.keeper_id
       AND p.template_id IS NULL AND p.device_id IS NOT NULL AND a.device_id IS DISTINCT FROM p.device_id;
    COMMIT;

    -- 7. checked once more in one transaction: every session that existed before the split began runs under the
    -- agent of its device, and no two agents share a person or service account, host kind and device
    PERFORM set_config('baton.org_id', o::text, true);
    SELECT count(*), string_agg(u.id::text, ', ' ORDER BY u.id) FILTER (WHERE u.n <= 10) INTO missing, named
      FROM (SELECT d.id, row_number() OVER (ORDER BY d.id) AS n
              FROM (SELECT DISTINCT a.id
                      FROM baton.sessions s JOIN baton.agents a ON a.org_id = o AND a.id = s.agent_id
                     WHERE s.org_id = o AND s.started_at < existed_before
                       AND s.device_id IS DISTINCT FROM a.device_id) d) u;
    IF missing > 0 THEN
      RAISE EXCEPTION 'organization %: % agents with sessions on another device than their own (agents %)',
        o, missing, named;
    END IF;
    SELECT count(*), string_agg(u.ids, '; ' ORDER BY u.ids) FILTER (WHERE u.n <= 10) INTO missing, named
      FROM (SELECT g.ids, row_number() OVER (ORDER BY g.ids) AS n
              FROM (SELECT string_agg(a.id::text, ', ' ORDER BY a.id) AS ids
                      FROM baton.agents a WHERE a.org_id = o
                     GROUP BY coalesce(a.member_id, a.service_account_id), a.host_kind, a.device_id
                    HAVING count(*) > 1) g) u;
    IF missing > 0 THEN
      RAISE EXCEPTION 'organization %: % keys of a person or service account, host kind and device held by two agents '
        '(agents %)', o, missing, named;
    END IF;
    COMMIT;
  END LOOP;
END $split$;
REVOKE ALL ON PROCEDURE baton.baton_split_agents_by_device(integer) FROM PUBLIC;
""".replace("@UUID7@", UUID7)
    .replace("@BATCH_MOVES@", follow_sessions(BATCH_MOVES))
    .replace("@MERGED_MOVES@", follow_sessions(MERGED_MOVES))
    .replace("@ROLES@", one_role_each("work_item_roles", "item_id") + one_role_each("run_step_roles", "step_id"))
    .replace("@COLUMNS@", merge_columns())
)

DROP_SPLIT = """
DROP PROCEDURE baton.baton_split_agents_by_device(integer);
DROP TABLE baton.agent_split_plan;
"""

CONCURRENT_INDEXES = (
    # one agent per person or service account, host kind and device, and one on none (R46.9); the lookup by device
    ConcurrentIndex(
        "agents_owner_device_uq",
        "agents",
        "(org_id, coalesce(member_id, service_account_id), host_kind, device_id) NULLS NOT DISTINCT",
        unique=True,
        drops=("agents_device_uq",),
    ),
)

RETIRED_INDEXES = ("agents_device_uq",)
"""0056's partial key, which the full key replaces: env.py no longer builds it."""


def upgrade() -> None:
    batch = int(context.get_x_argument(as_dictionary=True).get("backfill_batch", BATCH))
    # Reviewed 2026-12-23: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + LABEL_KEY + PLAN + SPLIT)
    # the batches commit on their own, outside this revision's transaction (env.py runs each revision in its own)
    with op.get_context().autocommit_block():
        execute_outside_transaction(f"CALL baton.baton_split_agents_by_device({batch})")
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(DROP_SPLIT)


def downgrade() -> None:
    forward_only()
