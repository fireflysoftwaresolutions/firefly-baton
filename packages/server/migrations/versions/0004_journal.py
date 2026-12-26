# ruff: noqa: E501
# The DDL is the text of docs/architecture/data-model.md, kept line for line.
"""Journal: hash chains, their heads, monthly partitions of entries and paths, and checkpoints.

Phase: expand. The database keeps the journal append-only: the runtime role may only insert, a compare-and-swap on
the chain's head refuses gaps, reorders and forks, the mutation guards stop every role but the owner inside the
retention function, and partitions get no grants and a forced tenant policy of their own. Partitions are created
ahead by baton_journal_ensure_partitions (this revision creates the current month and the next three).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-21
"""

from baton_ddl import app_grants, execute, forward_only, lookup_policies, tenant_tables

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

TABLES = r"""
CREATE TABLE journal_chains (
  org_id        uuid NOT NULL REFERENCES organizations (id),
  id            uuid NOT NULL,
  kind          text NOT NULL CHECK (kind IN ('organization', 'project', 'initiative')),
  project_id    uuid,
  initiative_id uuid,
  created_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, project_id) REFERENCES projects (org_id, id),
  FOREIGN KEY (org_id, initiative_id) REFERENCES initiatives (org_id, id),
  CHECK ((kind = 'project') = (project_id IS NOT NULL)),
  CHECK ((kind = 'initiative') = (initiative_id IS NOT NULL))
);
CREATE UNIQUE INDEX journal_chains_org_uq ON journal_chains (org_id) WHERE kind = 'organization';
CREATE UNIQUE INDEX journal_chains_project_uq ON journal_chains (org_id, project_id) WHERE kind = 'project';
CREATE UNIQUE INDEX journal_chains_initiative_uq ON journal_chains (org_id, initiative_id) WHERE kind = 'initiative';

CREATE TABLE journal_heads (
  org_id             uuid NOT NULL,
  chain_id           uuid NOT NULL,
  seq                bigint NOT NULL DEFAULT 0 CHECK (seq >= 0),
  hash               bytea NOT NULL DEFAULT '\x0000000000000000000000000000000000000000000000000000000000000000'::bytea
                     CHECK (octet_length(hash) = 32),       -- genesis: 32 zero bytes
  first_retained_seq bigint NOT NULL DEFAULT 1,
  retained_prev_hash bytea NOT NULL DEFAULT '\x0000000000000000000000000000000000000000000000000000000000000000'::bytea,
  updated_at         timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, chain_id),
  FOREIGN KEY (org_id, chain_id) REFERENCES journal_chains (org_id, id)
);

CREATE TABLE journal_entries (
  org_id              uuid NOT NULL,
  chain_id            uuid NOT NULL,
  seq                 bigint NOT NULL CHECK (seq >= 1),
  recorded_at         timestamptz NOT NULL,          -- now() of the appending transaction
  id                  uuid NOT NULL,                 -- jre_ typeid at the edge
  type                text NOT NULL CHECK (type ~ '^[a-z_]+(\.[a-z_]+){1,3}$'),
  type_version        smallint NOT NULL DEFAULT 1 CHECK (type_version >= 1),
  subject_type        text NOT NULL,
  subject_id          text NOT NULL CHECK (char_length(subject_id) <= 600),
  project_id          uuid,
  trust               text NOT NULL CHECK (trust IN ('system', 'device_hook', 'git_hook', 'device_cli', 'console', 'mcp_device', 'mcp_connector', 'cloud_runner', 'cloud_reported', 'service', 'replayed', 'imported')),
  member_id           uuid,
  agent_id            uuid,
  device_id           uuid,
  device_label        text CHECK (device_label IN ('web_console', 'connector', 'cloud', 'runner')),
  session_id          uuid,
  lane_id             uuid,
  service_account_id  uuid,
  on_behalf_member_id uuid,
  activity_id         uuid,
  item_id             uuid,
  payload             jsonb NOT NULL CHECK (pg_column_size(payload) <= 32768),   -- metadata only (R9.7)
  text_refs           jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [{"field","text_id","commitment"}]
  client_seq          bigint,
  client_time         timestamptz,                  -- information only
  outage              boolean NOT NULL DEFAULT false,
  prev_hash           bytea NOT NULL CHECK (octet_length(prev_hash) = 32),
  hash                bytea NOT NULL CHECK (octet_length(hash) = 32),
  PRIMARY KEY (org_id, chain_id, seq, recorded_at),
  FOREIGN KEY (org_id, chain_id) REFERENCES journal_chains (org_id, id)
) PARTITION BY RANGE (recorded_at);
-- monthly partitions journal_entries_yYYYYmMM: FOR VALUES FROM ('2027-01-01') TO ('2027-02-01'),
-- created three months ahead by baton_journal_ensure_partitions() as a plain table, then ATTACHed (SHARE UPDATE
-- EXCLUSIVE on the parent, so appends go on), with no grants and its own forced tenant policy;
-- partitioned indexes and row triggers below propagate on attach.
CREATE INDEX journal_entries_id_ix      ON journal_entries (id);
CREATE INDEX journal_entries_subject_ix ON journal_entries (org_id, subject_type, subject_id, recorded_at DESC);
CREATE INDEX journal_entries_project_ix ON journal_entries (org_id, project_id, recorded_at DESC);
CREATE INDEX journal_entries_session_ix ON journal_entries (org_id, session_id, recorded_at DESC) WHERE session_id IS NOT NULL;
CREATE INDEX journal_entries_member_ix  ON journal_entries (org_id, member_id, recorded_at DESC) WHERE member_id IS NOT NULL;
CREATE INDEX journal_entries_agent_ix   ON journal_entries (org_id, agent_id, recorded_at DESC) WHERE agent_id IS NOT NULL;
CREATE INDEX journal_entries_device_ix  ON journal_entries (org_id, device_id, recorded_at DESC) WHERE device_id IS NOT NULL;
CREATE INDEX journal_entries_item_ix    ON journal_entries (org_id, item_id, recorded_at DESC) WHERE item_id IS NOT NULL;
CREATE INDEX journal_entries_type_ix    ON journal_entries (org_id, type, recorded_at DESC);
CREATE INDEX journal_entries_time_brin  ON journal_entries USING brin (recorded_at);

CREATE TABLE journal_paths (                 -- one row per path an entry names, for queries by path (R9.6, AC-48)
  org_id      uuid NOT NULL,
  recorded_at timestamptz NOT NULL,
  chain_id    uuid NOT NULL,
  seq         bigint NOT NULL,
  source_id   uuid NOT NULL,
  path        text NOT NULL,
  path_key    text NOT NULL COLLATE "C",     -- casefolded per the project's path_case
  role        text NOT NULL CHECK (role IN ('edited', 'claimed', 'committed', 'moved_from', 'moved_to', 'checked')),
  PRIMARY KEY (org_id, chain_id, seq, path_key, role, recorded_at)
) PARTITION BY RANGE (recorded_at);
CREATE INDEX journal_paths_key_ix  ON journal_paths (org_id, source_id, path_key, recorded_at DESC);
CREATE INDEX journal_paths_trgm_ix ON journal_paths USING gin (path_key gin_trgm_ops);

CREATE TABLE journal_checkpoints (
  org_id        uuid NOT NULL,
  id            uuid NOT NULL,
  chain_id      uuid NOT NULL,
  reason        text NOT NULL CHECK (reason IN ('hourly', 'count', 'retention', 'export', 'import')),
  first_seq     bigint NOT NULL,
  last_seq      bigint NOT NULL,
  last_hash     bytea NOT NULL CHECK (octet_length(last_hash) = 32),
  first_prev_hash bytea NOT NULL CHECK (octet_length(first_prev_hash) = 32),
  issued_at     timestamptz NOT NULL DEFAULT now(),
  prev_checkpoint_digest bytea CHECK (octet_length(prev_checkpoint_digest) = 32),
  body          jsonb NOT NULL,                 -- the checkpoint body of events.md, exactly
  digest        bytea NOT NULL CHECK (octet_length(digest) = 32),   -- SHA-256("baton-checkpoint-v1\n" || JCS(body))
  algorithm     text CHECK (algorithm IN ('ed25519')),             -- next release
  key_ref       text,
  signature     bytea,
  sink_ref      text,                           -- where the external copy was written
  sink_written_at timestamptz,
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, chain_id) REFERENCES journal_chains (org_id, id)
);
CREATE INDEX journal_checkpoints_chain_ix ON journal_checkpoints (org_id, chain_id, last_seq DESC);
"""

