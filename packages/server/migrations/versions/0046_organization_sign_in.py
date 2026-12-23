# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md, "Identity and access" (organization sign-in) and ADR 0049.
"""Organization sign-in (ADR 0049, R61): each organization's own identity provider, its tests and group mappings,
verified domains, the identities that link members to sign-ins, identity links, the sign-in policy with its
break-glass admins, and the codes of the broker that serves MCP sign-ins.

Phase: expand. Revision 0047 fills ``member_identities`` for the members that exist. ``members.oidc_issuer``,
``oidc_subject``, ``members_oidc_uq``, ``members_oidc_subject_ix`` and ``baton_sign_in_memberships`` stay until the
contract revision that follows the release: the running version signs people in through them, and the next one
writes both until then. That revision runs the backfill of 0047 once more before its checks, for the members the
running version adds while this release rolls out. Once 0047 has run, the running version's erasure of a member with a
sign-in subject is refused (``baton_erase_member_history`` below: that version does not unlink identities first), so
the version that unlinks them ships in the same release as these two revisions.

1. **New tenant tables:** ``identity_providers`` (at most one not removed per organization, the secret as AES-256-GCM
   ciphertext with its nonce and key id), ``identity_provider_tests``, ``identity_group_mappings``,
   ``verified_domains`` (one organization per verified domain on the deployment), ``member_identities`` (the key is
   the provider, the issuer and the subject; ``NULLS NOT DISTINCT`` makes the deployment provider, null, one value),
   ``identity_links`` and ``break_glass_admins``. They hold no rows, so their constraints and indexes are built here,
   and each gets forced row-level security with the tenant policy and ``baton_app``'s privileges. All but the tests
   are tracked in history; their excluded columns are the ones a write changes without a journal entry:
   ``identity_providers.passed_test_id`` (the 24-hour cleanup of tests sets it to null through its foreign key),
   ``verified_domains.last_checked_at`` (the daily check) and ``member_identities.last_sign_in_at`` (each sign-in).
2. **Columns on tables that hold rows:** the sign-in policy on ``organizations`` (with ``sign_in_required_since``,
   null exactly while the organization does not require its provider: both are new, so no row needs a value), a
   membership's source on ``team_members``, the provider, purpose and identity of ``console_sessions``, the purpose
   and target of ``console_login_attempts``, and a broker request on ``console_pending_sign_ins``. Each is nullable
   or has a constant default (only the catalog changes); their checks and foreign keys are added ``NOT VALID`` (no
   scan under the table's lock) and validated after the commit; tracked tables get the columns in their history too.
   ``team_members_mapping_ix`` is built concurrently after the commit, for the ``SET NULL`` a deleted mapping makes.
3. **``broker_codes``:** no row-level security, like the sign-in attempts: Keycloak redeems a code before the
   organization is known. A row holds ids, a nonce, a PKCE challenge, the redirect URI and ``auth_time``, never an
   email or a name; at most 1,000 live rows, counted under an advisory lock.
4. **Lookups,** owned by ``baton_resolver`` and executable by ``baton_app`` only: ``baton_sign_in_route(domain)``,
   the organization whose provider an email's domain routes to, and ``baton_memberships_for_identity(issuer,
   subject)``, the active memberships of a deployment provider identity for the chooser and the callback, each with
   its organization's provider while that is on. They read through ``resolver_read`` policies on
   ``verified_domains``, ``identity_providers`` and ``member_identities``.
5. **Erasure:** ``baton_erase_member_history`` refuses while an identity of the member still holds an issuer, a
   subject or a pairwise subject, and then clears those three columns from the identities' history (the subject's
   hash stays, as on ``members``).

**Locks.** The revision first locks every table that holds rows and that it changes or references, in one order:
the five tables it alters and the history of ``organizations`` and ``team_members`` in ``ACCESS EXCLUSIVE`` mode
(``organizations`` first), then ``members``, ``teams`` and ``texts`` in ``SHARE ROW EXCLUSIVE`` mode, which the new
foreign keys need. Each lock is asked with ``NOWAIT``: an attempt that finds a table busy releases what it took and
tries again 50 ms later. So the revision never waits for a lock while it holds another, takes no part in a deadlock
with the running version's transactions, and no request queues behind a lock it waits for; requests wait only while it
holds them all (under a second). After 30 seconds of busy tables the revision fails, and the next ``alembic
upgrade`` repeats it.

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-22
"""

