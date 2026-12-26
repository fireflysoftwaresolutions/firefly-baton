"""The deployment provider identities of the members that exist (ADR 0049 decision 3): one ``member_identities`` row
per member with an ``oidc_subject``, so the chooser and the callback find people through identities.

Phase: migrate (data), separate from the tables of 0046. ``baton_backfill_member_identities(batch)``, created here,
called outside the revision's transaction (``autocommit_block``) and dropped, runs once per organization
(``baton_organizations()``; row-level security is forced for the owner too) and commits every batch of at most
``batch`` members, by member id. For each member with ``oidc_issuer`` and ``oidc_subject`` that has no identity of the
deployment provider for them yet, linked or unlinked (one an admin unlinked is not linked again), it inserts one:
provider null, the member's issuer and subject, ``subject_hash`` the SHA-256 of issuer, a zero byte and subject,
``linked_via`` ``backfill``, ``linked_at`` the member's creation, a UUIDv7 id.

Under ``baton.history_backfill`` (revision 0034) the row keeps the member's version (``sys_from_txn``,
``sys_from_at``): the identity holds what that version of the member held already, so no version begins, nothing goes
to history, and no journal entry is written (the revision is the record). A run that stopped half way is finished by
the next one, and a second run inserts nothing: ``ON CONFLICT DO NOTHING`` and the check for an existing identity
make it idempotent. The last transaction per organization fails the revision when a member whose version began 30
seconds or more before the backfill still has no such identity (no transaction runs longer, so every batch saw it),
and names the first ten such members: a wrong link the new version wrote, a member with a subject and no issuer, or
an issuer or a subject longer than an identity holds (500 and 255 characters; the insert leaves those members out, so
the check names them instead of a constraint stopping a batch), which an operator fixes before the next ``alembic
upgrade``. Members the running version adds while this release rolls out get theirs from the
contract revision, which runs this backfill again before it drops ``members.oidc_issuer`` and ``oidc_subject``.

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-22
"""

from alembic import context, op
from baton_ddl import execute, execute_outside_transaction, forward_only

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None

BATCH = 1000
"""Members per transaction of the backfill, unless ``alembic -x backfill_batch=<n>`` names another (the suite runs it
a member at a time, so the backfill crosses its batches)."""

UUID7 = (
    "encode(set_bit(set_bit(overlay(uuid_send(gen_random_uuid()) placing "
    "substring(int8send((extract(epoch FROM clock_timestamp()) * 1000)::bigint) FROM 3) FROM 1 FOR 6), 52, 1), 53, 1), "
    "'hex')::uuid"
)
"""A UUIDv7 from the database clock, as ``baton_ddl`` writes the backfill of plans and teams."""

BACKFILL = r"""
-- No SET clause: a procedure with one cannot commit. Every name is qualified; the functions it calls set their own
-- path. Owned by baton_owner and callable by it only; session_user must be baton_owner for the backfill flag.
-- Replaced, not created: a run that failed after this revision's first transaction committed left it behind.
CREATE OR REPLACE PROCEDURE baton.baton_backfill_member_identities(p_batch integer)
  LANGUAGE plpgsql SECURITY INVOKER AS $backfill$
DECLARE
  o uuid;
  last_id uuid;
  next_id uuid;
  missing bigint;
  named text;
  -- Members whose version began before this were committed before the backfill started (no transaction runs longer
  -- than 30 seconds), so its batches saw them.
  existed_before timestamptz := clock_timestamp() - interval '30 seconds';
BEGIN
  IF p_batch IS NULL OR p_batch < 1 THEN
    RAISE EXCEPTION 'a backfill batch holds at least one member' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  FOR o IN SELECT baton.baton_organizations() LOOP
    last_id := '00000000-0000-0000-0000-000000000000';
    LOOP
      PERFORM set_config('baton.history_backfill', 'on', true);
      PERFORM set_config('baton.org_id', o::text, true);
      next_id := NULL;
      SELECT b.id INTO next_id
        FROM (SELECT m.id FROM baton.members m
               WHERE m.org_id = o AND m.id > last_id AND m.oidc_subject IS NOT NULL
               ORDER BY m.id LIMIT p_batch) b
       ORDER BY b.id DESC LIMIT 1;
      EXIT WHEN next_id IS NULL;
      INSERT INTO baton.member_identities (org_id, id, member_id, provider_id, issuer, subject, subject_hash,
                                           linked_via, linked_at, sys_from_txn, sys_from_at)
      SELECT m.org_id, @UUID7@, m.id, NULL, m.oidc_issuer, m.oidc_subject,
             sha256(convert_to(m.oidc_issuer, 'UTF8') || '\x00'::bytea || convert_to(m.oidc_subject, 'UTF8')),
             'backfill', m.created_at, m.sys_from_txn, m.sys_from_at
        FROM baton.members m
       WHERE m.org_id = o AND m.id > last_id AND m.id <= next_id
         AND m.oidc_subject IS NOT NULL AND m.oidc_issuer IS NOT NULL
         -- what member_identities' checks allow; any other member is left to the last check, which names them
         AND char_length(m.oidc_issuer) BETWEEN 1 AND 500 AND char_length(m.oidc_subject) BETWEEN 1 AND 255
         AND NOT EXISTS (SELECT 1 FROM baton.member_identities i
                          WHERE i.org_id = o AND i.member_id = m.id AND i.provider_id IS NULL
                            AND i.issuer = m.oidc_issuer AND i.subject = m.oidc_subject)
      ON CONFLICT DO NOTHING;
      last_id := next_id;
      COMMIT;
    END LOOP;

    -- every member with a subject that existed before the backfill began has its deployment identity
    PERFORM set_config('baton.org_id', o::text, true);
    SELECT count(*), string_agg(u.id::text, ', ' ORDER BY u.id) FILTER (WHERE u.n <= 10) INTO missing, named
      FROM (SELECT m.id, row_number() OVER (ORDER BY m.id) AS n
              FROM baton.members m
             WHERE m.org_id = o AND m.oidc_subject IS NOT NULL AND m.sys_from_at < existed_before
               AND NOT EXISTS (SELECT 1 FROM baton.member_identities i
                                WHERE i.org_id = o AND i.member_id = m.id AND i.provider_id IS NULL
                                  AND i.issuer = m.oidc_issuer AND i.subject = m.oidc_subject)) u;
    IF missing > 0 THEN
      RAISE EXCEPTION 'organization %: % members with a sign-in subject and no identity of the deployment provider '
        '(members %)', o, missing, named;
    END IF;
    COMMIT;
  END LOOP;
END $backfill$;
REVOKE ALL ON PROCEDURE baton.baton_backfill_member_identities(integer) FROM PUBLIC;
""".replace("@UUID7@", UUID7)

DROP_BACKFILL = "DROP PROCEDURE baton.baton_backfill_member_identities(integer);\n"


def upgrade() -> None:
    batch = int(context.get_x_argument(as_dictionary=True).get("backfill_batch", BATCH))
    execute(BACKFILL)
    # the batches commit on their own, outside this revision's transaction (env.py runs each revision in its own)
    with op.get_context().autocommit_block():
        execute_outside_transaction(f"CALL baton.baton_backfill_member_identities({batch})")
    execute(DROP_BACKFILL)


def downgrade() -> None:
    forward_only()
