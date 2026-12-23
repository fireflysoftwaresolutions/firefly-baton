# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md, "Identity and access" (organization sign-in) and ADR 0049.
"""Organization sign-in, from the Security engineer's review (ADR 0049, D381, D382): the count of refusals past the
hour's first 60, no secret in the providers' history, least reads of provider tests and providers, a cap of broker
codes per member, and erasure of the identities' subject hash in history.

Phase: expand; nothing to contract.

1. **``sign_in_refusal_counts``** (D381), a new tenant table: one row per organization, whole hour of UTC, reason
   word and provider (null: the deployment provider; ``NULLS NOT DISTINCT`` makes it one value), counting the
   refusals past the hour's first 60 until the hourly job journals them as ``sign_in.refusals_counted`` and deletes
   them. Not tracked in history: the job's journal entry is the record. Forced row-level security with the tenant
   policy and ``baton_app``'s privileges.
2. **No ciphertext in ``identity_providers_history``**, so ADR 0049's "removal wipes the secret" holds in history
   too. A trigger, not a cleanup at each change: ``identity_providers_history_no_secret`` (a ``BEFORE INSERT OR
   UPDATE`` row trigger of the partitioned table, which PostgreSQL clones to every partition, those attached later
   included) sets the live and the staged ciphertext and nonce of every version that enters history to null. No reader ever decrypts a past version's secret, and the key id,
   last 4 characters and dates that tell an administrator which secret a version had stay; history never holds a
   ciphertext, not even between a change and a cleanup, and stays append-only for the runtime. The rows history
   already holds are cleared once here, under the maintenance flag, per organization that has a provider (the
   table holds a few versions per organization), in the transaction that adds the trigger.
3. **``baton_readonly``** loses ``SELECT`` on ``identity_provider_tests`` and gets it on every column but ``arrived``,
   the administrator's claims (personal data).
4. **``baton_resolver``** loses ``SELECT`` on ``identity_providers`` and gets it on ``org_id``, ``id`` and ``status``,
   all that ``baton_sign_in_route`` and ``baton_memberships_for_identity`` read.
5. **``broker_codes_cap``** refuses a sixth live code of one member before the deployment's 1,000, so one member
   cannot use up the codes every MCP sign-in needs; both counts run under the same advisory lock, with the same
   ``program_limit_exceeded`` the server answers as unavailable. ``broker_codes_member_ix`` serves the member's
   count, built concurrently after the commit (the table holds codes); until it is valid the count reads the few
   rows of one minute.
6. **``baton_erase_member_history``** also gives every history version of the member's identities a new subject
   hash, the SHA-256 of two random UUIDs drawn per row (D382), as the erasure does to the identities themselves:
   nothing recomputes it from an issuer and a subject once they are gone.

**Locks.** The revision first locks the tables that hold rows and that it references or adds a trigger to, in one
order, in ``SHARE ROW EXCLUSIVE`` mode (reads go on): ``organizations`` and ``identity_providers`` (the new table's
foreign keys), then ``identity_providers_history`` with its partitions. Each lock is asked with ``NOWAIT``; an
attempt that finds a table busy releases what it took and tries again 50 ms later, so the revision never waits for
a lock while it holds another and takes no part in a deadlock with the running version (which writes a provider,
then its history). After 30 seconds of busy tables it fails, and the next ``alembic upgrade`` repeats it. Grants and
function replacements take no table lock.

**Forward fix.** A rule here that proves wrong is changed by a new revision: a new ``broker_codes_cap`` body, new
grants, or ``DROP TRIGGER identity_providers_history_no_secret`` (ciphertexts cleared from history stay cleared;
the state rows keep the live secret).

Revision ID: 0051
Revises: 0050
Create Date: 2026-12-22
"""

from baton_ddl import ConcurrentIndex, app_grants, execute, forward_only, tenant_tables

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None

LOCKS = r"""
-- Every lock first, in one order, each with NOWAIT; a busy table releases what the attempt took (the block's savepoint).
DO $locks$
DECLARE
  give_up timestamptz := clock_timestamp() + interval '30 seconds';
BEGIN
  LOOP
    BEGIN
      LOCK TABLE baton.organizations, baton.identity_providers, baton.identity_providers_history
        IN SHARE ROW EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0051 found its tables busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
SET LOCAL lock_timeout = '5s';
"""