from baton_ddl import (
    Column,
    ConcurrentIndex,
    ValidatedLater,
    app_grants,
    execute,
    forward_only,
    lookup_policies,
    tenant_tables,
    tracked_tables,
)

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None

TENANT_TABLES = (
    "identity_providers",
    "identity_provider_tests",
    "identity_group_mappings",
    "verified_domains",
    "member_identities",
    "identity_links",
    "break_glass_admins",
)

# (table, excluded columns, history list columns): data-model.md, the tracked tables and their excluded columns.
TRACKED: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("identity_providers", ("passed_test_id",), ()),
    ("identity_group_mappings", (), ("provider_id",)),
    ("verified_domains", ("last_checked_at",), ()),
    ("member_identities", ("last_sign_in_at",), ("member_id",)),
    ("identity_links", (), ()),
    ("break_glass_admins", (), ()),
)

LOCKED_FIRST = (
    "organizations",
    "organizations_history",
    "team_members",
    "team_members_history",
    "console_sessions",
    "console_login_attempts",
    "console_pending_sign_ins",
)
"""The tables the revision alters (with the history of the tracked ones), locked ``ACCESS EXCLUSIVE``, in order."""

REFERENCED = ("members", "teams", "texts")
"""The tables the new foreign keys reference and the revision does not alter, locked ``SHARE ROW EXCLUSIVE``."""

LOCKS = r"""
-- Every lock first, in one order, each with NOWAIT; a busy table releases what the attempt took (the block's savepoint).
DO $locks$
DECLARE
  give_up timestamptz := clock_timestamp() + interval '30 seconds';
BEGIN
  LOOP
    BEGIN
      LOCK TABLE @LOCKED_FIRST@ IN ACCESS EXCLUSIVE MODE NOWAIT;
      LOCK TABLE @REFERENCED@ IN SHARE ROW EXCLUSIVE MODE NOWAIT;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      IF clock_timestamp() >= give_up THEN
        RAISE EXCEPTION 'revision 0046 found its tables busy for 30 seconds; run alembic upgrade again'
          USING ERRCODE = 'lock_not_available';
      END IF;
    END;
    PERFORM pg_sleep(0.05);
  END LOOP;
END
$locks$;
""".replace("@LOCKED_FIRST@", ", ".join(f"baton.{name}" for name in LOCKED_FIRST)).replace(
    "@REFERENCED@", ", ".join(f"baton.{name}" for name in REFERENCED)
)

