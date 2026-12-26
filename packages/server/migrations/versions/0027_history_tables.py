# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md, "Journal positions and history tables".
"""History tables kept by triggers, so every tracked state reads as of any journal position (ADR 0036).

Phase: expand; nothing to contract. ``baton_track_history(table, excluded, lists)`` gives a tracked table:

1. ``sys_from_txn`` and ``sys_from_at``, the transaction and time its current version began. Rows written before
   this revision get the nil transaction and ``-infinity`` (they exist at every kept position); the columns are
   added with constant defaults, which rewrite nothing, and the defaults are dropped at once.
2. ``<table>_history``: the table's columns (types only: a column the table relaxes later must not refuse a copy)
   plus ``sys_to_txn`` and ``sys_to_at``, partitioned by month of ``sys_to_at``, keyed by the table's key with
   ``sys_to_at`` and ``sys_from_txn``, with a list index per column in ``lists``.
3. ``<table>_history_stamp`` (``BEFORE INSERT OR UPDATE``): an insert, or an update of a tracked column, begins a
   version in the transaction; an update of ``excluded`` columns only (heartbeats, view marks) keeps the version,
   and the stamps can never be written by the caller.
4. ``<table>_history_copy`` (``AFTER UPDATE`` of the version, ``AFTER DELETE``; a definer function, since the runtime
   role may only read history): the ended version goes to the history table, unless it began in the same
   transaction (no zero-length versions) or the maintenance flag is on (erasure rewrites history itself).
5. ``<table>_history_require_position`` (deferred constraint triggers): at commit, a tracked change without its
   journal position raises BT004; an update of excluded columns only needs none.
6. Grants and guards: ``SELECT`` for ``baton_app`` and ``baton_readonly``, the tenant policy, and the journal's
   mutation guards, so only the owner inside a maintenance function changes a history row.

The as_of lists of claims, sessions and handoffs by project read their current rows on ``claims_as_of_ix``,
``sessions_as_of_ix`` and ``handoffs_as_of_ix``, built concurrently after the commit.

Insert-only tables get the stamp and the position check on insert only, and no history table. History partitions
are created ahead with the journal's (``baton_journal_ensure_partitions``) and dropped with them once empty.
``baton_erase_member_history(member)`` rewrites the personal columns of an erased member's history rows from the
pseudonyms of the state rows, in the erasure's transaction.

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-21
"""

from baton_ddl import ConcurrentIndex, execute, forward_only

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None