EXTRA = r"""
ALTER TABLE baton.journal_paths ADD CONSTRAINT journal_paths_chain_id_fk
  FOREIGN KEY (org_id, chain_id) REFERENCES baton.journal_chains (org_id, id);
"""

JOURNAL_TABLES = ("journal_chains", "journal_heads", "journal_entries", "journal_paths", "journal_checkpoints")

GUARDS = r"""
-- A chain's head is created with the chain, by the owner: the runtime role never writes heads.
CREATE FUNCTION baton.journal_chains_create_head() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
BEGIN
  INSERT INTO baton.journal_heads (org_id, chain_id) VALUES (NEW.org_id, NEW.id);
  RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION baton.journal_chains_create_head() FROM PUBLIC;
CREATE TRIGGER journal_chains_create_head AFTER INSERT ON baton.journal_chains
  FOR EACH ROW EXECUTE FUNCTION baton.journal_chains_create_head();

-- The append lock: FOR UPDATE needs an UPDATE privilege, which the runtime role must not have on heads.
CREATE FUNCTION baton.baton_journal_lock_head(p_chain uuid) RETURNS TABLE (seq bigint, hash bytea)
  LANGUAGE sql VOLATILE SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
  SELECT h.seq, h.hash FROM baton.journal_heads h
   WHERE h.org_id = nullif(current_setting('baton.org_id', true), '')::uuid AND h.chain_id = p_chain
     FOR UPDATE
$$;
REVOKE ALL ON FUNCTION baton.baton_journal_lock_head(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_journal_lock_head(uuid) TO baton_app;

-- The chain guard moves the head by compare-and-swap: an entry that does not follow the head (a gap, a reorder, a
-- broken link, a fork dated in another month's partition, an append that skipped the head lock and lost a race)
-- fails with a serialization failure, which the unit of work retries. The partitioned primary key includes
-- recorded_at, so this guard is what keeps (chain_id, seq) unique.
CREATE FUNCTION baton.journal_entries_chain_guard() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
BEGIN
  IF NEW.recorded_at IS DISTINCT FROM now() THEN
    RAISE EXCEPTION 'a journal entry is recorded at the time of its transaction' USING ERRCODE = 'check_violation';
  END IF;
  UPDATE baton.journal_heads SET seq = NEW.seq, hash = NEW.hash, updated_at = now()
   WHERE org_id = NEW.org_id AND chain_id = NEW.chain_id AND seq = NEW.seq - 1 AND hash = NEW.prev_hash;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'journal chain %: entry % does not follow the head', NEW.chain_id, NEW.seq
      USING ERRCODE = 'serialization_failure';
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION baton.journal_entries_chain_guard() FROM PUBLIC;
CREATE TRIGGER journal_entries_chain_guard BEFORE INSERT ON baton.journal_entries
  FOR EACH ROW EXECUTE FUNCTION baton.journal_entries_chain_guard();

-- Heads change only from the owner's triggers (depth > 1) or inside retention (the maintenance flag).
CREATE FUNCTION baton.journal_heads_guard() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
BEGIN
  IF current_user = 'baton_owner'
     AND (pg_trigger_depth() > 1 OR current_setting('baton.journal_maintenance', true) = 'on') THEN
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
  END IF;
  RAISE EXCEPTION '% on journal_heads is not allowed', TG_OP USING ERRCODE = 'insufficient_privilege';
END $$;
REVOKE ALL ON FUNCTION baton.journal_heads_guard() FROM PUBLIC;
CREATE TRIGGER journal_heads_guard BEFORE INSERT OR UPDATE OR DELETE ON baton.journal_heads
  FOR EACH ROW EXECUTE FUNCTION baton.journal_heads_guard();

CREATE TRIGGER journal_chains_no_mutation BEFORE UPDATE OR DELETE ON baton.journal_chains
  FOR EACH ROW EXECUTE FUNCTION baton.baton_reject_mutation();
CREATE TRIGGER journal_entries_no_mutation BEFORE UPDATE OR DELETE ON baton.journal_entries
  FOR EACH ROW EXECUTE FUNCTION baton.baton_reject_mutation();
CREATE TRIGGER journal_paths_no_mutation BEFORE UPDATE OR DELETE ON baton.journal_paths
  FOR EACH ROW EXECUTE FUNCTION baton.baton_reject_mutation();
CREATE TRIGGER journal_checkpoints_no_mutation BEFORE UPDATE OR DELETE ON baton.journal_checkpoints
  FOR EACH ROW EXECUTE FUNCTION baton.baton_reject_mutation();
CREATE TRIGGER journal_chains_no_truncate BEFORE TRUNCATE ON baton.journal_chains
  FOR EACH STATEMENT EXECUTE FUNCTION baton.baton_reject_truncate();
CREATE TRIGGER journal_heads_no_truncate BEFORE TRUNCATE ON baton.journal_heads
  FOR EACH STATEMENT EXECUTE FUNCTION baton.baton_reject_truncate();
CREATE TRIGGER journal_entries_no_truncate BEFORE TRUNCATE ON baton.journal_entries
  FOR EACH STATEMENT EXECUTE FUNCTION baton.baton_reject_truncate();
CREATE TRIGGER journal_paths_no_truncate BEFORE TRUNCATE ON baton.journal_paths
  FOR EACH STATEMENT EXECUTE FUNCTION baton.baton_reject_truncate();
CREATE TRIGGER journal_checkpoints_no_truncate BEFORE TRUNCATE ON baton.journal_checkpoints
  FOR EACH STATEMENT EXECUTE FUNCTION baton.baton_reject_truncate();

-- The checkpointer records where it wrote the external copy, once: checkpoint rows are immutable for the runtime
-- role. The maintenance flag is on only around the function's own update (set_config(..., true)).
CREATE FUNCTION baton.baton_journal_record_sink(p_checkpoint uuid, p_sink_ref text) RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
DECLARE
  recorded int;
BEGIN
  IF p_checkpoint IS NULL OR p_sink_ref IS NULL OR char_length(p_sink_ref) NOT BETWEEN 1 AND 1000 THEN
    RAISE EXCEPTION 'a checkpoint id and a sink reference of 1 to 1000 characters are required'
      USING ERRCODE = 'invalid_parameter_value';
  END IF;
  PERFORM set_config('baton.journal_maintenance', 'on', true);
  UPDATE baton.journal_checkpoints SET sink_ref = p_sink_ref, sink_written_at = now()
   WHERE org_id = nullif(current_setting('baton.org_id', true), '')::uuid AND id = p_checkpoint AND sink_ref IS NULL;
  GET DIAGNOSTICS recorded = ROW_COUNT;
  PERFORM set_config('baton.journal_maintenance', 'off', true);
  IF recorded = 0 THEN
    RAISE EXCEPTION 'checkpoint % has no sink to record', p_checkpoint USING ERRCODE = 'no_data_found';
  END IF;
END $$;
REVOKE ALL ON FUNCTION baton.baton_journal_record_sink(uuid, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_journal_record_sink(uuid, text) TO baton_app;
"""