TABLES = r"""
SET LOCAL lock_timeout = '5s';

CREATE TABLE baton.identity_providers (
  org_id                 uuid NOT NULL REFERENCES baton.organizations (id),
  id                     uuid NOT NULL,
  kind                   text NOT NULL CHECK (kind IN ('entra_id', 'google_workspace', 'oidc')),
  name                   text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
  status                 text NOT NULL DEFAULT 'off' CHECK (status IN ('off', 'on', 'removed')),
  -- the live settings; http only for an emulated issuer in the dev and test profiles
  issuer                 text NOT NULL CHECK (char_length(issuer) BETWEEN 9 AND 500 AND issuer ~ '^https?://'),
  tenant_id              uuid,                    -- entra_id
  workspace_domain       text CHECK (workspace_domain IS NULL OR char_length(workspace_domain) BETWEEN 3 AND 253),
  client_id              text NOT NULL CHECK (char_length(client_id) BETWEEN 1 AND 200),
  secret_ciphertext      bytea,                   -- AES-256-GCM (D292); null once removed
  secret_nonce           bytea CHECK (secret_nonce IS NULL OR octet_length(secret_nonce) = 12),
  secret_key_id          text CHECK (secret_key_id IS NULL OR char_length(secret_key_id) BETWEEN 1 AND 40),
  secret_last4           text CHECK (secret_last4 IS NULL OR char_length(secret_last4) = 4),
  secret_ends_on         date,
  secret_set_at          timestamptz,
  groups_from            text NOT NULL CHECK (groups_from IN ('groups', 'roles', 'claim', 'none')),
  groups_claim           text CHECK (groups_claim IS NULL OR char_length(groups_claim) BETWEEN 1 AND 100),
  -- the staged settings: saved while on, applied by the next passing test of them (R61.4); never the secret
  staged                 jsonb CHECK (staged IS NULL OR jsonb_typeof(staged) = 'object'),
  staged_secret_ciphertext bytea,
  staged_secret_nonce    bytea CHECK (staged_secret_nonce IS NULL OR octet_length(staged_secret_nonce) = 12),
  staged_secret_key_id   text CHECK (staged_secret_key_id IS NULL OR char_length(staged_secret_key_id) BETWEEN 1 AND 40),
  staged_at              timestamptz,
  staged_version         integer,                 -- the provider version the staged settings were saved at
  passed_test_id         uuid,                    -- the last test of the live settings that passed
  turn_on_until          timestamptz,             -- passed_at + 24 hours (D299)
  turned_on_at           timestamptz,
  removed_at             timestamptz,
  created_by_member_id   uuid NOT NULL,
  created_at             timestamptz NOT NULL DEFAULT now(),
  version                integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  mappings_version       integer NOT NULL DEFAULT 1 CHECK (mappings_version >= 1),   -- bumped by putGroupMappings
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, created_by_member_id) REFERENCES baton.members (org_id, id),
  CHECK ((kind = 'entra_id') = (tenant_id IS NOT NULL)),
  CHECK ((kind = 'google_workspace') = (workspace_domain IS NOT NULL)),
  CHECK (kind <> 'google_workspace' OR groups_from = 'none'),
  CHECK (kind <> 'entra_id' OR groups_from IN ('groups', 'roles')),
  CHECK ((groups_from = 'claim') = (groups_claim IS NOT NULL)),
  CHECK ((status = 'removed') = (removed_at IS NOT NULL)),
  CHECK (status = 'removed' OR (secret_ciphertext IS NOT NULL AND secret_nonce IS NOT NULL AND secret_key_id IS NOT NULL
                                AND secret_last4 IS NOT NULL AND secret_set_at IS NOT NULL)),
  CHECK (status <> 'removed' OR (secret_ciphertext IS NULL AND staged_secret_ciphertext IS NULL)),
  CHECK ((staged IS NULL) = (staged_at IS NULL)),
  -- a staged ciphertext decrypts only with its nonce and its key
  CHECK ((staged_secret_ciphertext IS NULL) = (staged_secret_nonce IS NULL)
         AND (staged_secret_ciphertext IS NULL) = (staged_secret_key_id IS NULL))
);
CREATE UNIQUE INDEX identity_providers_one_uq ON baton.identity_providers (org_id) WHERE status <> 'removed';  -- R61.1
CREATE INDEX identity_providers_secret_end_ix ON baton.identity_providers (secret_ends_on) WHERE status <> 'removed';

CREATE TABLE baton.identity_provider_tests (  -- not tracked in history; rows and their claims are deleted at 24 hours
  org_id          uuid NOT NULL REFERENCES baton.organizations (id),
  id              uuid NOT NULL,
  provider_id     uuid NOT NULL,
  of_settings     text NOT NULL CHECK (of_settings IN ('live', 'staged')),
  provider_version integer NOT NULL,             -- a later change of the settings voids the test
  state           text NOT NULL DEFAULT 'waiting_for_sign_in'
                    CHECK (state IN ('waiting_for_sign_in', 'passed', 'failed', 'expired')),
  steps           jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(steps) = 'array'),
  arrived         jsonb CHECK (arrived IS NULL OR jsonb_typeof(arrived) = 'object'),   -- the admin's claims: personal data
  would           jsonb CHECK (would IS NULL OR jsonb_typeof(would) = 'object'),
  applied         boolean NOT NULL DEFAULT false,
  started_by_member_id uuid NOT NULL,
  started_at      timestamptz NOT NULL DEFAULT now(),
  ended_at        timestamptz,
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, provider_id) REFERENCES baton.identity_providers (org_id, id) ON DELETE CASCADE,
  FOREIGN KEY (org_id, started_by_member_id) REFERENCES baton.members (org_id, id),
  CHECK ((state = 'waiting_for_sign_in') = (ended_at IS NULL))
);
CREATE INDEX identity_provider_tests_age_ix ON baton.identity_provider_tests (started_at);
ALTER TABLE baton.identity_providers ADD CONSTRAINT identity_providers_passed_test_fk
  FOREIGN KEY (org_id, passed_test_id) REFERENCES baton.identity_provider_tests (org_id, id)
  ON DELETE SET NULL (passed_test_id);

CREATE TABLE baton.identity_group_mappings (
  org_id        uuid NOT NULL REFERENCES baton.organizations (id),
  id            uuid NOT NULL,
  provider_id   uuid NOT NULL,
  group_value   text NOT NULL CHECK (char_length(group_value) BETWEEN 1 AND 200),
  group_name    text CHECK (group_name IS NULL OR char_length(group_name) <= 200),
  team_id       uuid NOT NULL,
  team_role     text NOT NULL CHECK (team_role IN ('member', 'lead')),   -- teams only, never an organization role (D291)
  created_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, provider_id) REFERENCES baton.identity_providers (org_id, id),
  FOREIGN KEY (org_id, team_id) REFERENCES baton.teams (org_id, id),
  UNIQUE (org_id, provider_id, group_value, team_id)
);
-- putGroupMappings replaces the set in one transaction and bumps identity_providers.mappings_version; at most 200
-- rows per provider, enforced in the write

CREATE TABLE baton.verified_domains (
  org_id          uuid NOT NULL REFERENCES baton.organizations (id),
  id              uuid NOT NULL,
  domain          text NOT NULL CHECK (char_length(domain) BETWEEN 3 AND 253 AND domain = lower(domain)),
  status          text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'verified', 'failing', 'lapsed')),
  join_on_verified_email boolean NOT NULL DEFAULT false,
  challenge       text NOT NULL CHECK (char_length(challenge) = 43),   -- the TXT value's token; public once published
  verified_at     timestamptz,
  last_checked_at timestamptz,
  failing_since   timestamptz,
  removed_at      timestamptz,
  created_at      timestamptz NOT NULL DEFAULT now(),
  version         integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  CHECK ((status IN ('verified', 'failing')) <= (verified_at IS NOT NULL)),
  CHECK ((status = 'failing') = (failing_since IS NOT NULL))
);
CREATE UNIQUE INDEX verified_domains_org_uq ON baton.verified_domains (org_id, domain) WHERE removed_at IS NULL;
-- one organization per domain on a deployment (R61.5), enforced across tenants, row-level security or not
CREATE UNIQUE INDEX verified_domains_deployment_uq ON baton.verified_domains (domain)
  WHERE status IN ('verified', 'failing') AND removed_at IS NULL;
CREATE INDEX verified_domains_check_ix ON baton.verified_domains (last_checked_at) WHERE removed_at IS NULL;

CREATE TABLE baton.member_identities (
  org_id          uuid NOT NULL REFERENCES baton.organizations (id),
  id              uuid NOT NULL,
  member_id       uuid NOT NULL,
  provider_id     uuid,                          -- null: the deployment provider
  issuer          text CHECK (issuer IS NULL OR char_length(issuer) BETWEEN 1 AND 500),
  subject         text CHECK (subject IS NULL OR char_length(subject) BETWEEN 1 AND 255),   -- Entra oid, else sub (D290)
  subject_hash    bytea NOT NULL CHECK (octet_length(subject_hash) = 32),   -- SHA-256 of issuer || 0x00 || subject,
                                                                           -- kept after erasure
  pairwise_sub    text CHECK (pairwise_sub IS NULL OR char_length(pairwise_sub) <= 255),  -- Entra sub, for support
  linked_via      text NOT NULL CHECK (linked_via IN ('sign_in', 'invitation', 'domain', 'group', 'link', 'bootstrap',
                                                      'backfill')),
  linked_at       timestamptz NOT NULL DEFAULT now(),
  last_sign_in_at timestamptz,                   -- database time of the accepted callback, never a provider's claim (D308)
  unlinked_at     timestamptz,
  unlinked_reason text CHECK (unlinked_reason IN ('admin', 'provider_removed', 'erased')),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, member_id) REFERENCES baton.members (org_id, id),
  FOREIGN KEY (org_id, provider_id) REFERENCES baton.identity_providers (org_id, id),
  CHECK ((unlinked_at IS NULL) = (unlinked_reason IS NULL)),
  CHECK (unlinked_reason IS DISTINCT FROM 'erased' OR (issuer IS NULL AND subject IS NULL AND pairwise_sub IS NULL)),
  CHECK (unlinked_at IS NOT NULL OR (issuer IS NOT NULL AND subject IS NOT NULL))
);
-- the key is the provider, the issuer and the subject, never the subject alone (Entra: the tenant's issuer and oid)
CREATE UNIQUE INDEX member_identities_uq ON baton.member_identities (org_id, provider_id, issuer, subject)
  NULLS NOT DISTINCT WHERE unlinked_at IS NULL;
-- a member's identities, linked or not: the erasure reaches the unlinked ones too
CREATE INDEX member_identities_member_ix ON baton.member_identities (org_id, member_id);
-- baton_memberships_for_identity, across tenants: the chooser serves deployment provider sign-ins only
CREATE INDEX member_identities_lookup_ix ON baton.member_identities (issuer, subject)
  WHERE unlinked_at IS NULL AND provider_id IS NULL;

CREATE TABLE baton.identity_links (
  org_id          uuid NOT NULL REFERENCES baton.organizations (id),
  id              uuid NOT NULL,
  member_id       uuid NOT NULL,
  provider_id     uuid NOT NULL,
  state           text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'used', 'revoked', 'expired')),
  created_by_member_id uuid NOT NULL,
  reason_text_id  uuid NOT NULL,
  created_at      timestamptz NOT NULL DEFAULT now(),
  expires_at      timestamptz NOT NULL,
  used_at         timestamptz,
  identity_id     uuid,                          -- the identity the link recorded
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, member_id) REFERENCES baton.members (org_id, id),
  FOREIGN KEY (org_id, provider_id) REFERENCES baton.identity_providers (org_id, id),
  FOREIGN KEY (org_id, created_by_member_id) REFERENCES baton.members (org_id, id),
  FOREIGN KEY (org_id, reason_text_id) REFERENCES baton.texts (org_id, id),
  FOREIGN KEY (org_id, identity_id) REFERENCES baton.member_identities (org_id, id),
  CHECK (expires_at <= created_at + interval '168 hours'),          -- 7 days (R61.9)
  CHECK ((state = 'used') = (used_at IS NOT NULL AND identity_id IS NOT NULL))
);
CREATE UNIQUE INDEX identity_links_open_uq ON baton.identity_links (org_id, member_id, provider_id) WHERE state = 'open';
CREATE INDEX identity_links_expiry_ix ON baton.identity_links (expires_at) WHERE state = 'open';
CREATE INDEX identity_links_list_ix ON baton.identity_links (org_id, created_at DESC, id);   -- listIdentityLinks

CREATE TABLE baton.break_glass_admins (        -- 1 or 2 while sign_in_required (D298), enforced in putSignInPolicy
  org_id     uuid NOT NULL REFERENCES baton.organizations (id),
  member_id  uuid NOT NULL,
  named_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, member_id),
  FOREIGN KEY (org_id, member_id) REFERENCES baton.members (org_id, id)
);
"""

