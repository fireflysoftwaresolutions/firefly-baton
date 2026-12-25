# The DDL follows docs/architecture/data-model.md, "Identity and access" (members, organization sign-in) and
# "Retention, partitions and erasure".
"""The members' copy of the deployment provider's issuer and subject goes: ``member_identities`` (revision 0046)
holds every link, and the server signs people in, offers them their organizations and erases them through it alone.

Phase: contract, of the expand 0046 and 0047 began. No release of baton has shipped yet, so this revision ships in the
first one, with the server that no longer maps the two columns; a server built before it maps them and fails to read
members once they are gone, so a deployment of a pre-release build stops that build before ``alembic upgrade``.

1. **The last backfill.** Each organization's members with an issuer and a subject that have no identity of the
   deployment provider for them, linked or unlinked (one an admin unlinked is not linked again), get the one 0047
   gave the others: provider null, the member's issuer and subject, ``subject_hash`` the SHA-256 of issuer, a zero
   byte and subject, ``linked_via`` ``backfill``, ``linked_at`` the member's creation, a UUIDv7 id. Under
   ``baton.history_backfill`` (revision 0034) the row keeps the member's version: no version begins, nothing goes to
   history, and no journal entry is written (the revision is the record). The members are those a server built
   between 0047 and the identity-only sign-in added; the revision holds ``members`` locked, so no member is being
   added while it reads them. If any member with a subject is still without such an identity (a subject without an
   issuer, an issuer or a subject longer than an identity holds, or a subject another member's identity holds), the
   revision fails before it drops anything and names the first ten members; an operator fixes them and runs
   ``alembic upgrade`` again.
2. **The drop.** ``members.oidc_issuer`` and ``oidc_subject`` go from ``members`` and from ``members_history`` and its
   partitions (a version keeps its table's columns), with ``members_oidc_uq`` and ``members_oidc_subject_ix``, which
   only they used. ``members_oidc_subject_ix`` was built concurrently after 0033's commit, so a database migrated from
   before 0033 in one run has none yet: the revision drops it if it exists and retires it (``RETIRED_INDEXES``), so
   env.py never builds it again. The check that an erased member names no email, issuer or subject keeps its email
   part as ``members_erased_no_email_ck``, added ``NOT VALID`` and validated after the commit: every row passes it,
   since it held the stronger check. ``baton_sign_in_memberships(issuer, subject)`` (0033), the chooser's lookup
   before ``baton_memberships_for_identity``, goes with the columns it read. Only the catalog changes: no row is
   rewritten.
3. **Erasure.** ``baton_erase_member_history`` is defined again as 0051 left it, without the two columns in what it
   copies from the erased member into her past versions.

Row-level security, the policies and the grants of ``members`` and ``members_history`` stay as they are:
``resolver_read`` on ``members`` serves ``baton_memberships_for_identity``.

**Locks.** Dropping a column takes ``ACCESS EXCLUSIVE`` on ``members``, ``members_history`` and its partitions. The
revision first asks for it with ``NOWAIT``, retried every 50 ms for at most 30 seconds: while a transaction writes a
member, the revision waits without a queued lock request, so members are read and written meanwhile, and requests wait
only while it holds the lock (the backfill of the few members without an identity, and catalog changes). After 30
seconds of a busy table it fails, and the next ``alembic upgrade`` repeats it.

**Forward fix.** The values are gone with the columns; ``member_identities`` holds each link they named. A link the
backfill should not have made is unlinked by an admin (``identity_links``), and a member it should have linked signs in
and is linked by the server, or an admin links her. A column needed again is added by a new revision.

Revision ID: 0089
Revises: 0088
Create Date: 2026-12-25
"""

from baton_ddl import ValidatedLater, execute, forward_only

revision = "0089"
down_revision = "0088"
branch_labels = None
depends_on = None

UUID7 = (
    "encode(set_bit(set_bit(overlay(uuid_send(gen_random_uuid()) placing "
    "substring(int8send((extract(epoch FROM clock_timestamp()) * 1000)::bigint) FROM 3) FROM 1 FOR 6), 52, 1), 53, 1), "
    "'hex')::uuid"
)
"""A UUIDv7 from the database clock, as 0047 writes the identities of the members that existed then."""