FUNCTIONS = r"""
-- An insert, or an update that changes a tracked column, begins a version in this transaction. The arguments name
-- the excluded (volatile, not journaled) columns.
CREATE FUNCTION baton.baton_history_stamp() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
DECLARE
  untracked text[] := coalesce(TG_ARGV::text[], '{}') || ARRAY['sys_from_txn', 'sys_from_at'];
BEGIN
  IF TG_OP = 'INSERT' OR (to_jsonb(NEW) - untracked) IS DISTINCT FROM (to_jsonb(OLD) - untracked) THEN
    NEW.sys_from_txn := baton.baton_txn();
    NEW.sys_from_at := now();
  ELSE
    NEW.sys_from_txn := OLD.sys_from_txn;
    NEW.sys_from_at := OLD.sys_from_at;
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION baton.baton_history_stamp() FROM PUBLIC;

-- The version that ended goes to <table>_history, named by the ending transaction. The runtime role cannot write
-- history, so the copy runs as the owner; the tenant policy still decides which organization's rows it may write.
CREATE FUNCTION baton.baton_history_copy() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
DECLARE
  t uuid;
BEGIN
  IF current_setting('baton.journal_maintenance', true) = 'on' THEN
    RETURN NULL;
  END IF;
  t := baton.baton_txn();
  IF OLD.sys_from_txn = t THEN
    RETURN NULL;              -- the version began in this transaction: no reader ever saw it
  END IF;
  EXECUTE format('INSERT INTO baton.%1$I SELECT * FROM jsonb_populate_record(NULL::baton.%1$I, $1)',
                 TG_TABLE_NAME || '_history')
    USING to_jsonb(OLD) || jsonb_build_object('sys_to_txn', t, 'sys_to_at', now());
  RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION baton.baton_history_copy() FROM PUBLIC;

-- At commit: a tracked change commits only with its journal entry and position (baton_commit_position()).
CREATE FUNCTION baton.baton_history_require_position() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
BEGIN
  IF nullif(current_setting('baton.position', true), '') IS NULL THEN
    RAISE EXCEPTION '% changed without a journal position', TG_TABLE_NAME
      USING ERRCODE = 'BT004', HINT = 'append the change''s journal entry; the unit of work then calls baton_commit_position()';
  END IF;
  RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION baton.baton_history_require_position() FROM PUBLIC;

-- The migration helper: everything a tracked table needs (the revision's docstring lists it). A table without
-- org_id (organizations) keys its tenant policy on id.
CREATE FUNCTION baton.baton_track_history(p_table text, p_excluded text[], p_lists text[]) RETURNS void
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
DECLARE
  history text := p_table || '_history';
  tenant text;
  key_columns text;
  col record;
  list text;
  args text;
BEGIN
  IF to_regclass('baton.' || p_table) IS NULL THEN
    RAISE EXCEPTION 'baton.% does not exist', p_table USING ERRCODE = 'undefined_table';
  END IF;
  tenant := CASE WHEN EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = ('baton.' || p_table)::regclass
                                AND a.attname = 'org_id' AND NOT a.attisdropped) THEN 'org_id' ELSE 'id' END;
  IF EXISTS (SELECT 1 FROM unnest(p_excluded) e WHERE NOT EXISTS (
               SELECT 1 FROM pg_attribute a WHERE a.attrelid = ('baton.' || p_table)::regclass
                  AND a.attname = e AND NOT a.attisdropped)) THEN
    RAISE EXCEPTION 'an excluded column of % does not exist', p_table USING ERRCODE = 'undefined_column';
  END IF;

  EXECUTE format('ALTER TABLE baton.%I ADD COLUMN sys_from_txn uuid NOT NULL DEFAULT %L, '
                 'ADD COLUMN sys_from_at timestamptz NOT NULL DEFAULT %L',
                 p_table, '00000000-0000-0000-0000-000000000000', '-infinity');
  EXECUTE format('ALTER TABLE baton.%I ALTER COLUMN sys_from_txn DROP DEFAULT, ALTER COLUMN sys_from_at DROP DEFAULT',
                 p_table);

  SELECT string_agg(quote_ident(a.attname), ', ' ORDER BY k.ord) INTO key_columns
    FROM pg_index i
    CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord)
    JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum
   WHERE i.indrelid = ('baton.' || p_table)::regclass AND i.indisprimary;
  IF key_columns IS NULL THEN
    RAISE EXCEPTION 'baton.% has no primary key', p_table USING ERRCODE = 'invalid_table_definition';
  END IF;

  EXECUTE format('CREATE TABLE baton.%I (LIKE baton.%I, sys_to_txn uuid NOT NULL, sys_to_at timestamptz NOT NULL) '
                 'PARTITION BY RANGE (sys_to_at)', history, p_table);
  FOR col IN
    SELECT a.attname FROM pg_attribute a
     WHERE a.attrelid = ('baton.' || history)::regclass AND a.attnum > 0 AND NOT a.attisdropped AND a.attnotnull
       AND a.attname NOT IN ('sys_from_txn', 'sys_to_txn', 'sys_to_at')
       AND a.attname NOT IN (SELECT a2.attname FROM pg_index i
                               CROSS JOIN LATERAL unnest(i.indkey) AS k(attnum)
                               JOIN pg_attribute a2 ON a2.attrelid = i.indrelid AND a2.attnum = k.attnum
                              WHERE i.indrelid = ('baton.' || p_table)::regclass AND i.indisprimary)
  LOOP
    EXECUTE format('ALTER TABLE baton.%I ALTER COLUMN %I DROP NOT NULL', history, col.attname);
  END LOOP;
  EXECUTE format('ALTER TABLE baton.%I ADD CONSTRAINT %I PRIMARY KEY (%s, sys_to_at, sys_from_txn)',
                 history, history || '_pkey', key_columns);
  FOREACH list IN ARRAY p_lists LOOP
    EXECUTE format('CREATE INDEX %I ON baton.%I (%I, %I, sys_to_at)', history || '_' || list || '_ix', history,
                   tenant, list);
  END LOOP;

  EXECUTE format('ALTER TABLE baton.%I ENABLE ROW LEVEL SECURITY', history);
  EXECUTE format('ALTER TABLE baton.%I FORCE ROW LEVEL SECURITY', history);
  EXECUTE format($policy$CREATE POLICY tenant_isolation ON baton.%I
                   USING (%I = nullif(current_setting('baton.org_id', true), '')::uuid)
                   WITH CHECK (%I = nullif(current_setting('baton.org_id', true), '')::uuid)$policy$,
                 history, tenant, tenant);
  EXECUTE format('REVOKE ALL ON baton.%I FROM PUBLIC', history);
  EXECUTE format('GRANT SELECT ON baton.%I TO baton_app, baton_readonly', history);
  EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE OR DELETE ON baton.%I FOR EACH ROW '
                 'EXECUTE FUNCTION baton.baton_reject_mutation()', history || '_no_mutation', history);
  EXECUTE format('CREATE TRIGGER %I BEFORE TRUNCATE ON baton.%I FOR EACH STATEMENT '
                 'EXECUTE FUNCTION baton.baton_reject_truncate()', history || '_no_truncate', history);

  SELECT coalesce(string_agg(quote_literal(e), ', '), '') INTO args FROM unnest(p_excluded) e;
  EXECUTE format('CREATE TRIGGER %I BEFORE INSERT OR UPDATE ON baton.%I FOR EACH ROW '
                 'EXECUTE FUNCTION baton.baton_history_stamp(%s)', history || '_stamp', p_table, args);
  EXECUTE format('CREATE TRIGGER %I AFTER UPDATE ON baton.%I FOR EACH ROW '
                 'WHEN (OLD.sys_from_txn IS DISTINCT FROM NEW.sys_from_txn) '
                 'EXECUTE FUNCTION baton.baton_history_copy()', history || '_copy', p_table);
  EXECUTE format('CREATE TRIGGER %I AFTER DELETE ON baton.%I FOR EACH ROW '
                 'EXECUTE FUNCTION baton.baton_history_copy()', history || '_copy_delete', p_table);
  EXECUTE format('CREATE CONSTRAINT TRIGGER %I AFTER INSERT OR DELETE ON baton.%I DEFERRABLE INITIALLY DEFERRED '
                 'FOR EACH ROW EXECUTE FUNCTION baton.baton_history_require_position()',
                 history || '_require_position', p_table);
  EXECUTE format('CREATE CONSTRAINT TRIGGER %I AFTER UPDATE ON baton.%I DEFERRABLE INITIALLY DEFERRED '
                 'FOR EACH ROW WHEN (OLD.sys_from_txn IS DISTINCT FROM NEW.sys_from_txn) '
                 'EXECUTE FUNCTION baton.baton_history_require_position()',
                 history || '_require_position_update', p_table);
END $$;
REVOKE ALL ON FUNCTION baton.baton_track_history(text, text[], text[]) FROM PUBLIC;

-- An insert-only table: a row exists from its transaction on, so it needs its stamp and its position, no history.
CREATE FUNCTION baton.baton_track_inserts(p_table text) RETURNS void
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
BEGIN
  EXECUTE format('ALTER TABLE baton.%I ADD COLUMN sys_from_txn uuid NOT NULL DEFAULT %L, '
                 'ADD COLUMN sys_from_at timestamptz NOT NULL DEFAULT %L',
                 p_table, '00000000-0000-0000-0000-000000000000', '-infinity');
  EXECUTE format('ALTER TABLE baton.%I ALTER COLUMN sys_from_txn DROP DEFAULT, ALTER COLUMN sys_from_at DROP DEFAULT',
                 p_table);
  EXECUTE format('CREATE TRIGGER %I BEFORE INSERT ON baton.%I FOR EACH ROW '
                 'EXECUTE FUNCTION baton.baton_history_stamp()', p_table || '_history_stamp', p_table);
  EXECUTE format('CREATE CONSTRAINT TRIGGER %I AFTER INSERT ON baton.%I DEFERRABLE INITIALLY DEFERRED '
                 'FOR EACH ROW EXECUTE FUNCTION baton.baton_history_require_position()',
                 p_table || '_history_require_position', p_table);
END $$;
REVOKE ALL ON FUNCTION baton.baton_track_inserts(text) FROM PUBLIC;
"""

