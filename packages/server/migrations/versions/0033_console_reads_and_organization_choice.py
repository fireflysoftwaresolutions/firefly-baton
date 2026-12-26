# ruff: noqa: E501
# The DDL follows docs/architecture/data-model.md and ADR 0046.
"""What the console reads that was not recorded, the trace relations of findings, and the choice of an organization
at sign-in (ADR 0046, ADR 0032, D160).

Phase: expand; nothing to contract. Every check and foreign key a table that holds rows already gains is added ``NOT
VALID`` (no scan under the table's lock) and validated after the commit.

- **Lessons:** ``recorded_at`` (when the lesson was recorded where it began: in baton, its creation; for an imported
  lesson, the devkit record's first day), ``imported_at`` (when baton imported it) and the rest of the recording
  attribution (agent, device, session, lane, service account, on-behalf member; the trust is ``recorded_trust``),
  with the indexes of ``listLessons``' time window and agent filter. 0035 fills the two times of existing rows.
- **Device approvals:** ``used_at``, when the device took its token; the lockout is ``failed_approvals`` reaching
  its maximum, which the server keeps and the view only flags.
- **Dataset versions:** ``results.dataset_key``, the dataset a ``dataset_version`` result is a version of, as the
  text of its ``details.dataset`` in jsonb's canonical form, so the newest version of a dataset is one index probe
  (``results_dataset_ix``): an expression on ``details`` cannot use an index under the tenant policy (``->`` is not
  leakproof). The ledger writes it with the result; 0035 fills it for existing results.
- **Trace edges:** the relation check takes ``wasQuotedFrom``, ``hadPrimarySource`` and ``baton:cites`` (ADR 0012 as
  ADR 0032 amends it); added ``NOT VALID`` and validated after the commit.
- **Choosing an organization (D160):** ``console_login_attempts.organization_slug`` keeps ``consoleLogin``'s
  ``organization``; ``console_pending_sign_ins`` holds a sign-in that has its identity but no organization yet (the
  ``__Host-baton_signin`` cookie, 5 minutes, single use), outside any organization like the attempts, capped at 1,000
  rows. ``baton_sign_in_memberships(issuer, subject)`` answers, before any organization is set, the organizations
  where that identity is an active person, as ``baton_resolver``.

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-21
"""

from baton_ddl import (
    Column,
    ConcurrentIndex,
    ValidatedLater,
    Validation,
    execute,
    forward_only,
    lookup_policies,
)

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None

DEVICE_LABEL = "('web_console', 'connector', 'cloud', 'runner')"
RELATIONS = (
    "('wasGeneratedBy', 'used', 'wasAssociatedWith', 'actedOnBehalfOf', 'wasAttributedTo', 'wasDerivedFrom', "
    "'wasInformedBy', 'wasQuotedFrom', 'hadPrimarySource', 'baton:implements', 'baton:partOf', 'baton:checks', "
    "'baton:approves', 'baton:decides', 'baton:carries', 'baton:ranOn', 'baton:retracts', 'baton:cites')"
)

LATER = ValidatedLater()

LESSONS = LATER.columns(
    "lessons",
    [
        # existing rows take the time of this revision until 0035 fills them from created_at and first_seen
        Column("recorded_at", "timestamptz", "NOT NULL DEFAULT now()"),
        Column("imported_at", "timestamptz"),
        Column("recorded_by_agent_id", "uuid"),
        Column("recorded_by_device_id", "uuid"),
        Column(
            "recorded_by_device_label",
            "text",
            f"CONSTRAINT lessons_recorded_by_device_label_ck CHECK (recorded_by_device_label IN {DEVICE_LABEL})",
        ),
        Column("recorded_by_session_id", "uuid"),
        Column("recorded_by_lane_id", "uuid"),
        Column("recorded_by_service_account_id", "uuid"),
        Column("recorded_by_on_behalf_member_id", "uuid"),
    ],
) + LATER.check("lessons", "lessons_imported_at_ck", "imported OR imported_at IS NULL")

RESULTS = LATER.columns("results", [Column("dataset_key", 'text COLLATE "C"')]) + LATER.check(
    "results", "results_dataset_key_ck", "dataset_key IS NULL OR kind = 'dataset_version'"
)

DEVICES = LATER.plain_columns("device_authorizations", [Column("used_at", "timestamptz")]) + LATER.check(
    "device_authorizations", "device_authorizations_used_at_ck", "used_at IS NULL OR status = 'consumed'"
)

TRACE = (
    "ALTER TABLE baton.trace_edges DROP CONSTRAINT trace_edges_relation_check;\n"
    f"ALTER TABLE baton.trace_edges ADD CONSTRAINT trace_edges_relation_check CHECK (relation IN {RELATIONS}) NOT VALID;\n"
)

