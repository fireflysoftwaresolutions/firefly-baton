"""``listInbox``'s order (D196): who waits on the reader first, then what ends first, then the newest, then the id;
and a person's reason on an inbox item as authored text (D258, D259).

Phase: expand, then migrate (data). The columns stay nullable, so nothing of theirs contracts; the release after this
one may drop ``inbox_items_open_ix`` once no running version lists open items newest first. ``inbox_items`` has no
history table (personal read state), so the columns are plain and the backfill keeps no versions.

1. **Columns.** ``waiting_since`` (since when someone waits on the reader for the item) and ``ends_at`` (when what
   the item is about is due or ends on its own), both nullable ``timestamptz`` without a default: adding them only
   changes the catalog, under a brief lock that ``lock_timeout`` bounds, so a long transaction on the table fails
   the revision (the next ``alembic upgrade`` repeats it) instead of queueing every inbox read behind it. The running
   version never names them, so its reads and writes go on; its new items get both null until the next version
   writes them where items are created and done.
2. **Backfill.** ``baton_backfill_inbox_order(batch)``, created here, called outside the revision's transaction
   (``autocommit_block``) and dropped, commits every batch of at most ``batch`` open items, once per organization
   (``baton_organizations()``; row-level security is forced for the owner too). An open item gets what the record it
   names already holds, as ``InboxItem`` describes them:

   - ``request`` and ``approval`` items of a request: ``ends_at`` is the request's ``due_at``; an open request of
     kind ``handoff`` (a handoff asked of the reader's claims) also gives ``waiting_since``, its creation.
   - ``handoff`` items: ``ends_at`` is the handoff's ``expires_at``.
   - ``lock_expiring`` items: ``ends_at`` is the lease end the warning is about, which its group key records
     (``lock:<claim>:<time>``, the time as ``format_time`` writes it).

   Every other kind names nothing that ends (decisions store no deadline), and contention items, which would give
   ``waiting_since`` from the earliest waiter, are not written by this release. References are TypeIDs
   (``req_…``, ``hof_…``); ``baton_typeid_uuid``, which lives as long as the backfill, decodes them, and a reference
   that does not decode or names no record of the organization leaves the item as it is. Done items keep neither.
   Each batch takes only open items with neither set, so a run that stopped half way is finished by the next one;
   the last transaction per organization fails the revision when an open item that existed before the backfill
   began still lacks the end its request or handoff gives. Items the running version adds while this release rolls
   out keep both null and sort with the newest-first rest until they are done; running :data:`BACKFILL` again in a
   later revision fills them, as D212 does for plans and teams.
3. **Reason.** ``reason_text_id``, nullable, references ``texts``: the reason a person gave for a reassignment, a
   break or a handoff, beside ``summary``, which holds only baton's words. The text carries its author, and member
   erasure scrubs it with the member's other texts, so every person's free text keeps one erasure path. It is added
   in the revision's last transaction, with its version, so a repeated run never meets it; its foreign key is added
   ``NOT VALID`` and validated after the commit (D176). Older items keep their reason inside their summary: nothing
   is backfilled.
4. **Index.** ``inbox_items_order_ix`` (``CONCURRENT_INDEXES``): env.py builds it with ``CREATE INDEX CONCURRENTLY``
   after the revision commits, outside any transaction (D176), so inbox writes go on while it builds. Its keys
   follow ``x-baton-sort``: ``waiting_since`` and ``ends_at`` ascending (nulls last, the ascending default),
   ``created_at`` descending, the id. ``inbox_items_open_ix`` stays: the running version lists open items newest
   first on it until the next version reads this order.

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-22
"""

from alembic import context, op
from baton_ddl import Column, ConcurrentIndex, ValidatedLater, execute, execute_outside_transaction, forward_only

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None

CONCURRENT_INDEXES = (
    ConcurrentIndex(
        "inbox_items_order_ix",
        "inbox_items",
        "(org_id, member_id, waiting_since, ends_at, created_at DESC, id)",
        "done_at IS NULL",
    ),
)

BATCH = 1000
"""Items per transaction of the backfill, unless ``alembic -x backfill_batch=<n>`` names another (the suite runs it an
item at a time, so the backfill crosses its batches)."""

COLUMNS = r"""
SET LOCAL lock_timeout = '5s';
-- IF NOT EXISTS: a backfill that failed after this transaction committed leaves the columns, and the next run repeats
ALTER TABLE baton.inbox_items ADD COLUMN IF NOT EXISTS waiting_since timestamptz;
ALTER TABLE baton.inbox_items ADD COLUMN IF NOT EXISTS ends_at timestamptz;
"""

