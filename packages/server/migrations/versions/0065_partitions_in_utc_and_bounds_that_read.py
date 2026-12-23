# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md, "Retention, partitions and erasure" and "Journal positions and
# history tables".
"""Monthly partitions cut at midnight UTC next to their neighbors' bounds, and a history partition whose bounds do not
read stops the retention (the Code reviewer's review of revisions 0061 and 0062).

Phase: expand; nothing to contract. Both functions keep their signatures, answers and grants; the running server
calls them as before.

1. **``baton_partition_bounds(partition)``** (new): a partition's lower and upper bounds as instants, read from the
   catalog under ``DateStyle = 'ISO, YMD'``, so in any session time zone. A partition whose bounds are not one range
   ``FROM ('…') TO ('…')`` (``MINVALUE``, ``MAXVALUE``, ``DEFAULT``, several columns) raises
   ``invalid_table_definition`` naming it.
2. **``baton_journal_ensure_partitions(months_ahead)``** runs with ``TimeZone = 'UTC'``: the month it makes is the
   UTC month, and its bounds are midnight UTC, whatever the zone of the session that calls it. Before, the date
   bounds were read in that session's zone, so a job whose zone changed between two months left neighboring
   partitions overlapping (``ATTACH`` failed) or with a gap (an insert found no partition). A month whose neighbor
   exists starts where the month before it ends and ends where the month after it starts
   (``baton_partition_bounds``), so partitions an earlier job cut in another zone meet the new ones exactly.
3. **``baton_history_apply_retention(org, limit)``** is 0061's, except that a history partition named for a month
   whose bounds do not read stops the batch, before it removes anything, with ``invalid_table_definition`` naming the
   partition. Before, its bounds read as null and the partition was skipped every night with no error.

Revision ID: 0065
Revises: 0064
Create Date: 2026-12-23
"""

from baton_ddl import execute, forward_only

revision = "0065"
down_revision = "0064"
branch_labels = None
depends_on = None

BOUNDS = r"""
CREATE OR REPLACE FUNCTION baton.baton_partition_bounds(p_partition regclass, OUT lower_bound timestamptz,
                                                        OUT upper_bound timestamptz)
  LANGUAGE plpgsql STABLE SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp
  SET DateStyle = 'ISO, YMD' AS $$
DECLARE
  bound text;
  read_bounds text[];
BEGIN
  SELECT pg_get_expr(c.relpartbound, c.oid) INTO bound FROM pg_catalog.pg_class c WHERE c.oid = p_partition;
  read_bounds := regexp_match(bound, '^FOR VALUES FROM \(''([^'']+)''\) TO \(''([^'']+)''\)$');
  IF read_bounds IS NULL THEN
    RAISE EXCEPTION 'partition baton.% has bounds that do not read as one range of instants: %',
      p_partition, coalesce(bound, 'none')
      USING ERRCODE = 'invalid_table_definition';
  END IF;
  lower_bound := read_bounds[1]::timestamptz;
  upper_bound := read_bounds[2]::timestamptz;
END $$;
REVOKE ALL ON FUNCTION baton.baton_partition_bounds(regclass) FROM PUBLIC;
"""

