# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md, "Retention, partitions and erasure" (history and positions).
"""History retention reads only the rows it removes: an index on the organization and the version's end in every
history table, and a mark of how far each organization's retention got, so a batch starts where the last one
stopped (ADR 0036).

Phase: expand; nothing to contract. ``baton_history_apply_retention(org, limit)`` keeps its signature, answer and
grants: the running server and the job call it as before.

**Why.** On the NFR-6 data set a retention cut from 13 to 3 months removed 20.4 million versions and positions in
403 s, each batch slower than the one before (median 112 ms, the slowest 535 ms). A batch read every history
partition before the cutoff from its first row: no index of a history table leads with the organization and
``sys_to_at``, so each read was a Seq Scan of the month's partition, every other organization's rows included, and
past the rows earlier batches had removed and vacuum had not yet reclaimed (up to 181,000 buffers a batch, 50,000 for
a month of claims that held none of the organization's rows any more). The positions were read the same way from the
organization's first one (35,000 buffers).

1. **``<history>_retention_ix``** on ``(org_id, sys_to_at)`` for each of the 61 history tables keyed by the
   organization (``organizations_history`` is keyed by ``(id, sys_to_at, …)`` already), declared in
   ``CONCURRENT_INDEXES``: env.py builds each on the parent only and then concurrently partition by partition after
   the commit, so the history inserts of every write go on; a partition created later gets its own when attached.
   On the NFR-6 data set the 377 indexes took 15 s and hold 253 MB, against 10 GB of history.
2. **``history_retention_marks``**, one row per organization that retention reached, written only by the function
   (``SELECT`` for the runtime and read-only roles, the tenant policy): the cutoff of the last batch, the partition
   it stopped in (``partition_name``), the end of the last version it removed there (``partition_from``) and the
   commit time of the last position it removed (``positions_from``). What it says holds for every later batch:
   none of the organization's rows ended before ``cutoff_at`` in a partition before ``partition_name`` (in the order
   the batch reads them: month, then table), none before ``partition_from`` in ``partition_name``, and no position
   committed before ``positions_from``. A version that ends later lands in this month's partition, and positions
   are committed in time order, so nothing ever appears behind the mark.
3. **``baton_history_apply_retention(p_org, p_limit)``** removes, as before, at most ``p_limit`` history rows of the
   organization the transaction set whose version ended before its cutoff, oldest month first, and at most
   ``p_limit`` of its ``journal_transactions`` rows committed before it, refusing under a legal hold, as the owner
   with the maintenance flag on. It now reads the organization ``FOR SHARE``, as the sessions' retention does, so a
   legal hold an admin sets while a batch runs waits for it. It locks the organization's mark, reads each partition
   from where the mark says the rows begin (a partition before ``partition_name`` from ``cutoff_at``, skipped when
   its month ended by then; ``partition_name`` from ``partition_from``; the rest from their first row) on
   ``<history>_retention_ix`` in ``sys_to_at`` order, and the positions from ``positions_from`` on
   ``journal_transactions_time_ix`` (their ``committed_at`` grows with their position), then moves the mark to where
   it stopped. A batch so reads the rows it removes and none that an earlier batch removed and vacuum has not yet
   reclaimed, in this run and the next one. A month the run passed is read again from its old cutoff once rows
   there cross the new one: only a month that ended before the mark's cutoff is skipped.

Revision ID: 0059
Revises: 0058
Create Date: 2026-12-23
"""

from baton_ddl import ConcurrentIndex, app_grants, execute, forward_only, tenant_tables

revision = "0059"
down_revision = "0058"
branch_labels = None
depends_on = None

