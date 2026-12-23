# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md (Journal; Identity and access).
"""The trace's read of the imported devkit audit records by target, the browser bound to a console sign-in
attempt, and the sweeper's lookup of organizations with a claim past its maximum hold.

Phase: expand; nothing to contract.

1. **``baton.baton_imported_checks(p_targets text[])``** (D364, D517): for each target an item's ``T-…`` or a plan's
   ``P-…`` id names, whether every ``imported.audit_record`` entry of the organization that names it in
   ``payload.target`` has ``hash_checked``, and whether every one has ``link_checked``. ``->>`` is not leakproof, so
   under the tenant policy an index on ``payload ->> 'target'`` serves only ``org_id``: on 20,000 audit records of
   one organization the read filtered 19,988 rows away and took 27 ms. As ``baton_journal_paths_containing`` does for
   journal paths (0004), the function is owned by ``baton_search``, which reads ``journal_entries`` through a
   ``search_read`` policy of ``true``, and filters the organization itself: ``baton.org_id``, so an unset setting
   reads nothing. It answers only the target and the two booleans, for at most 501 targets (a ``walkTrace`` page of
   500 nodes and its start); more read nothing, and the ledger's adapter refuses them before it calls. ``baton_app``
   alone may execute it. The same read on the index took 0.1 ms.
2. **``journal_entries_imported_target_ix``** (``journal_entries (org_id, (payload ->> 'target')) WHERE type =
   'imported.audit_record'``), built concurrently after the commit, partition by partition, so journal writes go on.
3. **``console_login_attempts.browser_hash``** (D502): the SHA-256 of a per-attempt browser secret that every attempt
   start sets as an ``HttpOnly`` ``__Host-`` cookie; the callback refuses an attempt whose hash is null or differs.
   Nullable: broker attempts never reach a callback, and attempts in flight at deploy (10 minutes) fail once.
   ``console_login_attempts_browser_hash_ck`` (32 bytes) is added ``NOT VALID`` and validated after the commit. No
   index, no backfill; the table has no tenant policy.
4. **``claims_hold_due_org_ix``** (``claims (org_id, hold_until) WHERE state = 'granted' AND lease_class =
   'session'``), built concurrently after the commit, replaces ``claims_hold_due_ix`` (``hold_until`` alone), which
   env.py then drops concurrently. ``baton_due_organizations`` asks, per organization, whether a granted session
   claim is past its maximum hold: an ``EXISTS`` correlated on ``org_id``, which the index on ``hold_until`` alone
   cannot serve, so it read the whole table, a Seq Scan of 650,000 claims, 96 to 104 ms a call and the top statement
   of a measurement run (3,731 calls in 35 minutes, 442 s). On this index it is one probe per organization, 0.4 to
   1.8 ms. The sweeper's own read of the claims past their hold, per organization in hold order, reads the same index.

``CREATE POLICY`` takes ``ACCESS EXCLUSIVE`` on ``journal_entries``, which every write appends to, and ``ADD COLUMN``
takes it on ``console_login_attempts``: both are taken first, each with ``NOWAIT``, retried for 30 seconds, then held
briefly; nothing scans or rewrites a table in the revision's transaction.

Revision ID: 0054
Revises: 0053
Create Date: 2026-12-23
"""

from baton_ddl import Column, ConcurrentIndex, ValidatedLater, execute, forward_only, lookup_policies

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None

LATER = ValidatedLater()

LOCKS = r"""
-- Every lock first, in one order, each with NOWAIT; a busy table releases what the attempt took (the block's savepoint).
DO $locks$
DECLARE
  give_up timestamptz := clock_timestamp() + interval '30 seconds';
BEGIN
  LOOP
    BEGIN
      LOCK TABLE baton.journal_entries, baton.console_login_attempts IN ACCESS EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0054 found its tables busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

IMPORTED_CHECKS = r"""
-- The checks of the imported devkit audit records by target, owned by baton_search: ->> is not leakproof, so under
-- the tenant policy the target index would serve org_id only. The function filters the organization itself, reads
-- nothing when the setting is unset or for more than a page of targets, and answers no payload, hash or text.
SET LOCAL ROLE baton_search;
CREATE FUNCTION baton.baton_imported_checks(p_targets text[])
  RETURNS TABLE (target text, hash_checked boolean, link_checked boolean)
  LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path = pg_catalog, baton, extensions, pg_temp AS $$
  SELECT e.payload ->> 'target',
         bool_and(coalesce((e.payload ->> 'hash_checked')::boolean, false)),
         bool_and(coalesce((e.payload ->> 'link_checked')::boolean, false))
    FROM baton.journal_entries e
   WHERE e.org_id = nullif(current_setting('baton.org_id', true), '')::uuid
     AND e.type = 'imported.audit_record'
     AND e.payload ->> 'target' = ANY (p_targets)
     AND cardinality(p_targets) <= 501
   GROUP BY 1
$$;
REVOKE ALL ON FUNCTION baton.baton_imported_checks(text[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_imported_checks(text[]) TO baton_app;
RESET ROLE;
"""

BROWSER = LATER.plain_columns(
    "console_login_attempts",
    [
        Column(
            "browser_hash",
            "bytea",
            "CONSTRAINT console_login_attempts_browser_hash_ck CHECK (browser_hash IS NULL OR octet_length(browser_hash) = 32)",
        )
    ],
)

VALIDATIONS = tuple(LATER.validations)

CONCURRENT_INDEXES = (
    # baton_due_organizations' maximum-hold probe, correlated on the organization, and the sweeper's claims past their
    # hold, in hold order
    ConcurrentIndex(
        "claims_hold_due_org_ix",
        "claims",
        "(org_id, hold_until)",
        "state = 'granted' AND lease_class = 'session'",
        drops=("claims_hold_due_ix",),
    ),
    # baton_imported_checks: an organization's audit records by the target they name
    ConcurrentIndex(
        "journal_entries_imported_target_ix",
        "journal_entries",
        "(org_id, (payload ->> 'target'))",
        "type = 'imported.audit_record'",
    ),
)


def upgrade() -> None:
    # Reviewed 2026-12-23: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + lookup_policies("baton_search", "search_read", ["journal_entries"]) + IMPORTED_CHECKS + BROWSER)


def downgrade() -> None:
    forward_only()