PARTITIONS = r"""
-- 0027's function, in UTC, with a new month's bounds taken from its neighbors when they exist.
CREATE OR REPLACE FUNCTION baton.baton_journal_ensure_partitions(p_months_ahead int) RETURNS int
  LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp
  SET lock_timeout = '1s'
  SET TimeZone = 'UTC'
  SET DateStyle = 'ISO, YMD' AS $$
DECLARE
  month date;
  parent record;
  part text;
  neighbor regclass;
  lower_at timestamptz;
  upper_at timestamptz;
  created int := 0;
BEGIN
  IF p_months_ahead IS NULL OR p_months_ahead NOT BETWEEN 0 AND 24 THEN
    RAISE EXCEPTION 'months ahead must be 0 to 24' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  FOR i IN 0 .. p_months_ahead LOOP
    month := (date_trunc('month', now()) + make_interval(months => i))::date;   -- the UTC month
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
      -- midnight UTC, or where a neighbor an earlier job cut (in whatever zone it ran) ends or starts
      lower_at := month::timestamptz;
      upper_at := (month + interval '1 month')::timestamptz;
      neighbor := to_regclass('baton.' || parent.name || '_y' || to_char(month - interval '1 month', 'YYYY')
                              || 'm' || to_char(month - interval '1 month', 'MM'));
      IF neighbor IS NOT NULL THEN
        lower_at := (baton.baton_partition_bounds(neighbor)).upper_bound;
      END IF;
      neighbor := to_regclass('baton.' || parent.name || '_y' || to_char(month + interval '1 month', 'YYYY')
                              || 'm' || to_char(month + interval '1 month', 'MM'));
      IF neighbor IS NOT NULL THEN
        upper_at := (baton.baton_partition_bounds(neighbor)).lower_bound;
      END IF;
      EXECUTE format('CREATE TABLE baton.%I (LIKE baton.%I INCLUDING DEFAULTS INCLUDING CONSTRAINTS)', part, parent.name);
      -- the bound as a constraint first, so ATTACH skips its validating scan
      EXECUTE format('ALTER TABLE baton.%I ADD CONSTRAINT %I CHECK (%I >= %L AND %I < %L)',
                     part, part || '_bound', parent.bound, lower_at, parent.bound, upper_at);
      EXECUTE format('ALTER TABLE baton.%I ATTACH PARTITION baton.%I FOR VALUES FROM (%L) TO (%L)',
                     parent.name, part, lower_at, upper_at);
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
"""

RETENTION = r"""
CREATE OR REPLACE FUNCTION baton.baton_history_apply_retention(p_org uuid, p_limit integer) RETURNS bigint
  LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp
  SET DateStyle = 'ISO, YMD' AS $$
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
    SELECT p.name, p.month, p.parent, p.tenant, p.bound, p.read_bounds[2]::timestamptz AS upper_bound, p.read_bounds IS NULL AS unread
      FROM (SELECT child.relname::text AS name,
                   substring(child.relname FROM '_y([0-9]{4}m[0-9]{2})$') AS month,
                   parent.relname::text AS parent,
                   CASE WHEN parent.relname = 'organizations_history' THEN 'id' ELSE 'org_id' END AS tenant,
                   pg_get_expr(child.relpartbound, child.oid) AS bound,
                   -- the partition's own bounds, as it was attached, whatever time zone that session had; null
                   -- when they are not one range of two instants (MINVALUE, MAXVALUE, DEFAULT, several columns)
                   regexp_match(pg_get_expr(child.relpartbound, child.oid),
                                '^FOR VALUES FROM \(''([^'']+)''\) TO \(''([^'']+)''\)$') AS read_bounds
              FROM pg_catalog.pg_inherits i
              JOIN pg_catalog.pg_class parent ON parent.oid = i.inhparent
              JOIN pg_catalog.pg_class child ON child.oid = i.inhrelid
              JOIN pg_catalog.pg_namespace n ON n.oid = parent.relnamespace
             WHERE n.nspname = 'baton' AND parent.relname LIKE '%\_history'
               AND child.relname ~ '_y[0-9]{4}m[0-9]{2}$') p
     WHERE p.read_bounds IS NULL OR p.read_bounds[1]::timestamptz < v_cutoff
     -- a partition whose bounds do not read comes first, so the batch stops on it before it removes anything
     ORDER BY p.read_bounds IS NOT NULL, p.month COLLATE "C", p.parent COLLATE "C"
  LOOP
    IF part.unread THEN
      RAISE EXCEPTION 'history partition baton.% has bounds that do not read as one range of instants: %',
        part.name, coalesce(part.bound, 'none')
        USING ERRCODE = 'invalid_table_definition',
              HINT = 'attach it FOR VALUES FROM (''<instant>'') TO (''<instant>''), one month, as baton_journal_ensure_partitions does';
    END IF;
    EXIT WHEN left_over <= 0;
    -- where the organization's rows past the cutoff can begin in this partition, by the mark
    lower_bound := CASE
      WHEN mark.partition_name IS NULL THEN '-infinity'::timestamptz
      WHEN part.name = mark.partition_name THEN mark.partition_from
      WHEN (part.month COLLATE "C", part.parent COLLATE "C") < (mark_month, mark_parent) THEN mark.cutoff_at
      ELSE '-infinity'::timestamptz
    END;
    CONTINUE WHEN lower_bound >= least(part.upper_bound, v_cutoff);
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
    # Reviewed 2026-12-23: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(BOUNDS + PARTITIONS + RETENTION)


def downgrade() -> None:
    forward_only()