HISTORY_TABLES = (
    "activities_history",
    "agent_capabilities_history",
    "agents_history",
    "approvals_history",
    "board_wip_limits_history",
    "break_glass_admins_history",
    "citations_history",
    "claim_patterns_history",
    "claims_history",
    "comments_history",
    "corpus_entries_history",
    "decisions_history",
    "delegations_history",
    "delivery_policies_history",
    "devices_history",
    "document_aliases_history",
    "findings_history",
    "handoff_items_history",
    "handoffs_history",
    "identity_group_mappings_history",
    "identity_links_history",
    "identity_providers_history",
    "initiative_contracts_history",
    "initiative_projects_history",
    "initiative_risks_history",
    "initiative_sections_history",
    "initiatives_history",
    "item_types_history",
    "labels_history",
    "lanes_history",
    "lessons_history",
    "member_away_periods_history",
    "member_capabilities_history",
    "member_identities_history",
    "members_history",
    "milestones_history",
    "note_sections_history",
    "plans_history",
    "policies_history",
    "progress_runs_history",
    "project_grants_history",
    "projects_history",
    "requests_history",
    "results_history",
    "run_step_roles_history",
    "run_steps_history",
    "schema_documents_history",
    "service_accounts_history",
    "sessions_history",
    "source_bindings_history",
    "sources_history",
    "step_dependencies_history",
    "team_members_history",
    "teams_history",
    "tokens_history",
    "verified_domains_history",
    "watchers_history",
    "work_item_dependencies_history",
    "work_item_labels_history",
    "work_item_roles_history",
    "work_items_history",
)
"""Every history table keyed by the organization at this revision; a history table a later revision adds declares its
own retention index."""

CONCURRENT_INDEXES = tuple(
    ConcurrentIndex(f"{table}_retention_ix", table, "(org_id, sys_to_at)") for table in HISTORY_TABLES
)

MARKS = r"""
CREATE TABLE baton.history_retention_marks (   -- how far each organization's history retention got (0059)
  org_id          uuid PRIMARY KEY REFERENCES baton.organizations (id),
  cutoff_at       timestamptz NOT NULL,        -- the cutoff of the batch that moved the mark
  partition_name  text,                        -- the history partition it stopped in, null before the first
  partition_from  timestamptz,                 -- the end of the last version it removed there
  positions_from  timestamptz                  -- the commit time of the last position it removed
);
CREATE TRIGGER history_retention_marks_no_truncate BEFORE TRUNCATE ON baton.history_retention_marks
  FOR EACH STATEMENT EXECUTE FUNCTION baton.baton_reject_truncate();
"""

