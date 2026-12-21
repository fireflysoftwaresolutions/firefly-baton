# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md, "Journal positions and history tables" and "Retention, partitions
# and erasure".
"""Each organization's retention of its history rows and journal positions, and data backfills that keep versions
(ADR 0036).

Phase: expand; nothing to contract.

**Retention per organization.** History partitions hold every organization's rows of a month, and organizations keep
3 to 120 months (``retention_months``), so dropping a month cannot be the retention of one organization.
``baton_history_apply_retention(org, limit)`` deletes, for the organization the transaction set, at most ``limit``
history rows whose version ended before its cutoff (now minus ``retention_months``) and at most ``limit``
``journal_transactions`` rows committed before it, oldest months first, under the maintenance flag that lets the
owner change history rows; it refuses under a legal hold and answers how many rows it removed, and the daily job
calls it until it answers 0. A month every organization emptied is then dropped by
``baton_journal_drop_empty_partitions``. The oldest kept position (``min(position)``) moves forward with it, so an
``as_of`` before it answers ``as-of-before-retention``.

**Backfills that keep versions.** A data revision fills a column every version of a row always had (a board rank, a
recording time) or copies rows that existed already (watchers as informed people). That is no new version: under
``baton.history_backfill`` = ``on``, and only for a session logged in as ``baton_owner`` (the migration job; the
runtime role's sessions never qualify, whatever they set), the stamp keeps the row's version on update, an insert
keeps the version it names, and the position check passes, since no journal entry records a backfill.

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-21
"""

from baton_ddl import execute, forward_only

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None

BACKFILLS = r"""
CREATE OR REPLACE FUNCTION baton.baton_history_stamp() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
DECLARE
  untracked text[] := coalesce(TG_ARGV::text[], '{}') || ARRAY['sys_from_txn', 'sys_from_at'];
BEGIN
  IF session_user = 'baton_owner' AND current_setting('baton.history_backfill', true) = 'on' THEN
    IF TG_OP = 'UPDATE' THEN
      NEW.sys_from_txn := OLD.sys_from_txn;     -- a backfill is no new version
      NEW.sys_from_at := OLD.sys_from_at;
    ELSIF NEW.sys_from_txn IS NULL OR NEW.sys_from_at IS NULL THEN
      RAISE EXCEPTION 'a backfilled row of % names the version it copies', TG_TABLE_NAME
        USING ERRCODE = 'not_null_violation';
    END IF;
    RETURN NEW;
  END IF;
  IF TG_OP = 'INSERT' OR (to_jsonb(NEW) - untracked) IS DISTINCT FROM (to_jsonb(OLD) - untracked) THEN
    NEW.sys_from_txn := baton.baton_txn();
    NEW.sys_from_at := now();
  ELSE
    NEW.sys_from_txn := OLD.sys_from_txn;
    NEW.sys_from_at := OLD.sys_from_at;
  END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION baton.baton_history_require_position() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
BEGIN
  IF session_user = 'baton_owner' AND current_setting('baton.history_backfill', true) = 'on' THEN
    RETURN NULL;                                -- a backfill has no journal entry (the revision is its record)
  END IF;
  IF nullif(current_setting('baton.position', true), '') IS NULL THEN
    RAISE EXCEPTION '% changed without a journal position', TG_TABLE_NAME
      USING ERRCODE = 'BT004', HINT = 'append the change''s journal entry; the unit of work then calls baton_commit_position()';
  END IF;
  RETURN NULL;
END $$;
"""

RETENTION = r"""
CREATE FUNCTION baton.baton_history_apply_retention(p_org uuid, p_limit integer) RETURNS bigint
  LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
DECLARE
  org record;
  cutoff timestamptz;
  part record;
  left_over bigint := p_limit;
  deleted bigint;
  removed bigint := 0;
BEGIN
  IF p_org IS NULL OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 50000 THEN
    RAISE EXCEPTION 'an organization and a limit of 1 to 50,000 rows are required' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  IF nullif(current_setting('baton.org_id', true), '')::uuid IS DISTINCT FROM p_org THEN
    RAISE EXCEPTION 'baton.org_id must be the organization whose history is pruned' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT o.legal_hold, o.retention_months INTO org FROM baton.organizations o WHERE o.id = p_org;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'unknown organization' USING ERRCODE = 'no_data_found';
  END IF;
  IF org.legal_hold THEN
    RAISE EXCEPTION 'the organization is under a legal hold' USING ERRCODE = 'object_in_use';
  END IF;
  cutoff := now() - make_interval(months => org.retention_months);
  PERFORM set_config('baton.journal_maintenance', 'on', true);
  -- the partitions of every history table whose month begins before the cutoff, oldest first
  FOR part IN
    SELECT child.relname AS name,
           CASE WHEN parent.relname = 'organizations_history' THEN 'id' ELSE 'org_id' END AS tenant
      FROM pg_catalog.pg_inherits i
      JOIN pg_catalog.pg_class parent ON parent.oid = i.inhparent
      JOIN pg_catalog.pg_class child ON child.oid = i.inhrelid
      JOIN pg_catalog.pg_namespace n ON n.oid = parent.relnamespace
     WHERE n.nspname = 'baton' AND parent.relname LIKE '%\_history'
       AND child.relname ~ '_y[0-9]{4}m[0-9]{2}$'
       AND make_date(substring(child.relname FROM '_y([0-9]{4})m[0-9]{2}$')::int,
                     substring(child.relname FROM '_y[0-9]{4}m([0-9]{2})$')::int, 1) < cutoff
     ORDER BY substring(child.relname FROM '_y([0-9]{4}m[0-9]{2})$'), parent.relname
  LOOP
    EXIT WHEN left_over <= 0;
    EXECUTE format('DELETE FROM baton.%1$I WHERE ctid = ANY (ARRAY(SELECT ctid FROM baton.%1$I '
                   'WHERE %2$I = $1 AND sys_to_at < $2 LIMIT $3))', part.name, part.tenant)
      USING p_org, cutoff, left_over;
    GET DIAGNOSTICS deleted = ROW_COUNT;
    removed := removed + deleted;
    left_over := left_over - deleted;
  END LOOP;
  DELETE FROM baton.journal_transactions t
   WHERE t.org_id = p_org AND t.position = ANY (ARRAY(
     SELECT k.position FROM baton.journal_transactions k
      WHERE k.org_id = p_org AND k.committed_at < cutoff
      ORDER BY k.position LIMIT p_limit));
  GET DIAGNOSTICS deleted = ROW_COUNT;
  removed := removed + deleted;
  PERFORM set_config('baton.journal_maintenance', 'off', true);
  RETURN removed;
END $$;
REVOKE ALL ON FUNCTION baton.baton_history_apply_retention(uuid, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_history_apply_retention(uuid, integer) TO baton_app;
"""


def upgrade() -> None:
    execute(BACKFILLS + RETENTION)


def downgrade() -> None:
    forward_only()