# (table, excluded columns, history list columns): data-model.md, the tracked tables and their excluded columns.
TRACKED: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("organizations", (), ()),
    ("teams", (), ()),
    ("team_members", (), ()),
    ("members", (), ()),
    ("service_accounts", (), ()),
    ("agents", (), ()),
    ("agent_capabilities", (), ()),
    ("devices", ("last_seen_at",), ("member_id",)),
    ("delegations", (), ()),
    ("tokens", ("last_used_at",), ()),
    ("sources", (), ()),
    ("projects", (), ()),
    ("source_bindings", (), ("project_id",)),
    ("project_grants", (), ()),
    ("note_sections", (), ()),
    ("initiatives", (), ()),
    ("initiative_projects", (), ()),
    ("initiative_contracts", (), ()),
    ("initiative_risks", (), ()),
    ("initiative_sections", (), ()),
    ("policies", (), ()),
    ("delivery_policies", (), ()),
    ("document_aliases", (), ()),
    ("corpus_entries", (), ("source_id",)),
    ("schema_documents", (), ()),
    ("item_types", (), ()),
    ("work_items", (), ("project_id",)),
    ("work_item_dependencies", (), ()),
    ("labels", (), ()),
    ("work_item_labels", (), ()),
    ("comments", (), ()),
    ("watchers", (), ()),
    ("plans", (), ("project_id",)),
    (
        "sessions",
        ("last_heartbeat_at", "last_activity_at", "lease_end", "turn_started_at", "client_seq_high"),
        ("project_id", "member_id"),
    ),
    ("lanes", (), ("session_id",)),
    ("activities", (), ("session_id",)),
    ("progress_runs", ("actual_active_minutes",), ("session_id",)),
    ("run_steps", ("active_minutes",), ("run_id",)),
    ("step_dependencies", (), ()),
    ("decisions", (), ()),
    ("claims", (), ("project_id",)),
    ("claim_patterns", ("live",), ("claim_id",)),
    ("results", (), ("project_id",)),
    ("approvals", (), ()),
    ("findings", (), ()),
    ("citations", ("latest_outcome", "latest_check_id", "latest_checked_at"), ("finding_result_id",)),
    ("handoffs", ("dismissed_at",), ("project_id",)),
    ("handoff_items", (), ()),
    ("requests", (), ()),
    ("lessons", (), ()),
)

