# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md, "Retention, partitions and erasure" (history and positions).
"""History retention reads each partition's own bounds, so no month is skipped for the session's time zone (the Code
reviewer's review of revision 0059).

Phase: expand; nothing to contract. ``baton_history_apply_retention(p_org, p_limit)`` is replaced with the same
signature, answer and grants; the running server calls it as before.

Revision 0059 turned a partition's month into its bounds from the partition's name, as dates cast to ``timestamptz``
in the calling session's time zone. A partition is attached with date bounds in the time zone of the session that
created it, so the two can differ by hours. A batch skips a partition before the mark's partition when the mark's
cutoff is at or past the partition's end. With the end read hours too early, a cutoff that fell in the month's last
hours skipped a partition that still held rows past that cutoff, and every later batch skipped it again: those rows
were never removed. The function now reads each partition's bounds from the catalog (``pg_get_expr`` of
``relpartbound``): its lower bound decides whether the month begins before the cutoff, and its upper bound whether
the mark leaves anything in it. It runs with ``DateStyle = 'ISO, YMD'``, so a bound reads back as the instant it is,
with its offset, in any session time zone. The cutoff stays the caller's ``now()`` less the retention's months, as
every other retention computes it: the time zone is not forced, since calendar months follow the session's zone (a
cutoff computed in UTC lay an hour past the others' across a daylight saving change). Everything else is revision
0059's.

A new revision rather than an edit of 0059: a development database may have applied 0059 already.

Revision ID: 0061
Revises: 0060
Create Date: 2026-12-23
"""

from baton_ddl import execute, forward_only

revision = "0061"
down_revision = "0060"
branch_labels = None
depends_on = None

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
    SELECT p.name, p.month, p.parent, p.tenant, p.upper_bound
      FROM (SELECT child.relname::text AS name,
                   substring(child.relname FROM '_y([0-9]{4}m[0-9]{2})$') AS month,
                   parent.relname::text AS parent,
                   CASE WHEN parent.relname = 'organizations_history' THEN 'id' ELSE 'org_id' END AS tenant,
                   -- the partition's own bounds, as it was attached, whatever time zone that session had
                   substring(pg_get_expr(child.relpartbound, child.oid) FROM 'FROM \(''([^'']+)''\)')::timestamptz
                     AS lower_bound,
                   substring(pg_get_expr(child.relpartbound, child.oid) FROM 'TO \(''([^'']+)''\)')::timestamptz
                     AS upper_bound
              FROM pg_catalog.pg_inherits i
              JOIN pg_catalog.pg_class parent ON parent.oid = i.inhparent
              JOIN pg_catalog.pg_class child ON child.oid = i.inhrelid
              JOIN pg_catalog.pg_namespace n ON n.oid = parent.relnamespace
             WHERE n.nspname = 'baton' AND parent.relname LIKE '%\_history'
               AND child.relname ~ '_y[0-9]{4}m[0-9]{2}$') p
     WHERE p.lower_bound < v_cutoff
     ORDER BY p.month COLLATE "C", p.parent COLLATE "C"
  LOOP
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
    # Reviewed 2026-12-23: this file's DDL constant, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(RETENTION)


def downgrade() -> None:
    forward_only()