BACKFILL = r"""
-- The UUID of a TypeID with the given prefix (ADR 0020: 26 lowercase Crockford base32 characters, two leading zero
-- bits), or null when the text is not one.
CREATE OR REPLACE FUNCTION baton.baton_typeid_uuid(p_id text, p_prefix text) RETURNS uuid
  LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
  SET search_path = pg_catalog, pg_temp AS $$
  SELECT CASE WHEN p_id ~ ('^' || p_prefix || '_[0-7][0-9a-hjkmnp-tv-z]{25}$') THEN (
    SELECT string_agg(to_hex(substring(b.bits FROM 3 + 4 * k FOR 4)::bit(4)::integer), '' ORDER BY k)::uuid
      FROM (SELECT string_agg((strpos('0123456789abcdefghjkmnpqrstvwxyz',
                                      substr(p_id, char_length(p_prefix) + 1 + n, 1)) - 1)::bit(5)::text, ''
                              ORDER BY n)::varbit AS bits
              FROM generate_series(1, 26) AS n) AS b,
           generate_series(0, 31) AS k)
  END
$$;
REVOKE ALL ON FUNCTION baton.baton_typeid_uuid(text, text) FROM PUBLIC;

-- No SET clause: a procedure with one cannot commit. Every name is qualified. Replaced, not created: a run that
-- failed after this revision's first transaction committed left it behind.
CREATE OR REPLACE PROCEDURE baton.baton_backfill_inbox_order(p_batch integer)
  LANGUAGE plpgsql SECURITY INVOKER AS $backfill$
DECLARE
  o uuid;
  last_id uuid;
  next_id uuid;
  missing bigint;
  -- Items created before this were committed before the backfill started (no transaction runs longer than 30
  -- seconds), so its batches saw them; the running version may add items while it runs, which keep both null.
  existed_before timestamptz := clock_timestamp() - interval '30 seconds';
BEGIN
  IF p_batch IS NULL OR p_batch < 1 THEN
    RAISE EXCEPTION 'a backfill batch holds at least one item' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  FOR o IN SELECT baton.baton_organizations() LOOP
    last_id := '00000000-0000-0000-0000-000000000000';
    LOOP
      PERFORM set_config('baton.org_id', o::text, true);
      next_id := NULL;
      SELECT b.id INTO next_id
        FROM (SELECT i.id FROM baton.inbox_items i
               WHERE i.org_id = o AND i.id > last_id AND i.done_at IS NULL
                 AND i.kind IN ('request', 'approval', 'handoff', 'lock_expiring')
                 AND i.waiting_since IS NULL AND i.ends_at IS NULL
               ORDER BY i.id LIMIT p_batch) b
       ORDER BY b.id DESC LIMIT 1;
      EXIT WHEN next_id IS NULL;
      WITH batch AS MATERIALIZED (
        SELECT i.id, i.kind, i.ref_type, i.ref_id, i.group_key FROM baton.inbox_items i
         WHERE i.org_id = o AND i.id > last_id AND i.id <= next_id AND i.done_at IS NULL
           AND i.kind IN ('request', 'approval', 'handoff', 'lock_expiring')
           AND i.waiting_since IS NULL AND i.ends_at IS NULL),
      keys AS (
        SELECT b.id,
               CASE WHEN b.kind = 'request' AND r.kind = 'handoff' AND r.state = 'open' THEN r.created_at END
                 AS waiting_since,
               CASE WHEN b.kind IN ('request', 'approval') THEN r.due_at
                    WHEN b.kind = 'handoff' THEN h.expires_at
                    WHEN b.kind = 'lock_expiring' THEN substring(b.group_key FROM
                      '^lock:[0-9a-f-]{36}:([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z)$')::timestamptz
               END AS ends_at
          FROM batch b
          LEFT JOIN baton.requests r
            ON b.kind IN ('request', 'approval') AND b.ref_type = 'request'
           AND r.org_id = o AND r.id = baton.baton_typeid_uuid(b.ref_id, 'req')
          LEFT JOIN baton.handoffs h
            ON b.kind = 'handoff' AND b.ref_type = 'handoff'
           AND h.org_id = o AND h.id = baton.baton_typeid_uuid(b.ref_id, 'hof'))
      UPDATE baton.inbox_items i SET waiting_since = k.waiting_since, ends_at = k.ends_at
        FROM keys k
       WHERE i.org_id = o AND i.id = k.id AND (k.waiting_since IS NOT NULL OR k.ends_at IS NOT NULL);
      last_id := next_id;
      COMMIT;
    END LOOP;

    -- every open request, approval and handoff item that existed before the backfill began has its end
    PERFORM set_config('baton.org_id', o::text, true);
    SELECT count(*) INTO missing
      FROM baton.inbox_items i
      LEFT JOIN baton.requests r
        ON i.kind IN ('request', 'approval') AND i.ref_type = 'request'
       AND r.org_id = o AND r.id = baton.baton_typeid_uuid(i.ref_id, 'req')
      LEFT JOIN baton.handoffs h
        ON i.kind = 'handoff' AND i.ref_type = 'handoff'
       AND h.org_id = o AND h.id = baton.baton_typeid_uuid(i.ref_id, 'hof')
     WHERE i.org_id = o AND i.done_at IS NULL AND i.created_at < existed_before AND i.ends_at IS NULL
       AND (r.id IS NOT NULL OR h.id IS NOT NULL);
    IF missing > 0 THEN
      RAISE EXCEPTION 'organization %: % open inbox items without the end of the request or handoff they name',
        o, missing;
    END IF;
    COMMIT;
  END LOOP;
END $backfill$;
REVOKE ALL ON PROCEDURE baton.baton_backfill_inbox_order(integer) FROM PUBLIC;
"""

DROP_BACKFILL = (
    "DROP PROCEDURE baton.baton_backfill_inbox_order(integer);\nDROP FUNCTION baton.baton_typeid_uuid(text, text);\n"
)

LATER = ValidatedLater()

REASON = (
    "SET LOCAL lock_timeout = '5s';\n"
    + LATER.plain_columns("inbox_items", [Column("reason_text_id", "uuid")])
    + LATER.foreign_keys("inbox_items", [("reason_text_id", "texts")])
)

VALIDATIONS = tuple(LATER.validations)


def upgrade() -> None:
    batch = int(context.get_x_argument(as_dictionary=True).get("backfill_batch", BATCH))
    # Reviewed 2026-12-23: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(COLUMNS + BACKFILL)
    # the batches commit on their own, outside this revision's transaction (env.py runs each revision in its own)
    with op.get_context().autocommit_block():
        execute_outside_transaction(f"CALL baton.baton_backfill_inbox_order({batch})")
    # Reviewed 2026-12-23: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(DROP_BACKFILL + REASON)


def downgrade() -> None:
    forward_only()