RETENTION = r"""
CREATE OR REPLACE FUNCTION baton.baton_history_apply_retention(p_org uuid, p_limit integer) RETURNS bigint
  LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
DECLARE
  org record;
  v_cutoff timestamptz;
  mark record;
  mark_month text;
  mark_parent text;
  part record;
  lower_bound timestamptz;
  stopped text;
  stopped_from timestamptz;
  positions_end timestamptz;
  left_over bigint := p_limit;
  deleted bigint;
  last_end timestamptz;
  removed bigint := 0;
BEGIN
  IF p_org IS NULL OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 50000 THEN
    RAISE EXCEPTION 'an organization and a limit of 1 to 50,000 rows are required' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  IF nullif(current_setting('baton.org_id', true), '')::uuid IS DISTINCT FROM p_org THEN
    RAISE EXCEPTION 'baton.org_id must be the organization whose history is pruned' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT o.legal_hold, o.retention_months INTO org FROM baton.organizations o WHERE o.id = p_org FOR SHARE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'unknown organization' USING ERRCODE = 'no_data_found';
  END IF;
  IF org.legal_hold THEN
    RAISE EXCEPTION 'the organization is under a legal hold' USING ERRCODE = 'object_in_use';
  END IF;
  v_cutoff := now() - make_interval(months => org.retention_months);
  -- the organization's mark, locked until the batch commits: one batch of an organization moves it at a time
  INSERT INTO baton.history_retention_marks (org_id, cutoff_at) VALUES (p_org, '-infinity') ON CONFLICT (org_id) DO NOTHING;
  SELECT m.cutoff_at, m.partition_name, m.partition_from, m.positions_from INTO mark
    FROM baton.history_retention_marks m WHERE m.org_id = p_org FOR UPDATE;
  mark_month := substring(mark.partition_name FROM '_y([0-9]{4}m[0-9]{2})$');
  mark_parent := substring(mark.partition_name FROM '^(.*)_y[0-9]{4}m[0-9]{2}$');
  PERFORM set_config('baton.journal_maintenance', 'on', true);
  -- the partitions of every history table whose month begins before the cutoff, oldest first
  FOR part IN
    SELECT child.relname::text AS name,
           substring(child.relname FROM '_y([0-9]{4}m[0-9]{2})$') AS month,
           parent.relname::text AS parent,
           make_date(substring(child.relname FROM '_y([0-9]{4})m[0-9]{2}$')::int,
                     substring(child.relname FROM '_y[0-9]{4}m([0-9]{2})$')::int, 1) AS month_start,
           CASE WHEN parent.relname = 'organizations_history' THEN 'id' ELSE 'org_id' END AS tenant
      FROM pg_catalog.pg_inherits i
      JOIN pg_catalog.pg_class parent ON parent.oid = i.inhparent
      JOIN pg_catalog.pg_class child ON child.oid = i.inhrelid
      JOIN pg_catalog.pg_namespace n ON n.oid = parent.relnamespace
     WHERE n.nspname = 'baton' AND parent.relname LIKE '%\_history'
       AND child.relname ~ '_y[0-9]{4}m[0-9]{2}$'
       AND make_date(substring(child.relname FROM '_y([0-9]{4})m[0-9]{2}$')::int,
                     substring(child.relname FROM '_y[0-9]{4}m([0-9]{2})$')::int, 1) < v_cutoff
     ORDER BY substring(child.relname FROM '_y([0-9]{4}m[0-9]{2})$') COLLATE "C", parent.relname::text COLLATE "C"
  LOOP
    EXIT WHEN left_over <= 0;
    -- where the organization's rows past the cutoff can begin in this partition, by the mark
    lower_bound := CASE
      WHEN mark.partition_name IS NULL THEN '-infinity'::timestamptz
      WHEN part.name = mark.partition_name THEN mark.partition_from
      WHEN (part.month COLLATE "C", part.parent COLLATE "C") < (mark_month, mark_parent) THEN mark.cutoff_at
      ELSE '-infinity'::timestamptz
    END;
    CONTINUE WHEN lower_bound >= least((part.month_start + interval '1 month')::timestamptz, v_cutoff);
    -- the oldest versions first, on <history>_retention_ix (organizations_history: its primary key)
    EXECUTE format('WITH gone AS (DELETE FROM baton.%1$I WHERE ctid = ANY (ARRAY(SELECT ctid FROM baton.%1$I '
                   'WHERE %2$I = $1 AND sys_to_at < $2 AND sys_to_at >= $4 ORDER BY sys_to_at LIMIT $3)) '
                   'RETURNING sys_to_at) SELECT count(*), max(sys_to_at) FROM gone', part.name, part.tenant)
      INTO deleted, last_end
      USING p_org, v_cutoff, left_over, lower_bound;
    removed := removed + deleted;
    left_over := left_over - deleted;
    stopped := part.name;
    stopped_from := coalesce(last_end, lower_bound);
  END LOOP;
  WITH gone AS (
    DELETE FROM baton.journal_transactions t
     WHERE t.org_id = p_org AND t.position = ANY (ARRAY(
       SELECT k.position FROM baton.journal_transactions k
        WHERE k.org_id = p_org AND k.committed_at < v_cutoff
          AND k.committed_at >= coalesce(mark.positions_from, '-infinity'::timestamptz)
        ORDER BY k.committed_at, k.position LIMIT p_limit))
    RETURNING t.committed_at)
  SELECT count(*), max(g.committed_at) INTO deleted, positions_end FROM gone g;
  removed := removed + deleted;
  UPDATE baton.history_retention_marks m
     SET cutoff_at = CASE WHEN stopped IS NULL THEN m.cutoff_at ELSE v_cutoff END,
         partition_name = coalesce(stopped, m.partition_name),
         partition_from = CASE WHEN stopped IS NULL THEN m.partition_from ELSE stopped_from END,
         positions_from = coalesce(positions_end, m.positions_from)
   WHERE m.org_id = p_org;
  PERFORM set_config('baton.journal_maintenance', 'off', true);
  RETURN removed;
END $$;
"""


def upgrade() -> None:
    # Reviewed 2026-12-23: this file's DDL constants and the baton_ddl helpers' DDL, run as baton_owner at deployment;
    # no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(
        MARKS
        + tenant_tables(["history_retention_marks"])
        + "REVOKE ALL ON baton.history_retention_marks FROM PUBLIC;\n"
        + app_grants(["history_retention_marks"], "SELECT")
        + RETENTION
    )


def downgrade() -> None:
    forward_only()