MAINTENANCE = r"""
-- Monthly partitions, created ahead as plain tables and then attached: ATTACH takes SHARE UPDATE EXCLUSIVE on the
-- parent, so appends in flight go on (CREATE ... PARTITION OF would wait for them). A partition read by name skips
-- the parent's policies, so each one gets no grants and its own forced tenant policy.
CREATE FUNCTION baton.baton_journal_ensure_partitions(p_months_ahead int) RETURNS int
  LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp
  SET lock_timeout = '1s' AS $$
DECLARE
  month date;
  parent text;
  part text;
  created int := 0;
BEGIN
  IF p_months_ahead IS NULL OR p_months_ahead NOT BETWEEN 0 AND 24 THEN
    RAISE EXCEPTION 'months ahead must be 0 to 24' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  FOR i IN 0 .. p_months_ahead LOOP
    month := (date_trunc('month', now()) + make_interval(months => i))::date;
    FOREACH parent IN ARRAY ARRAY['journal_entries', 'journal_paths'] LOOP
      part := parent || '_y' || to_char(month, 'YYYY') || 'm' || to_char(month, 'MM');
      CONTINUE WHEN to_regclass('baton.' || part) IS NOT NULL;
      EXECUTE format('CREATE TABLE baton.%I (LIKE baton.%I INCLUDING DEFAULTS INCLUDING CONSTRAINTS)', part, parent);
      -- the bound as a constraint first, so ATTACH skips its validating scan
      EXECUTE format('ALTER TABLE baton.%I ADD CONSTRAINT %I CHECK (recorded_at >= %L AND recorded_at < %L)',
                     part, part || '_bound', month, (month + interval '1 month')::date);
      EXECUTE format('ALTER TABLE baton.%I ATTACH PARTITION baton.%I FOR VALUES FROM (%L) TO (%L)',
                     parent, part, month, (month + interval '1 month')::date);
      EXECUTE format('ALTER TABLE baton.%I DROP CONSTRAINT %I', part, part || '_bound');
      EXECUTE format('REVOKE ALL ON baton.%I FROM PUBLIC, baton_app, baton_readonly, baton_resolver, baton_search',
                     part);
      EXECUTE format('ALTER TABLE baton.%I ENABLE ROW LEVEL SECURITY', part);
      EXECUTE format('ALTER TABLE baton.%I FORCE ROW LEVEL SECURITY', part);
      EXECUTE format($policy$CREATE POLICY tenant_isolation ON baton.%I
                       USING (org_id = nullif(current_setting('baton.org_id', true), '')::uuid)
                       WITH CHECK (org_id = nullif(current_setting('baton.org_id', true), '')::uuid)$policy$, part);
      -- statement triggers are not cloned to partitions: a TRUNCATE of the partition itself is refused here
      EXECUTE format('CREATE TRIGGER %I BEFORE TRUNCATE ON baton.%I FOR EACH STATEMENT '
                     'EXECUTE FUNCTION baton.baton_reject_truncate()', part || '_no_truncate', part);
      created := created + 1;
    END LOOP;
  END LOOP;
  RETURN created;
END $$;

-- Retention deletes a prefix of one chain whose entries are all older than the organization's cutoff, after a
-- retention checkpoint of the chain that covers the prefix. It refuses under a legal hold. The maintenance flag
-- is on only around its own deletes and the head's move.
CREATE FUNCTION baton.baton_journal_apply_retention(p_org uuid, p_chain uuid, p_through_seq bigint, p_checkpoint uuid)
  RETURNS bigint
  LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
DECLARE
  org record;
  head record;
  through_hash bytea;
  removed bigint;
BEGIN
  IF p_org IS NULL OR p_chain IS NULL OR p_through_seq IS NULL OR p_checkpoint IS NULL THEN
    RAISE EXCEPTION 'organization, chain, sequence and checkpoint are required' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  IF nullif(current_setting('baton.org_id', true), '')::uuid IS DISTINCT FROM p_org THEN
    RAISE EXCEPTION 'baton.org_id must be the organization whose journal is pruned'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT o.legal_hold, o.retention_months INTO org FROM baton.organizations o WHERE o.id = p_org;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'unknown organization' USING ERRCODE = 'no_data_found';
  END IF;
  IF org.legal_hold THEN
    RAISE EXCEPTION 'the organization is under a legal hold' USING ERRCODE = 'object_in_use';
  END IF;
  SELECT h.seq, h.first_retained_seq INTO head FROM baton.journal_heads h
   WHERE h.org_id = p_org AND h.chain_id = p_chain FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'unknown chain' USING ERRCODE = 'no_data_found';
  END IF;
  IF p_through_seq < head.first_retained_seq OR p_through_seq > head.seq THEN
    RAISE EXCEPTION 'entry % does not end a prefix of the retained chain (% to %)',
      p_through_seq, head.first_retained_seq, head.seq USING ERRCODE = 'invalid_parameter_value';
  END IF;
  PERFORM 1 FROM baton.journal_checkpoints c
   WHERE c.org_id = p_org AND c.id = p_checkpoint AND c.chain_id = p_chain AND c.reason = 'retention'
     AND c.last_seq >= p_through_seq;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'no retention checkpoint of the chain covers entry %', p_through_seq
      USING ERRCODE = 'object_not_in_prerequisite_state';
  END IF;
  SELECT e.hash INTO through_hash FROM baton.journal_entries e
   WHERE e.org_id = p_org AND e.chain_id = p_chain AND e.seq = p_through_seq;
  IF EXISTS (SELECT 1 FROM baton.journal_entries e
              WHERE e.org_id = p_org AND e.chain_id = p_chain
                AND e.seq BETWEEN head.first_retained_seq AND p_through_seq
                AND e.recorded_at >= now() - make_interval(months => org.retention_months)) THEN
    RAISE EXCEPTION 'entries up to % are not all past the retention cutoff', p_through_seq
      USING ERRCODE = 'object_not_in_prerequisite_state';
  END IF;
  PERFORM set_config('baton.journal_maintenance', 'on', true);
  DELETE FROM baton.journal_paths p WHERE p.org_id = p_org AND p.chain_id = p_chain AND p.seq <= p_through_seq;
  DELETE FROM baton.journal_entries e WHERE e.org_id = p_org AND e.chain_id = p_chain AND e.seq <= p_through_seq;
  GET DIAGNOSTICS removed = ROW_COUNT;
  UPDATE baton.journal_heads
     SET first_retained_seq = p_through_seq + 1, retained_prev_hash = through_hash, updated_at = now()
   WHERE org_id = p_org AND chain_id = p_chain;
  PERFORM set_config('baton.journal_maintenance', 'off', true);
  RETURN removed;
END $$;

-- Months that retention left empty are detached and dropped. DETACH and DROP take ACCESS EXCLUSIVE on the parent:
-- a short lock timeout, and a busy month is skipped until the next run. The owner sees a forced-policy partition's
-- rows only without FORCE, so emptiness is checked with FORCE lifted inside this transaction.
CREATE FUNCTION baton.baton_journal_drop_empty_partitions() RETURNS int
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
     WHERE n.nspname = 'baton' AND parent.relname IN ('journal_entries', 'journal_paths')
       AND child.relname ~ '^journal_(entries|paths)_y[0-9]{4}m[0-9]{2}$'
       AND make_date(substring(child.relname FROM '_y([0-9]{4})m')::int,
                     substring(child.relname FROM 'm([0-9]{2})$')::int, 1) + interval '1 month'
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

REVOKE ALL ON FUNCTION baton.baton_journal_ensure_partitions(int),
  baton.baton_journal_apply_retention(uuid, uuid, bigint, uuid), baton.baton_journal_drop_empty_partitions()
  FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_journal_ensure_partitions(int),
  baton.baton_journal_apply_retention(uuid, uuid, bigint, uuid), baton.baton_journal_drop_empty_partitions()
  TO baton_app;

SELECT baton.baton_journal_ensure_partitions(3);
"""

