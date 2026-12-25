# The DDL follows docs/architecture/data-model.md, "Ledger" (pushed_commits).
"""A push names its unseen commits in a queue, and a job records them after the batch answers (contracts/hooks.md
"Pushed commits").

Phase: expand; nothing to contract. The running version records a push's unseen commits inside its batch and never
reads or writes the new table; the server that queues them and records them from the queue ships with this revision.

1. **``pushed_commits``**: one row per commit a ``push.intent`` batch named that had no live commit result and was not
   queued yet, keyed ``(org_id, source_id, sha)``, so every batch and retry of one push queues a commit once. It keeps
   what the result is recorded with: the project, the branch and the pusher's attribution (``pushed_by``: ids and the
   trust, never a name). The recorder deletes a row in the unit that records its result, so a stopped replica leaves
   the row queued and a replay finds the result recorded. Row-level security as every tenant table; the runtime role
   reads, inserts and deletes; the read-only role reads.
2. **``pushed_commits_queue_ix``** ``(org_id, queued_at, source_id, sha)``: the recorder takes an organization's
   oldest rows first, in the index's order, without a sort.
3. **``baton_pushed_commit_organizations()``**: the organizations with a queued commit, owned by ``baton_resolver``
   like ``baton_due_organizations``, read through its ``resolver_read`` policy on the table.

The revision first locks ``projects`` and ``sources`` in ``SHARE ROW EXCLUSIVE`` mode with ``NOWAIT``, which the new
table's foreign keys need, retried every 50 ms for at most 30 seconds: while a transaction of the running version
writes a project or a source, the revision waits without a queued lock request, so reads and writes go on meanwhile.
Nothing in those tables changes.

Forward fix: a table that proves wrong is left unread and dropped by a later contract revision once no server writes
it; a server without the recorder leaves queued rows where they are, and the next server with it records them.

Revision ID: 0085
Revises: 0084
Create Date: 2026-12-25
"""

from baton_ddl import app_grants, execute, foreign_keys, forward_only, lookup_policies, tenant_tables

revision = "0085"
down_revision = "0084"
branch_labels = None
depends_on = None

LOCKS = r"""
-- The locks first, with NOWAIT; a busy table releases what the attempt took (the savepoint).
DO $locks$
DECLARE
  give_up timestamptz := clock_timestamp() + interval '30 seconds';
BEGIN
  LOOP
    BEGIN
      LOCK TABLE baton.projects, baton.sources IN SHARE ROW EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0085 found projects or sources busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

TABLE = r"""
CREATE TABLE baton.pushed_commits (
  org_id     uuid NOT NULL,
  source_id  uuid NOT NULL,
  sha        text COLLATE "C" NOT NULL CHECK (sha ~ '^[0-9a-f]{40}([0-9a-f]{24})?$'),
  project_id uuid NOT NULL,
  branch     text NOT NULL CHECK (char_length(branch) <= 255),
  pushed_by  jsonb NOT NULL CHECK (jsonb_typeof(pushed_by) = 'object' AND pg_column_size(pushed_by) <= 2048),
  queued_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, source_id, sha)
);
CREATE INDEX pushed_commits_queue_ix ON baton.pushed_commits (org_id, queued_at, source_id, sha);
"""

ORGANIZATIONS = r"""
SET LOCAL ROLE baton_resolver;
-- The recorder's list of organizations with a queued commit.
CREATE FUNCTION baton.baton_pushed_commit_organizations() RETURNS SETOF uuid
  LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
  SELECT o.id FROM baton.organizations o
   WHERE EXISTS (SELECT 1 FROM baton.pushed_commits p WHERE p.org_id = o.id)
   ORDER BY o.id
$$;
REVOKE ALL ON FUNCTION baton.baton_pushed_commit_organizations() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_pushed_commit_organizations() TO baton_app;
RESET ROLE;
"""


def upgrade() -> None:
    # Reviewed 2026-12-25: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(
        LOCKS
        + TABLE
        + foreign_keys("pushed_commits", [("project_id", "projects"), ("source_id", "sources")])
        + tenant_tables(["pushed_commits"])
        + app_grants(["pushed_commits"], "SELECT, INSERT, DELETE")
        + lookup_policies("baton_resolver", "resolver_read", ["pushed_commits"])
        + ORGANIZATIONS
    )


def downgrade() -> None:
    forward_only()