LATER = ValidatedLater()

EXISTING = (
    "SET LOCAL lock_timeout = '5s';\n"
    + LATER.columns(
        "organizations",
        [
            Column("sign_in_required", "boolean", "NOT NULL DEFAULT false"),  # R61.8
            Column(
                "sign_in_suspend_after_days",
                "integer",
                "NOT NULL DEFAULT 7 CONSTRAINT organizations_sign_in_suspend_after_days_check "
                "CHECK (sign_in_suspend_after_days BETWEEN 1 AND 30)",  # R61.10, D297
            ),
            Column(
                "sign_in_policy_version",
                "integer",
                "NOT NULL DEFAULT 1 CONSTRAINT organizations_sign_in_policy_version_check CHECK (sign_in_policy_version >= 1)",
            ),
            # when requiring last started, null while not required: the suspension window counts from it (ADR 0051)
            Column("sign_in_required_since", "timestamptz"),
        ],
    )
    + LATER.check(
        "organizations", "organizations_required_since_ck", "sign_in_required = (sign_in_required_since IS NOT NULL)"
    )
    + LATER.columns(
        "team_members",
        [
            Column(
                "source",
                "text",
                "NOT NULL DEFAULT 'manual' CONSTRAINT team_members_source_check CHECK (source IN ('manual', 'mapping'))",
            ),  # R61.7
            Column("mapping_id", "uuid"),
        ],
    )
    # a mapping deleted by putGroupMappings leaves its memberships as source 'mapping' with mapping_id null: the next
    # sign-in takes them out like a group that is gone
    + LATER.reference(
        "team_members",
        "team_members_mapping_fk",
        "(org_id, mapping_id)",
        "identity_group_mappings",
        "(org_id, id) ON DELETE SET NULL (mapping_id)",
    )
    + LATER.check("team_members", "team_members_source_ck", "source = 'mapping' OR mapping_id IS NULL")
    + LATER.plain_columns(
        "console_sessions",
        [
            Column("provider_id", "uuid"),  # the provider of the sign-in; null: the deployment provider
            Column(
                "purpose",
                "text",
                "NOT NULL DEFAULT 'full' CONSTRAINT console_sessions_purpose_check "
                "CHECK (purpose IN ('full', 'break_glass', 'link_only'))",
            ),
            Column("identity_id", "uuid"),  # the member identity of the sign-in
        ],
    )
    + LATER.reference(
        "console_sessions",
        "console_sessions_provider_fk",
        "(org_id, provider_id)",
        "identity_providers",
        "(org_id, id)",
    )
    + LATER.reference(
        "console_sessions", "console_sessions_identity_fk", "(org_id, identity_id)", "member_identities", "(org_id, id)"
    )
    + LATER.check(
        "console_sessions",
        "console_sessions_short_ck",
        "purpose = 'full' OR expires_at <= created_at + interval '1 hour'",
    )
    # still no row-level security: an attempt precedes the organization
    + LATER.plain_columns(
        "console_login_attempts",
        [
            Column(
                "purpose",
                "text",
                "NOT NULL DEFAULT 'sign_in' CONSTRAINT console_login_attempts_purpose_check "
                "CHECK (purpose IN ('sign_in', 'step_up', 'test', 'link', 'broker'))",
            ),
            Column("org_id", "uuid"),  # the organization whose provider the attempt goes to
            Column("provider_id", "uuid"),  # null: the deployment provider
            Column("member_id", "uuid"),  # test and link: the admin or the link's member
            Column("target_id", "uuid"),  # test: the test id; link: the link id
            Column(
                "login_hint",
                "text",
                "CONSTRAINT console_login_attempts_login_hint_check CHECK (login_hint IS NULL OR char_length(login_hint) <= 254)",
            ),  # logs keep its domain only
            Column(
                "broker_request",
                "jsonb",
                "CONSTRAINT console_login_attempts_broker_request_check "
                "CHECK (broker_request IS NULL OR jsonb_typeof(broker_request) = 'object')",
            ),  # the authorization server's state, nonce and code_challenge
        ],
    )
    + LATER.reference("console_login_attempts", "console_login_attempts_org_fk", "(org_id)", "organizations", "(id)")
    + LATER.reference(
        "console_login_attempts",
        "console_login_attempts_provider_fk",
        "(org_id, provider_id)",
        "identity_providers",
        "(org_id, id)",
    )
    + LATER.reference(
        "console_login_attempts", "console_login_attempts_member_fk", "(org_id, member_id)", "members", "(org_id, id)"
    )
    + LATER.check(
        "console_login_attempts",
        "console_login_attempts_purpose_ck",
        "(purpose IN ('test', 'link')) = (member_id IS NOT NULL AND target_id IS NOT NULL AND org_id IS NOT NULL) "
        "AND (purpose = 'broker') = (broker_request IS NOT NULL)",
    )
    + LATER.plain_columns(
        "console_pending_sign_ins",
        [
            Column(
                "broker_request",
                "jsonb",
                "CONSTRAINT console_pending_sign_ins_broker_request_check "
                "CHECK (broker_request IS NULL OR jsonb_typeof(broker_request) = 'object')",
            )  # a broker sign-in waiting for the chooser
        ],
    )
)

