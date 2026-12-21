# The DDL is the text of docs/architecture/data-model.md, "Journal positions and history tables", kept line for line.
"""Journal positions: one position per writing transaction, allocated in commit order under the live lock (ADR 0036).

Phase: expand. ``journal_transactions`` maps each writing transaction (``baton.txn``) to its position and commit
time; ``baton_commit_position()`` is a writing transaction's last statement, inside the live lock it already takes
for its live events (ADR 0007), so positions follow commit order across the deployment and a reader that sees
position N sees every position below it. ``journal_entries.txn_id`` records the transaction of each entry, so an
entry's position is its transaction's.

``baton_txn()`` answers the transaction's id: the unit of work sets ``baton.txn`` (a UUIDv7) right after ``BEGIN``;
a transaction that did not (an operator's script, a data revision) gets one on first use, so every entry and every
history stamp of one transaction names the same id.

``journal_entries.txn_id`` is added without a default and then given one, which changes no stored row (a volatile
default on ``ADD COLUMN`` would rewrite every partition); rows written before this revision have no transaction and
no position. Contract, in the release after v1 has run with this revision: ``SET NOT NULL`` once no entry without a
transaction is kept. Its lookup index, ``journal_entries_txn_ix``, is built concurrently after the commit
(``CONCURRENT_INDEXES``, env.py), partition by partition.

The 30-second cap: ``baton_commit_position()`` refuses a transaction older than 30 seconds (BT002), so a row's start
time and its position never disagree by more than that; ``transaction_timeout = '30s'`` for ``baton_app``
(deploy/postgres/install.sql) ends such a transaction before it can try.

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-21
"""

from baton_ddl import ConcurrentIndex, execute, forward_only, tenant_tables

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None

POSITIONS = r"""
CREATE SEQUENCE baton.journal_position_seq AS bigint START 1 INCREMENT 1 NO CYCLE CACHE 1;

CREATE TABLE baton.journal_transactions (      -- one row per writing transaction, in commit order
  org_id        uuid NOT NULL,
  position      bigint NOT NULL,
  txn_id        uuid NOT NULL,                 -- baton.txn, a UUIDv7 the unit of work sets at BEGIN
  committed_at  timestamptz NOT NULL,          -- greatest(clock_timestamp(), the previous row's) under the live lock
  PRIMARY KEY (org_id, position),
  UNIQUE (org_id, txn_id),
  FOREIGN KEY (org_id) REFERENCES baton.organizations (id)
);
CREATE INDEX journal_transactions_time_ix ON baton.journal_transactions (org_id, committed_at, position);

CREATE TRIGGER journal_transactions_no_mutation BEFORE UPDATE OR DELETE ON baton.journal_transactions
  FOR EACH ROW EXECUTE FUNCTION baton.baton_reject_mutation();
CREATE TRIGGER journal_transactions_no_truncate BEFORE TRUNCATE ON baton.journal_transactions
  FOR EACH STATEMENT EXECUTE FUNCTION baton.baton_reject_truncate();

-- The transaction's id: the unit of work's, or one made on first use and kept for the rest of the transaction.
CREATE FUNCTION baton.baton_txn() RETURNS uuid
  LANGUAGE plpgsql VOLATILE SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
DECLARE
  t text := nullif(current_setting('baton.txn', true), '');
BEGIN
  IF t IS NULL THEN
    t := gen_random_uuid()::text;
    PERFORM set_config('baton.txn', t, true);
  END IF;
  RETURN t::uuid;
END $$;
REVOKE ALL ON FUNCTION baton.baton_txn() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_txn() TO baton_app;

ALTER TABLE baton.journal_entries ADD COLUMN txn_id uuid;
ALTER TABLE baton.journal_entries ALTER COLUMN txn_id SET DEFAULT baton.baton_txn();

-- The last statement of every writing transaction. Idempotent within the transaction: a second call answers the
-- position the first allocated. The live lock is held to COMMIT, so positions are in commit order; committed_at
-- never goes back, even when the database clock does.
CREATE FUNCTION baton.baton_commit_position() RETURNS bigint
  LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
DECLARE
  p bigint;
  t uuid := nullif(current_setting('baton.txn', true), '')::uuid;
  o uuid := nullif(current_setting('baton.org_id', true), '')::uuid;
  last_at timestamptz;
BEGIN
  IF nullif(current_setting('baton.position', true), '') IS NOT NULL THEN
    RETURN current_setting('baton.position')::bigint;
  END IF;
  IF t IS NULL THEN
    RAISE EXCEPTION 'baton.txn is not set' USING ERRCODE = 'BT001';
  END IF;
  IF o IS NULL THEN
    RAISE EXCEPTION 'baton.org_id is not set: a position belongs to one organization' USING ERRCODE = 'BT001';
  END IF;
  IF clock_timestamp() - now() > interval '30 seconds' THEN
    RAISE EXCEPTION 'transaction older than 30 seconds' USING ERRCODE = 'BT002';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM baton.journal_entries e
                  WHERE e.org_id = o AND e.txn_id = t AND e.recorded_at = now()) THEN
    RAISE EXCEPTION 'a state change without a journal entry' USING ERRCODE = 'BT003';
  END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('baton:live', 0));   -- the live lock (ADR 0007), held to COMMIT
  p := nextval('baton.journal_position_seq');
  SELECT j.committed_at INTO last_at FROM baton.journal_transactions j
   WHERE j.org_id = o ORDER BY j.position DESC LIMIT 1;
  INSERT INTO baton.journal_transactions (org_id, position, txn_id, committed_at)
  VALUES (o, p, t, greatest(clock_timestamp(), coalesce(last_at, '-infinity')));
  PERFORM set_config('baton.position', p::text, true);
  RETURN p;
END $$;
REVOKE ALL ON FUNCTION baton.baton_commit_position() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_commit_position() TO baton_app;

GRANT SELECT ON baton.journal_transactions TO baton_app, baton_readonly;
"""

CONCURRENT_INDEXES = (
    ConcurrentIndex(
        "journal_entries_txn_ix", "journal_entries", "(org_id, txn_id, recorded_at)", where="txn_id IS NOT NULL"
    ),
)


def upgrade() -> None:
    execute(POSITIONS + tenant_tables(["journal_transactions"]))


def downgrade() -> None:
    forward_only()