INSERT_ONLY = (
    "plan_revisions",
    "plan_anchors",
    "checks",
    "check_citation_outcomes",
    "trace_edges",
    "run_messages",
    "status_blocks",
    "session_log_lines",
    "mentions",
    "run_step_checkpoints",
)


def _array(values: tuple[str, ...]) -> str:
    return "ARRAY[" + ", ".join(f"'{value}'" for value in values) + "]::text[]" if values else "'{}'::text[]"


def tracking() -> str:
    calls = [
        f"SELECT baton.baton_track_history('{table}', {_array(excluded)}, {_array(lists)});"
        for table, excluded, lists in TRACKED
    ]
    calls.extend(f"SELECT baton.baton_track_inserts('{table}');" for table in INSERT_ONLY)
    return "\n".join(calls) + "\n"


PARTITIONS = r"""
-- Monthly partitions of the journal and of every history table, created ahead as plain tables and then attached
-- (ATTACH takes SHARE UPDATE EXCLUSIVE on the parent, so writes go on). A partition read by name skips the parent's
-- policies, so each one gets no grants and its own forced tenant policy.
CREATE OR REPLACE FUNCTION baton.baton_journal_ensure_partitions(p_months_ahead int) RETURNS int
  LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp
  SET lock_timeout = '1s' AS $$
DECLARE
  month date;
  parent record;
  part text;
  created int := 0;
BEGIN
  IF p_months_ahead IS NULL OR p_months_ahead NOT BETWEEN 0 AND 24 THEN
    RAISE EXCEPTION 'months ahead must be 0 to 24' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  FOR i IN 0 .. p_months_ahead LOOP
    month := (date_trunc('month', now()) + make_interval(months => i))::date;
    FOR parent IN
      SELECT c.relname AS name,
             CASE WHEN c.relname LIKE '%\_history' THEN 'sys_to_at' ELSE 'recorded_at' END AS bound,
             CASE WHEN c.relname = 'organizations_history' THEN 'id' ELSE 'org_id' END AS tenant
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
       WHERE n.nspname = 'baton' AND c.relkind = 'p' AND NOT c.relispartition
         AND (c.relname IN ('journal_entries', 'journal_paths') OR c.relname LIKE '%\_history')
       ORDER BY c.relname
    LOOP
      part := parent.name || '_y' || to_char(month, 'YYYY') || 'm' || to_char(month, 'MM');
      CONTINUE WHEN to_regclass('baton.' || part) IS NOT NULL;
      EXECUTE format('CREATE TABLE baton.%I (LIKE baton.%I INCLUDING DEFAULTS INCLUDING CONSTRAINTS)', part, parent.name);
      -- the bound as a constraint first, so ATTACH skips its validating scan
      EXECUTE format('ALTER TABLE baton.%I ADD CONSTRAINT %I CHECK (%I >= %L AND %I < %L)',
                     part, part || '_bound', parent.bound, month, parent.bound, (month + interval '1 month')::date);
      EXECUTE format('ALTER TABLE baton.%I ATTACH PARTITION baton.%I FOR VALUES FROM (%L) TO (%L)',
                     parent.name, part, month, (month + interval '1 month')::date);
      EXECUTE format('ALTER TABLE baton.%I DROP CONSTRAINT %I', part, part || '_bound');
      EXECUTE format('REVOKE ALL ON baton.%I FROM PUBLIC, baton_app, baton_readonly, baton_resolver, baton_search',
                     part);
      EXECUTE format('ALTER TABLE baton.%I ENABLE ROW LEVEL SECURITY', part);
      EXECUTE format('ALTER TABLE baton.%I FORCE ROW LEVEL SECURITY', part);
      EXECUTE format($policy$CREATE POLICY tenant_isolation ON baton.%I
                       USING (%I = nullif(current_setting('baton.org_id', true), '')::uuid)
                       WITH CHECK (%I = nullif(current_setting('baton.org_id', true), '')::uuid)$policy$,
                     part, parent.tenant, parent.tenant);
      -- statement triggers are not cloned to partitions: a TRUNCATE of the partition itself is refused here
      EXECUTE format('CREATE TRIGGER %I BEFORE TRUNCATE ON baton.%I FOR EACH STATEMENT '
                     'EXECUTE FUNCTION baton.baton_reject_truncate()', part || '_no_truncate', part);
      created := created + 1;
    END LOOP;
  END LOOP;
  RETURN created;
END $$;

-- Months that retention left empty are detached and dropped, for the journal and for every history table.
CREATE OR REPLACE FUNCTION baton.baton_journal_drop_empty_partitions() RETURNS int
  LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp
  SET lock_timeout = '500ms' AS $$
DECLARE
  candidate record;
  has_rows boolean;
  dropped int := 0;
BEGIN
  FOR candidate IN
    SELECT parent.relname AS parent, child.relname AS part
      FROM pg_catalog.pg_inherits i
      JOIN pg_catalog.pg_class parent ON parent.oid = i.inhparent
      JOIN pg_catalog.pg_class child ON child.oid = i.inhrelid
      JOIN pg_catalog.pg_namespace n ON n.oid = parent.relnamespace
     WHERE n.nspname = 'baton'
       AND (parent.relname IN ('journal_entries', 'journal_paths') OR parent.relname LIKE '%\_history')
       AND child.relname = parent.relname || '_y' || substring(child.relname FROM '_y([0-9]{4}m[0-9]{2})$')
       AND make_date(substring(child.relname FROM '_y([0-9]{4})m[0-9]{2}$')::int,
                     substring(child.relname FROM '_y[0-9]{4}m([0-9]{2})$')::int, 1) + interval '1 month'
           <= date_trunc('month', now())
     ORDER BY child.relname
  LOOP
    BEGIN
      EXECUTE format('ALTER TABLE baton.%I NO FORCE ROW LEVEL SECURITY', candidate.part);
      EXECUTE format('SELECT EXISTS (SELECT 1 FROM baton.%I)', candidate.part) INTO has_rows;
      IF has_rows THEN
        EXECUTE format('ALTER TABLE baton.%I FORCE ROW LEVEL SECURITY', candidate.part);
      ELSE
        EXECUTE format('ALTER TABLE baton.%I DETACH PARTITION baton.%I', candidate.parent, candidate.part);
        EXECUTE format('DROP TABLE baton.%I', candidate.part);
        dropped := dropped + 1;
      END IF;
    EXCEPTION WHEN lock_not_available THEN
      NULL;  -- in use: the next run retries it; the block's rollback restores FORCE
    END;
  END LOOP;
  RETURN dropped;
END $$;
"""