LOCKS = r"""
-- The lock first, with NOWAIT; a busy table releases what the attempt took (the savepoint).
DO $locks$
DECLARE
  give_up timestamptz := clock_timestamp() + interval '30 seconds';
BEGIN
  LOOP
    BEGIN
      LOCK TABLE baton.members, baton.members_history IN ACCESS EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0089 found members busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

BACKFILL = r"""
-- Every organization in turn (row-level security is forced for the owner too). The backfill flag stays on until the
-- commit, whose position check it answers; session_user is baton_owner, the migration job's login.
DO $backfill$
DECLARE
  o uuid;
  missing bigint;
  named text;
BEGIN
  PERFORM set_config('baton.history_backfill', 'on', true);
  FOR o IN SELECT baton.baton_organizations() LOOP
    PERFORM set_config('baton.org_id', o::text, true);
    INSERT INTO baton.member_identities (org_id, id, member_id, provider_id, issuer, subject, subject_hash,
                                         linked_via, linked_at, sys_from_txn, sys_from_at)
    SELECT m.org_id, @UUID7@, m.id, NULL, m.oidc_issuer, m.oidc_subject,
           sha256(convert_to(m.oidc_issuer, 'UTF8') || '\x00'::bytea || convert_to(m.oidc_subject, 'UTF8')),
           'backfill', m.created_at, m.sys_from_txn, m.sys_from_at
      FROM baton.members m
     WHERE m.org_id = o AND m.oidc_subject IS NOT NULL AND m.oidc_issuer IS NOT NULL
       -- what member_identities' checks allow; any other member is left to the check below, which names them
       AND char_length(m.oidc_issuer) BETWEEN 1 AND 500 AND char_length(m.oidc_subject) BETWEEN 1 AND 255
       AND NOT EXISTS (SELECT 1 FROM baton.member_identities i
                        WHERE i.org_id = o AND i.member_id = m.id AND i.provider_id IS NULL
                          AND i.issuer = m.oidc_issuer AND i.subject = m.oidc_subject)
    ON CONFLICT DO NOTHING;

    -- every member with a subject has its deployment identity before the columns go
    SELECT count(*), string_agg(u.id::text, ', ' ORDER BY u.id) FILTER (WHERE u.n <= 10) INTO missing, named
      FROM (SELECT m.id, row_number() OVER (ORDER BY m.id) AS n
              FROM baton.members m
             WHERE m.org_id = o AND m.oidc_subject IS NOT NULL
               AND NOT EXISTS (SELECT 1 FROM baton.member_identities i
                                WHERE i.org_id = o AND i.member_id = m.id AND i.provider_id IS NULL
                                  AND i.issuer = m.oidc_issuer AND i.subject = m.oidc_subject)) u;
    IF missing > 0 THEN
      RAISE EXCEPTION 'organization %: % members with a sign-in subject and no identity of the deployment provider '
        '(members %); link or correct them, then run alembic upgrade again', o, missing, named
        USING ERRCODE = 'object_not_in_prerequisite_state';
    END IF;
  END LOOP;
  PERFORM set_config('baton.org_id', '', true);
END
$backfill$;
""".replace("@UUID7@", UUID7)

LATER = ValidatedLater()

DROP = r"""
-- Owned by baton_resolver, like the lookups that stay.
SET LOCAL ROLE baton_resolver;
DROP FUNCTION baton.baton_sign_in_memberships(text, text);
RESET ROLE;

DROP INDEX baton.members_oidc_uq;
DROP INDEX IF EXISTS baton.members_oidc_subject_ix;   -- built after 0033's commit: none yet on a one-run install
ALTER TABLE baton.members DROP CONSTRAINT members_check1;   -- 0002's erased check, which named the two columns
ALTER TABLE baton.members DROP COLUMN oidc_issuer, DROP COLUMN oidc_subject;
ALTER TABLE baton.members_history DROP COLUMN oidc_issuer, DROP COLUMN oidc_subject;
""" + LATER.check("members", "members_erased_no_email_ck", "status <> 'erased' OR email IS NULL")

ERASURE = r"""
-- Erasure reaches history (ADR 0036), away periods (R59.7) and identities (ADR 0049): once the erasure has
-- pseudonymized the member's state rows, deleted their current away periods and unlinked their identities as erased
-- (issuer, subject and pairwise subject null, a random subject hash), older versions take the same pseudonyms, the
-- notes of every away period the member had are erased, the past versions of those periods are removed, and every
-- older version of the identities loses the issuer, the subject and the pairwise subject and gets a subject hash of
-- its own, the SHA-256 of two random UUIDs (D382), under the maintenance flag that lets the owner change history rows.
-- Run it in the erasure's transaction, after the state rows changed.
CREATE OR REPLACE FUNCTION baton.baton_erase_member_history(p_member uuid) RETURNS integer
  LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