BROKER = r"""
CREATE TABLE baton.broker_codes (               -- no RLS: Keycloak redeems the code before the organization is known
  code_hash      bytea PRIMARY KEY CHECK (octet_length(code_hash) = 32),
  org_id         uuid NOT NULL REFERENCES baton.organizations (id),
  member_id      uuid NOT NULL,
  nonce          text NOT NULL CHECK (char_length(nonce) BETWEEN 8 AND 500),
  code_challenge text NOT NULL CHECK (char_length(code_challenge) BETWEEN 43 AND 128),
  redirect_uri   text NOT NULL CHECK (char_length(redirect_uri) <= 500),
  auth_time      timestamptz NOT NULL,           -- baton's record of the sign-in it rests on (D308)
  created_at     timestamptz NOT NULL DEFAULT now(),
  expires_at     timestamptz NOT NULL,
  FOREIGN KEY (org_id, member_id) REFERENCES baton.members (org_id, id),
  CONSTRAINT broker_codes_expiry_ck CHECK (expires_at <= created_at + interval '60 seconds'),
  CONSTRAINT broker_codes_auth_time_ck CHECK (auth_time <= created_at)
);
CREATE INDEX broker_codes_age_ix ON baton.broker_codes (expires_at);
-- brokerToken takes its row with DELETE ... RETURNING (single use); cleaned with the login attempts

-- At most 1,000 live codes; the advisory lock makes concurrent inserts count one after another.
CREATE FUNCTION baton.broker_codes_cap() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('baton:broker-codes', 0));
  IF (SELECT count(*) FROM baton.broker_codes c WHERE c.expires_at > now()) >= 1000 THEN
    RAISE EXCEPTION 'too many broker codes waiting to be redeemed' USING ERRCODE = 'program_limit_exceeded';
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION baton.broker_codes_cap() FROM PUBLIC;
CREATE TRIGGER broker_codes_cap BEFORE INSERT ON baton.broker_codes
  FOR EACH ROW EXECUTE FUNCTION baton.broker_codes_cap();
GRANT SELECT, INSERT, DELETE ON baton.broker_codes TO baton_app;
"""