ERASURE = r"""
-- Erasure reaches history: once the erasure has pseudonymized a member's state rows (members and devices), the
-- personal columns of every older version take the same pseudonyms, under the maintenance flag that lets the owner
-- change history rows. Run it in the erasure's transaction, after the state rows changed.
CREATE FUNCTION baton.baton_erase_member_history(p_member uuid) RETURNS integer
  LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
DECLARE
  o uuid := nullif(current_setting('baton.org_id', true), '')::uuid;
  rewritten integer;
  devices_rewritten integer;
BEGIN
  IF o IS NULL OR p_member IS NULL THEN
    RAISE EXCEPTION 'baton.org_id and the member are required' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  PERFORM 1 FROM baton.members m WHERE m.org_id = o AND m.id = p_member AND m.status = 'erased';
  IF NOT FOUND THEN
    RAISE EXCEPTION 'member % is not erased: pseudonymize the state rows first', p_member
      USING ERRCODE = 'object_not_in_prerequisite_state';
  END IF;
  PERFORM set_config('baton.journal_maintenance', 'on', true);
  UPDATE baton.members_history h
     SET display_name = m.display_name, email = m.email, oidc_issuer = m.oidc_issuer, oidc_subject = m.oidc_subject,
         subject_hash = m.subject_hash, placeholder_identity = m.placeholder_identity
    FROM baton.members m
   WHERE h.org_id = o AND h.id = p_member AND m.org_id = o AND m.id = p_member;
  GET DIAGNOSTICS rewritten = ROW_COUNT;
  UPDATE baton.devices_history h
     SET name = d.name
    FROM baton.devices d
   WHERE h.org_id = o AND h.member_id = p_member AND d.org_id = o AND d.id = h.id;
  GET DIAGNOSTICS devices_rewritten = ROW_COUNT;
  PERFORM set_config('baton.journal_maintenance', 'off', true);
  RETURN rewritten + devices_rewritten;
END $$;
REVOKE ALL ON FUNCTION baton.baton_erase_member_history(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_erase_member_history(uuid) TO baton_app;
"""


# The current half of an as_of list reads every row of the list's scope that began before the moment; where no
# index without a state predicate leads with that scope, one does (data-model.md: "the state tables gain
# (org_id, sys_from_at) only where a list reads without a narrower index").
CONCURRENT_INDEXES = (
    ConcurrentIndex("claims_as_of_ix", "claims", "(org_id, project_id, sys_from_at)"),
    ConcurrentIndex("sessions_as_of_ix", "sessions", "(org_id, project_id, sys_from_at)"),
    ConcurrentIndex("handoffs_as_of_ix", "handoffs", "(org_id, project_id, sys_from_at)"),
)


def upgrade() -> None:
    execute(FUNCTIONS)
    execute(tracking())
    execute(PARTITIONS + "SELECT baton.baton_journal_ensure_partitions(3);\n")
    execute(ERASURE)


def downgrade() -> None:
    forward_only()