PATH_SEARCH = r"""
-- Substring search over journal paths, owned by baton_search: LIKE is not leakproof, so under the tenant policy the
-- trigram index would never be used. The function filters the organization itself and returns nothing when the
-- setting is unset. The fragment is compared with path_key, so the caller casefolds it as the project does.
SET LOCAL ROLE baton_search;
CREATE FUNCTION baton.baton_journal_paths_containing(p_source uuid, p_fragment text, p_from timestamptz, p_limit int)
  RETURNS TABLE (recorded_at timestamptz, chain_id uuid, seq bigint, path text, role text)
  LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path = pg_catalog, baton, extensions, pg_temp AS $$
  SELECT p.recorded_at, p.chain_id, p.seq, p.path, p.role
    FROM baton.journal_paths p
   WHERE p.org_id = nullif(current_setting('baton.org_id', true), '')::uuid
     AND p.source_id = p_source
     AND char_length(p_fragment) >= 3
     AND p.path_key LIKE '%' || replace(replace(replace(p_fragment, '\', '\\'), '%', '\%'), '_', '\_') || '%'
     AND p.recorded_at >= p_from
   ORDER BY p.recorded_at DESC
   LIMIT least(greatest(coalesce(p_limit, 50), 1), 100)
$$;
REVOKE ALL ON FUNCTION baton.baton_journal_paths_containing(uuid, text, timestamptz, int) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_journal_paths_containing(uuid, text, timestamptz, int) TO baton_app;
RESET ROLE;
"""


def upgrade() -> None:
    execute(TABLES + EXTRA)
    execute(
        tenant_tables(JOURNAL_TABLES)
        + app_grants(["journal_chains", "journal_entries", "journal_paths", "journal_checkpoints"], "SELECT, INSERT")
        + app_grants(["journal_heads"], "SELECT")
        + lookup_policies("baton_resolver", "resolver_read", ["journal_heads", "journal_checkpoints"])
        + lookup_policies("baton_search", "search_read", ["journal_paths"])
    )
    execute(GUARDS)
    execute(MAINTENANCE)
    execute(PATH_SEARCH)


def downgrade() -> None:
    forward_only()