LOOKUPS = r"""
-- Owned by baton_resolver, which reads through its resolver_read policies only: both run before the caller's
-- organization is known, so the tenant policy would hide every row. Each returns the minimum.
SET LOCAL ROLE baton_resolver;

-- The organization that verified the domain (verified, or failing its daily check), while its provider is on. The
-- caller lowercases the email's domain; anything else matches nothing.
CREATE FUNCTION baton.baton_sign_in_route(p_domain text)
  RETURNS TABLE (org_id uuid, slug text, provider_id uuid)
  LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
  SELECT o.id, o.slug, p.id
    FROM baton.verified_domains d
    JOIN baton.organizations o ON o.id = d.org_id
    JOIN baton.identity_providers p ON p.org_id = d.org_id AND p.status = 'on'
   WHERE char_length(p_domain) BETWEEN 3 AND 253 AND p_domain = lower(p_domain)
     AND d.domain = p_domain AND d.status IN ('verified', 'failing') AND d.removed_at IS NULL
$$;

-- The active person members a deployment provider identity links to, one per organization, with the organization's
-- provider while it is on (null otherwise): the caller then sets baton.org_id and reads the policy and the
-- break-glass admins under the tenant policy.
CREATE FUNCTION baton.baton_memberships_for_identity(p_issuer text, p_subject text)
  RETURNS TABLE (org_id uuid, member_id uuid, slug text, name text, provider_id uuid)
  LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
  SELECT o.id, m.id, o.slug, o.name, p.id
    FROM baton.member_identities i
    JOIN baton.members m ON m.org_id = i.org_id AND m.id = i.member_id
    JOIN baton.organizations o ON o.id = i.org_id
    LEFT JOIN baton.identity_providers p ON p.org_id = i.org_id AND p.status = 'on'
   WHERE i.issuer = p_issuer AND i.subject = p_subject AND i.provider_id IS NULL AND i.unlinked_at IS NULL
     AND m.kind = 'person' AND m.status = 'active'
   ORDER BY o.name, o.slug, o.id
$$;

REVOKE ALL ON FUNCTION baton.baton_sign_in_route(text), baton.baton_memberships_for_identity(text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_sign_in_route(text), baton.baton_memberships_for_identity(text, text) TO baton_app;
RESET ROLE;
"""