COUNTS = r"""
CREATE TABLE baton.sign_in_refusal_counts (    -- not tracked in history: the hourly job journals the counts it deletes
  org_id      uuid NOT NULL REFERENCES baton.organizations (id),
  hour        timestamptz NOT NULL CHECK (hour = date_trunc('hour', hour, 'UTC')),   -- a whole hour of UTC
  reason      text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,39}$'),   -- a RefusalReason word, never free text
  provider_id uuid,                                -- null: the deployment provider
  count       integer NOT NULL CHECK (count >= 1),  -- the refusals past the hour's first 60
  FOREIGN KEY (org_id, provider_id) REFERENCES baton.identity_providers (org_id, id),
  -- the counts port's upsert (ON CONFLICT ON CONSTRAINT) and the job's take of the hours before (org_id, hour <)
  CONSTRAINT sign_in_refusal_counts_uq UNIQUE NULLS NOT DISTINCT (org_id, hour, reason, provider_id)
);
"""

HISTORY = r"""
-- A version that enters the providers' history keeps no ciphertext and no nonce, live or staged.
CREATE FUNCTION baton.identity_providers_history_no_secret() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
BEGIN
  NEW.secret_ciphertext := NULL;
  NEW.secret_nonce := NULL;
  NEW.staged_secret_ciphertext := NULL;
  NEW.staged_secret_nonce := NULL;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION baton.identity_providers_history_no_secret() FROM PUBLIC;
CREATE TRIGGER identity_providers_history_no_secret BEFORE INSERT OR UPDATE ON baton.identity_providers_history
  FOR EACH ROW EXECUTE FUNCTION baton.identity_providers_history_no_secret();

-- What history already holds, once: per organization with a provider (row-level security binds the owner too), as
-- baton_resolver lists them, under the maintenance flag that lets the owner change history rows.
DO $clear$
DECLARE
  organizations uuid[];
  o uuid;
BEGIN
  SET LOCAL ROLE baton_resolver;
  organizations := ARRAY(SELECT DISTINCT p.org_id FROM baton.identity_providers p ORDER BY p.org_id);
  RESET ROLE;
  PERFORM set_config('baton.journal_maintenance', 'on', true);
  FOREACH o IN ARRAY organizations LOOP
    PERFORM set_config('baton.org_id', o::text, true);
    UPDATE baton.identity_providers_history h
       SET secret_ciphertext = NULL, secret_nonce = NULL, staged_secret_ciphertext = NULL, staged_secret_nonce = NULL
     WHERE h.org_id = o
       AND (h.secret_ciphertext IS NOT NULL OR h.secret_nonce IS NOT NULL
            OR h.staged_secret_ciphertext IS NOT NULL OR h.staged_secret_nonce IS NOT NULL);
  END LOOP;
  PERFORM set_config('baton.org_id', '', true);
  PERFORM set_config('baton.journal_maintenance', 'off', true);
END
$clear$;
"""

READS = r"""
-- The administrator's claims of a provider test are personal data: the read-only role reads every other column.
REVOKE SELECT ON baton.identity_provider_tests FROM baton_readonly;
GRANT SELECT (org_id, id, provider_id, of_settings, provider_version, state, steps, would, applied,
              started_by_member_id, started_at, ended_at) ON baton.identity_provider_tests TO baton_readonly;

-- The sign-in lookups read a provider's organization, id and status, nothing else.
REVOKE SELECT ON baton.identity_providers FROM baton_resolver;
GRANT SELECT (org_id, id, status) ON baton.identity_providers TO baton_resolver;
"""

BROKER = r"""
-- At most 5 live codes per member and 1,000 per deployment; the advisory lock makes concurrent inserts count one
-- after another.
CREATE OR REPLACE FUNCTION baton.broker_codes_cap() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('baton:broker-codes', 0));
  IF (SELECT count(*) FROM baton.broker_codes c
       WHERE c.org_id = NEW.org_id AND c.member_id = NEW.member_id AND c.expires_at > now()) >= 5 THEN
    RAISE EXCEPTION 'too many broker codes of one member waiting to be redeemed' USING ERRCODE = 'program_limit_exceeded';
  END IF;
  IF (SELECT count(*) FROM baton.broker_codes c WHERE c.expires_at > now()) >= 1000 THEN
    RAISE EXCEPTION 'too many broker codes waiting to be redeemed' USING ERRCODE = 'program_limit_exceeded';
  END IF;
  RETURN NEW;
END $$;
"""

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

CONCURRENT_INDEXES = (
    # the cap's count of one member's live codes, and the member's foreign key
    ConcurrentIndex("broker_codes_member_ix", "broker_codes", "(org_id, member_id, expires_at)"),
)


def upgrade() -> None:
    # Reviewed 2026-12-23: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(
        LOCKS
        + COUNTS
        + tenant_tables(["sign_in_refusal_counts"])
        + app_grants(["sign_in_refusal_counts"])
        + HISTORY
        + READS
        + BROKER
        + ERASURE
    )


def downgrade() -> None:
    forward_only()