DECLARE
  o uuid := nullif(current_setting('baton.org_id', true), '')::uuid;
  rewritten integer;
  devices_rewritten integer;
  notes_erased integer;
  periods_removed integer;
  capabilities_removed integer;
  identities_rewritten integer;
BEGIN
  IF o IS NULL OR p_member IS NULL THEN
    RAISE EXCEPTION 'baton.org_id and the member are required' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  PERFORM 1 FROM baton.members m WHERE m.org_id = o AND m.id = p_member AND m.status = 'erased';
  IF NOT FOUND THEN
    RAISE EXCEPTION 'member % is not erased: pseudonymize the state rows first', p_member
      USING ERRCODE = 'object_not_in_prerequisite_state';
  END IF;
  IF EXISTS (SELECT 1 FROM baton.member_away_periods a WHERE a.org_id = o AND a.member_id = p_member) THEN
    RAISE EXCEPTION 'member % still has away periods: delete them first', p_member
      USING ERRCODE = 'object_not_in_prerequisite_state';
  END IF;
  IF EXISTS (SELECT 1 FROM baton.member_identities i
              WHERE i.org_id = o AND i.member_id = p_member
                AND (i.issuer IS NOT NULL OR i.subject IS NOT NULL OR i.pairwise_sub IS NOT NULL)) THEN
    RAISE EXCEPTION 'member % still has identities that name them: unlink them as erased first', p_member
      USING ERRCODE = 'object_not_in_prerequisite_state';
  END IF;
  PERFORM set_config('baton.journal_maintenance', 'on', true);
  UPDATE baton.members_history h
     SET display_name = m.display_name, email = m.email, subject_hash = m.subject_hash,
         placeholder_identity = m.placeholder_identity
    FROM baton.members m
   WHERE h.org_id = o AND h.id = p_member AND m.org_id = o AND m.id = p_member;
  GET DIAGNOSTICS rewritten = ROW_COUNT;
  UPDATE baton.devices_history h
     SET name = d.name
    FROM baton.devices d
   WHERE h.org_id = o AND h.member_id = p_member AND d.org_id = o AND d.id = h.id;
  GET DIAGNOSTICS devices_rewritten = ROW_COUNT;
  UPDATE baton.texts t
     SET body = NULL, salt = NULL, erased_at = now()
   WHERE t.org_id = o AND t.erased_at IS NULL
     AND t.id IN (SELECT h.note_text_id FROM baton.member_away_periods_history h
                   WHERE h.org_id = o AND h.member_id = p_member AND h.note_text_id IS NOT NULL);
  GET DIAGNOSTICS notes_erased = ROW_COUNT;
  DELETE FROM baton.member_away_periods_history h WHERE h.org_id = o AND h.member_id = p_member;
  GET DIAGNOSTICS periods_removed = ROW_COUNT;
  DELETE FROM baton.member_capabilities_history h WHERE h.org_id = o AND h.member_id = p_member;
  GET DIAGNOSTICS capabilities_removed = ROW_COUNT;
  -- every version, whatever it still names: a version an earlier erasure cleared kept the hash it had
  UPDATE baton.member_identities_history h
     SET issuer = NULL, subject = NULL, pairwise_sub = NULL,
         subject_hash = sha256(uuid_send(gen_random_uuid()) || uuid_send(gen_random_uuid()))
   WHERE h.org_id = o AND h.member_id = p_member;
  GET DIAGNOSTICS identities_rewritten = ROW_COUNT;
  PERFORM set_config('baton.journal_maintenance', 'off', true);
  RETURN rewritten + devices_rewritten + notes_erased + periods_removed + capabilities_removed + identities_rewritten;
END $$;
"""

VALIDATIONS = tuple(LATER.validations)

RETIRED_INDEXES = ("members_oidc_subject_ix",)
"""0033's lookup of members by subject, which goes with the column: env.py no longer builds it."""


def upgrade() -> None:
    # Reviewed 2026-12-25: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(LOCKS + BACKFILL + DROP + ERASURE)


def downgrade() -> None:
    forward_only()