ERASURE = r"""
-- Erasure reaches history (ADR 0036), away periods (R59.7) and identities (ADR 0049): once the erasure has
-- pseudonymized the member's state rows, deleted their current away periods and unlinked their identities as erased
-- (issuer, subject and pairwise subject null), older versions take the same pseudonyms, the notes of every away
-- period the member had are erased, the past versions of those periods are removed, and the identities' older
-- versions lose the issuer, the subject and the pairwise subject, under the maintenance flag that lets the owner
-- change history rows. Run it in the erasure's transaction, after the state rows changed.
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
  UPDATE baton.member_identities_history h
     SET issuer = NULL, subject = NULL, pairwise_sub = NULL
   WHERE h.org_id = o AND h.member_id = p_member
     AND (h.issuer IS NOT NULL OR h.subject IS NOT NULL OR h.pairwise_sub IS NOT NULL);
  GET DIAGNOSTICS identities_rewritten = ROW_COUNT;
  PERFORM set_config('baton.journal_maintenance', 'off', true);
  RETURN rewritten + devices_rewritten + notes_erased + periods_removed + capabilities_removed + identities_rewritten;
END $$;
"""

CONCURRENT_INDEXES = (
    # the SET NULL of team_members_mapping_fk when putGroupMappings deletes a mapping
    ConcurrentIndex("team_members_mapping_ix", "team_members", "(org_id, mapping_id)", "mapping_id IS NOT NULL"),
)

VALIDATIONS = tuple(LATER.validations)


def upgrade() -> None:
    # Reviewed 2026-12-23: this file's DDL constants, run as baton_owner at deployment; no request input.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    execute(
        LOCKS
        + TABLES
        + EXISTING
        + BROKER
        + tenant_tables(TENANT_TABLES)
        + app_grants(TENANT_TABLES)
        + lookup_policies(
            "baton_resolver", "resolver_read", ["verified_domains", "identity_providers", "member_identities"]
        )
        + tracked_tables(TRACKED)
        + LOOKUPS
        + ERASURE
    )


def downgrade() -> None:
    forward_only()