SIGN_IN_SLUG = LATER.plain_columns(
    "console_login_attempts",
    [
        Column(
            "organization_slug",
            "text",
            "CONSTRAINT console_login_attempts_organization_slug_ck CHECK (organization_slug ~ '^[a-z0-9][a-z0-9-]{0,62}$')",
        )
    ],
)
SIGN_IN = r"""
CREATE TABLE baton.console_pending_sign_ins (  -- no RLS: the person has not chosen an organization yet (D160)
  id_hash       bytea PRIMARY KEY CHECK (octet_length(id_hash) = 32),       -- SHA-256 of the __Host-baton_signin value
  oidc_issuer   text NOT NULL CHECK (char_length(oidc_issuer) BETWEEN 1 AND 2000),
  oidc_subject  text NOT NULL CHECK (char_length(oidc_subject) BETWEEN 1 AND 255),
  auth_time     timestamptz NOT NULL,                                       -- the provider's authentication time
  return_to     text CHECK (char_length(return_to) <= 2000 AND return_to ~ '^/([^/\\]|$)'),   -- a console path only
  created_at    timestamptz NOT NULL DEFAULT now(),
  expires_at    timestamptz NOT NULL,
  CONSTRAINT console_pending_sign_ins_expiry_ck CHECK (expires_at <= created_at + interval '5 minutes')
);
CREATE INDEX console_pending_sign_ins_age_ix ON baton.console_pending_sign_ins (expires_at);
-- the choice takes its row with DELETE ... RETURNING (single use); at most 1,000 rows; cleaned with the attempts

CREATE FUNCTION baton.console_pending_sign_ins_cap() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('baton:console-pending-sign-ins', 0));
  IF (SELECT count(*) FROM baton.console_pending_sign_ins p WHERE p.expires_at > now()) >= 1000 THEN
    RAISE EXCEPTION 'too many sign-ins waiting for an organization' USING ERRCODE = 'program_limit_exceeded';
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION baton.console_pending_sign_ins_cap() FROM PUBLIC;
CREATE TRIGGER console_pending_sign_ins_cap BEFORE INSERT ON baton.console_pending_sign_ins
  FOR EACH ROW EXECUTE FUNCTION baton.console_pending_sign_ins_cap();
"""

MEMBERSHIPS = r"""
-- Owned by baton_resolver, which reads through its resolver_read policies only: a pending sign-in has no
-- organization yet, so the tenant policy would hide every membership. It answers only active people.
SET LOCAL ROLE baton_resolver;
CREATE FUNCTION baton.baton_sign_in_memberships(p_issuer text, p_subject text)
  RETURNS TABLE (org_id uuid, slug text, name text, member_id uuid)
  LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
  SELECT o.id, o.slug, o.name, m.id
    FROM baton.members m JOIN baton.organizations o ON o.id = m.org_id
   WHERE m.oidc_issuer = p_issuer AND m.oidc_subject = p_subject
     AND m.kind = 'person' AND m.status = 'active'
   ORDER BY o.slug, o.id
$$;
REVOKE ALL ON FUNCTION baton.baton_sign_in_memberships(text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_sign_in_memberships(text, text) TO baton_app;
RESET ROLE;
"""

CONCURRENT_INDEXES = (
    ConcurrentIndex("lessons_recorded_ix", "lessons", "(org_id, recorded_at DESC, id)"),
    ConcurrentIndex(
        "lessons_agent_ix",
        "lessons",
        "(org_id, recorded_by_agent_id, recorded_at DESC, id)",
        "recorded_by_agent_id IS NOT NULL",
    ),
    ConcurrentIndex(
        "results_dataset_ix", "results", "(org_id, dataset_key, recorded_at DESC, id)", "dataset_key IS NOT NULL"
    ),
    # a sign-in's identity across organizations (baton_sign_in_memberships)
    ConcurrentIndex("members_oidc_subject_ix", "members", "(oidc_subject, oidc_issuer)", "oidc_subject IS NOT NULL"),
)

VALIDATIONS = (Validation("trace_edges", "trace_edges_relation_check"), *LATER.validations)


def upgrade() -> None:
    execute(
        LESSONS
        + RESULTS
        + DEVICES
        + TRACE
        + SIGN_IN_SLUG
        + SIGN_IN
        + "GRANT SELECT, INSERT, DELETE ON baton.console_pending_sign_ins TO baton_app;\n"
        + lookup_policies("baton_resolver", "resolver_read", ["members"])
        + MEMBERSHIPS
    )


def downgrade() -> None:
    forward_only()
