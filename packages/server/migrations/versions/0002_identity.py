# ruff: noqa: E501
# The DDL is the text of docs/architecture/data-model.md, kept line for line.
"""Identity and access: organizations, teams, members, agents, devices, tokens, console sessions and texts.

Phase: expand. Also the cross-organization lookups that run before the organization is known (owned by
baton_resolver), the texts immutability trigger and the caps on rows that precede an organization (device
authorizations and console sign-in attempts).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-21
"""

from baton_ddl import app_grants, execute, foreign_keys, forward_only, lookup_policies, tenant_tables

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TABLES = r"""
CREATE TABLE organizations (
  id                     uuid PRIMARY KEY,
  slug                   text NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
  name                   text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 200),
  default_team_id        uuid,                                   -- set right after the team row (deferred FK below)
  retention_months       integer NOT NULL DEFAULT 13 CHECK (retention_months BETWEEN 3 AND 120),
  legal_hold             boolean NOT NULL DEFAULT false,
  legal_hold_reason_text_id uuid,
  stale_end_minutes      integer NOT NULL DEFAULT 60 CHECK (stale_end_minutes BETWEEN 15 AND 1440),
  idle_after_minutes     integer NOT NULL DEFAULT 15 CHECK (idle_after_minutes BETWEEN 5 AND 240),
  member_auto_join_group text,                                   -- provider group whose users may join on first sign-in
  surface_claude_connectors boolean NOT NULL DEFAULT false,      -- R38.13, D31: each surface family off by default
  surface_chatgpt_app    boolean NOT NULL DEFAULT false,
  surface_api_tokens     boolean NOT NULL DEFAULT false,         -- service accounts, delegated and operator tokens
  privacy_notice         jsonb CHECK (privacy_notice IS NULL OR jsonb_typeof(privacy_notice) = 'object'),
                                                                 -- openapi PrivacyNotice; repeated in member exports (G-6)
  pseudonym_counter      integer NOT NULL DEFAULT 0,
  created_at             timestamptz NOT NULL DEFAULT now(),
  version                integer NOT NULL DEFAULT 1 CHECK (version >= 1)
);
-- RLS: USING (id = nullif(current_setting('baton.org_id', true), '')::uuid)

CREATE TABLE teams (
  org_id      uuid NOT NULL REFERENCES organizations (id) ON DELETE RESTRICT,
  id          uuid NOT NULL,
  name        text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 100),
  archived_at timestamptz,
  created_at  timestamptz NOT NULL DEFAULT now(),
  version     integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id)
);
CREATE UNIQUE INDEX teams_name_uq ON teams (org_id, lower(name)) WHERE archived_at IS NULL;
ALTER TABLE organizations ADD CONSTRAINT organizations_default_team_fk
  FOREIGN KEY (id, default_team_id) REFERENCES teams (org_id, id) DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE members (
  org_id        uuid NOT NULL REFERENCES organizations (id) ON DELETE RESTRICT,
  id            uuid NOT NULL,
  kind          text NOT NULL CHECK (kind IN ('person', 'placeholder')),
  status        text NOT NULL CHECK (status IN ('invited', 'active', 'deactivated', 'erased')),
  org_role      text NOT NULL DEFAULT 'member' CHECK (org_role IN ('admin', 'auditor', 'member')),
  display_name  text NOT NULL CHECK (char_length(display_name) BETWEEN 1 AND 120),
  email         text CHECK (email IS NULL OR char_length(email) <= 320),
  oidc_issuer   text,
  oidc_subject  text,
  subject_hash  bytea CHECK (subject_hash IS NULL OR octet_length(subject_hash) = 32),  -- kept after erasure
  placeholder_identity text,                                    -- 'user@machine' of an unmapped import identity
  merged_into_member_id uuid,
  time_zone     text NOT NULL DEFAULT 'UTC',
  pseudonym_no  integer,
  created_at    timestamptz NOT NULL DEFAULT now(),
  deactivated_at timestamptz,
  erased_at     timestamptz,
  version       integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, merged_into_member_id) REFERENCES members (org_id, id),
  CHECK ((status = 'erased') = (erased_at IS NOT NULL)),
  CHECK (status <> 'erased' OR (email IS NULL AND oidc_subject IS NULL AND oidc_issuer IS NULL)),
  CHECK (kind <> 'placeholder' OR placeholder_identity IS NOT NULL)
);
CREATE UNIQUE INDEX members_oidc_uq ON members (org_id, oidc_issuer, oidc_subject)
  WHERE oidc_subject IS NOT NULL;
CREATE UNIQUE INDEX members_email_uq ON members (org_id, lower(email)) WHERE email IS NOT NULL AND status <> 'erased';
CREATE UNIQUE INDEX members_placeholder_uq ON members (org_id, placeholder_identity) WHERE kind = 'placeholder';

CREATE TABLE team_members (
  org_id    uuid NOT NULL,
  team_id   uuid NOT NULL,
  member_id uuid NOT NULL,
  role      text NOT NULL CHECK (role IN ('lead', 'member')),
  added_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, team_id, member_id),
  FOREIGN KEY (org_id, team_id) REFERENCES teams (org_id, id) ON DELETE CASCADE,
  FOREIGN KEY (org_id, member_id) REFERENCES members (org_id, id) ON DELETE RESTRICT
);
CREATE INDEX team_members_member_ix ON team_members (org_id, member_id);

CREATE TABLE invitations (
  org_id      uuid NOT NULL REFERENCES organizations (id),
  id          uuid NOT NULL,
  email       text CHECK (char_length(email) <= 320),
  oidc_issuer  text CHECK (char_length(oidc_issuer) <= 300),       -- bootstrap admin binding: issuer and subject
  oidc_subject text CHECK (char_length(oidc_subject) <= 255),      -- instead of an email
  org_role    text NOT NULL DEFAULT 'member' CHECK (org_role IN ('admin', 'auditor', 'member')),
  team_id     uuid,
  team_role   text CHECK (team_role IN ('lead', 'member')),
  invited_by  uuid NOT NULL,
  expires_at  timestamptz NOT NULL,
  accepted_at timestamptz,
  member_id   uuid,
  created_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, team_id) REFERENCES teams (org_id, id),
  FOREIGN KEY (org_id, invited_by) REFERENCES members (org_id, id),
  CHECK (email IS NOT NULL OR (oidc_issuer IS NOT NULL AND oidc_subject IS NOT NULL)),
  CHECK ((oidc_issuer IS NULL) = (oidc_subject IS NULL))
);
CREATE UNIQUE INDEX invitations_open_uq ON invitations (org_id, lower(email)) WHERE accepted_at IS NULL AND email IS NOT NULL;

CREATE TABLE service_accounts (
  org_id     uuid NOT NULL REFERENCES organizations (id),
  id         uuid NOT NULL,
  name       text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 100),
  status     text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
  created_by uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  version    integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, created_by) REFERENCES members (org_id, id)
);
CREATE UNIQUE INDEX service_accounts_name_uq ON service_accounts (org_id, lower(name));

CREATE TABLE agents (
  org_id             uuid NOT NULL REFERENCES organizations (id),
  id                 uuid NOT NULL,
  member_id          uuid,
  service_account_id uuid,
  host_kind          text NOT NULL CHECK (host_kind ~ '^(claude-code|codex|claude-agent-sdk|openai-agents-sdk|direct|unknown|mcp:[A-Za-z0-9._:-]{1,120})$'),
  label              text NOT NULL DEFAULT '' CHECK (char_length(label) <= 80),
  created_at         timestamptz NOT NULL DEFAULT now(),
  version            integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, member_id) REFERENCES members (org_id, id),
  FOREIGN KEY (org_id, service_account_id) REFERENCES service_accounts (org_id, id),
  CHECK ((member_id IS NULL) <> (service_account_id IS NULL))
);
CREATE UNIQUE INDEX agents_identity_uq ON agents (org_id, coalesce(member_id, service_account_id), host_kind, label);

CREATE TABLE runner_environments (          -- R38.8: cloud environments an admin mapped to the organization
  org_id          uuid NOT NULL REFERENCES organizations (id),
  id              uuid NOT NULL,
  platform        text NOT NULL CHECK (platform IN ('claude-code-self-hosted', 'codex-cloud')),
  name            text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 100),
  issuer          text NOT NULL CHECK (issuer ~ '^https://'),        -- the workload token's iss
  audience        text NOT NULL,                                     -- the aud baton requires
  jwks_uri        text NOT NULL CHECK (jwks_uri ~ '^https://'),
  environment_claim text NOT NULL,                                   -- claim name and value that identify the environment
  environment_value text NOT NULL,
  member_claim    text NOT NULL DEFAULT 'email' CHECK (member_claim IN ('email', 'sub')),
  enabled         boolean NOT NULL DEFAULT true,
  created_by_member_id uuid NOT NULL,
  created_at      timestamptz NOT NULL DEFAULT now(),
  version         integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id)
);
CREATE UNIQUE INDEX runner_environments_uq ON runner_environments (org_id, issuer, environment_claim, environment_value);

CREATE TABLE runner_member_subjects (       -- member_claim = 'sub': an explicit subject per member (C-BE-10)
  org_id         uuid NOT NULL REFERENCES organizations (id),
  environment_id uuid NOT NULL,
  subject        text NOT NULL CHECK (char_length(subject) BETWEEN 1 AND 255),
  member_id      uuid NOT NULL,
  PRIMARY KEY (org_id, environment_id, subject),
  FOREIGN KEY (org_id, environment_id) REFERENCES runner_environments (org_id, id),
  FOREIGN KEY (org_id, member_id) REFERENCES members (org_id, id)
);

CREATE TABLE runner_token_uses (            -- each exchanged workload token's jti once for its lifetime (C-BE-10)
  org_id         uuid NOT NULL REFERENCES organizations (id),
  environment_id uuid NOT NULL,
  jti_hash       bytea NOT NULL CHECK (octet_length(jti_hash) = 32),
  used_until     timestamptz NOT NULL,      -- the workload token's exp
  PRIMARY KEY (org_id, environment_id, jti_hash),
  FOREIGN KEY (org_id, environment_id) REFERENCES runner_environments (org_id, id)
);
CREATE INDEX runner_token_uses_age_ix ON runner_token_uses (used_until);

CREATE TABLE devices (
  org_id             uuid NOT NULL REFERENCES organizations (id),
  id                 uuid NOT NULL,
  member_id          uuid,
  service_account_id uuid,
  kind               text NOT NULL CHECK (kind IN ('local', 'cloud', 'connector')),   -- R38.6
  name               text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
  platform           text CHECK (platform IN ('macos', 'windows', 'linux', 'cloud', 'connector')),
  os_version         text CHECK (char_length(os_version) <= 60),
  install_id_hash    bytea CHECK (install_id_hash IS NULL OR octet_length(install_id_hash) = 32),  -- SHA-256 of the random installation id (ADR 0022)
  mcp_client_id      text CHECK (char_length(mcp_client_id) <= 200),                        -- kind 'connector', OAuth
  connector_auth     text CHECK (connector_auth IN ('oauth', 'header_token')),              -- kind 'connector' (D45)
  connector_host     text CHECK (connector_host IN ('claude-ai', 'claude-desktop', 'chatgpt', 'claude-code', 'codex', 'vscode', 'other')),
  runner_platform    text CHECK (runner_platform IN ('claude-code-web', 'claude-code-self-hosted', 'codex-cloud', 'other')),  -- kind 'cloud'
  runner_environment_id uuid,                                                              -- kind 'cloud', mapped by an admin
  public_key_jwk     jsonb,                                                                   -- DPoP, next release
  status             text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'lost', 'revoked')),
  created_at         timestamptz NOT NULL DEFAULT now(),
  last_seen_at       timestamptz,
  revoked_at         timestamptz,
  revoked_reason_text_id uuid,
  version            integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, member_id) REFERENCES members (org_id, id),
  FOREIGN KEY (org_id, service_account_id) REFERENCES service_accounts (org_id, id),
  FOREIGN KEY (org_id, runner_environment_id) REFERENCES runner_environments (org_id, id),
  CHECK ((member_id IS NULL) <> (service_account_id IS NULL)),
  CHECK ((status = 'active') = (revoked_at IS NULL)),
  CHECK ((kind = 'connector') = (connector_auth IS NOT NULL)),
  CHECK (kind <> 'connector' OR (connector_auth = 'oauth') = (mcp_client_id IS NOT NULL))
);
CREATE UNIQUE INDEX devices_install_uq ON devices (org_id, coalesce(member_id, service_account_id), install_id_hash)
  WHERE install_id_hash IS NOT NULL AND status = 'active';
CREATE UNIQUE INDEX devices_connector_uq ON devices (org_id, coalesce(member_id, service_account_id), mcp_client_id)
  WHERE kind = 'connector' AND status = 'active';

CREATE TABLE connector_revocations (        -- the revocation watermark per member and OAuth client (C-SE-04)
  org_id        uuid NOT NULL REFERENCES organizations (id),
  member_id     uuid NOT NULL,
  mcp_client_id text NOT NULL CHECK (char_length(mcp_client_id) <= 200),
  not_before    timestamptz NOT NULL,        -- a JWT whose auth_time is earlier is refused; no device is re-created
  PRIMARY KEY (org_id, member_id, mcp_client_id),
  FOREIGN KEY (org_id, member_id) REFERENCES members (org_id, id)
);
CREATE UNIQUE INDEX devices_cloud_uq ON devices (org_id, member_id, runner_environment_id)
  WHERE kind = 'cloud' AND status = 'active';

CREATE INDEX devices_member_ix ON devices (org_id, member_id) WHERE status = 'active';

CREATE TABLE delegations (
  org_id             uuid NOT NULL REFERENCES organizations (id),
  id                 uuid NOT NULL,
  member_id          uuid NOT NULL,
  service_account_id uuid NOT NULL,
  scopes             text[] NOT NULL CHECK (cardinality(scopes) BETWEEN 1 AND 11),
  project_ids        uuid[] NOT NULL CHECK (cardinality(project_ids) BETWEEN 1 AND 100),
  expires_at         timestamptz NOT NULL,
  created_at         timestamptz NOT NULL DEFAULT now(),
  revoked_at         timestamptz,
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, member_id) REFERENCES members (org_id, id),
  FOREIGN KEY (org_id, service_account_id) REFERENCES service_accounts (org_id, id),
  CHECK (expires_at <= created_at + interval '720 hours')
);

CREATE TABLE tokens (
  org_id                     uuid NOT NULL REFERENCES organizations (id),
  id                         uuid NOT NULL,
  kind                       text NOT NULL CHECK (kind IN ('device', 'session', 'runner', 'delegated', 'service', 'connector', 'admin')),
  token_hash                 bytea NOT NULL CHECK (octet_length(token_hash) = 32),
  subject_member_id          uuid,
  subject_service_account_id uuid,
  actor_agent_id             uuid,
  actor_service_account_id   uuid,
  actor_chain                jsonb NOT NULL DEFAULT '[]'::jsonb,   -- RFC 8693 prior actors, ids only
  device_id                  uuid,
  session_id                 uuid,
  delegation_id              uuid,
  scopes                     text[] NOT NULL,
  project_ids                uuid[],                               -- null = every project the subject may see
  created_at                 timestamptz NOT NULL DEFAULT now(),
  expires_at                 timestamptz NOT NULL,
  sliding_days               integer CHECK (sliding_days IS NULL OR sliding_days BETWEEN 1 AND 90),
  last_used_at               timestamptz,
  rotated_from_token_id      uuid,
  successor_token_id         uuid,                                 -- the token that replaced it: rotation or a reissue
                                                                   -- on an idempotent replay (D54)
  family_id                  uuid NOT NULL,                        -- the first token of a rotation chain (its own id
                                                                   -- when not rotated); reuse revokes the family (C-BE-11)
  grace_until                timestamptz,                          -- old token accepted until then after rotation
  revoked_at                 timestamptz,
  revoked_reason             text CHECK (revoked_reason IN ('logout', 'rotated', 'reissued', 'lost_device', 'compromised', 'member_removed', 'admin', 'session_ended', 'expired', 'surface_disabled')),
                                                                   -- reissued: a replay of its issuing call replaced it (D54)
  compromised_from           timestamptz,                          -- start of the usable period named in the annotation
  cnf_jkt                    text,                                 -- DPoP thumbprint, next release
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, subject_member_id) REFERENCES members (org_id, id),
  FOREIGN KEY (org_id, subject_service_account_id) REFERENCES service_accounts (org_id, id),
  FOREIGN KEY (org_id, actor_agent_id) REFERENCES agents (org_id, id),
  FOREIGN KEY (org_id, device_id) REFERENCES devices (org_id, id),
  FOREIGN KEY (org_id, delegation_id) REFERENCES delegations (org_id, id),
  FOREIGN KEY (org_id, successor_token_id) REFERENCES tokens (org_id, id) DEFERRABLE INITIALLY DEFERRED,
  CHECK ((subject_member_id IS NULL) <> (subject_service_account_id IS NULL)),
  CHECK (kind <> 'session' OR (session_id IS NOT NULL AND device_id IS NOT NULL)),
  CHECK (kind <> 'delegated' OR (delegation_id IS NOT NULL AND subject_member_id IS NOT NULL AND actor_service_account_id IS NOT NULL)),
  CHECK (kind NOT IN ('connector', 'admin') OR (device_id IS NOT NULL AND subject_member_id IS NOT NULL)),
  CHECK (('admin' = ANY (scopes)) = (kind = 'admin')),            -- admin only on admin tokens (C-BE-08, ADR 0024)
  CHECK (kind <> 'connector' OR NOT (scopes && ARRAY['import', 'journal:export']::text[])),
  CHECK (expires_at <= created_at + CASE kind WHEN 'session' THEN interval '12 hours'
                                               WHEN 'runner' THEN interval '12 hours'
                                               WHEN 'admin' THEN interval '1 hour'
                                               WHEN 'delegated' THEN interval '720 hours'
                                               WHEN 'connector' THEN interval '720 hours'
                                               WHEN 'device' THEN interval '2160 hours'
                                               ELSE interval '8760 hours' END)
      -- hour intervals: day intervals on timestamptz depend on TimeZone across a daylight-saving change
);
CREATE UNIQUE INDEX tokens_hash_uq ON tokens (token_hash);           -- lookup before the organization is known
CREATE INDEX tokens_device_ix ON tokens (org_id, device_id) WHERE revoked_at IS NULL;
CREATE INDEX tokens_family_ix ON tokens (org_id, family_id) WHERE revoked_at IS NULL;
CREATE INDEX tokens_session_ix ON tokens (org_id, session_id) WHERE revoked_at IS NULL;
CREATE INDEX tokens_member_ix ON tokens (org_id, subject_member_id) WHERE revoked_at IS NULL;

CREATE TABLE device_authorizations (                                -- no RLS: precedes the organization
  id                uuid PRIMARY KEY,
  device_code_hash  bytea NOT NULL UNIQUE CHECK (octet_length(device_code_hash) = 32),
  user_code         text NOT NULL CHECK (user_code ~ '^[BCDFGHJKLMNPQRSTVWXZ]{4}-[BCDFGHJKLMNPQRSTVWXZ]{4}$'),
  client_id         text NOT NULL CHECK (client_id IN ('baton-cli')),
  requested_name    text NOT NULL CHECK (char_length(requested_name) BETWEEN 1 AND 80),
  platform          text NOT NULL CHECK (platform IN ('macos', 'windows', 'linux')),
  os_version        text,
  install_id_hash   bytea CHECK (octet_length(install_id_hash) = 32),   -- SHA-256 of the client's random installation id
  purpose           text NOT NULL DEFAULT 'device' CHECK (purpose IN ('device', 'admin')),  -- admin: `baton login --admin` (ADR 0024)
  organization_slug text CHECK (char_length(organization_slug) <= 63),     -- DeviceCodeRequest.organization
  ip_country        text CHECK (char_length(ip_country) = 2),
  ip_network        text CHECK (char_length(ip_network) <= 64),           -- the requester's /24 or /48, or ASN, shown
                                                                         -- next to the approver's network (TM-04)
  approved_name     text CHECK (char_length(approved_name) BETWEEN 1 AND 80),  -- the name the approver gave
  status            text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'denied', 'expired', 'consumed')),
  failed_approvals  smallint NOT NULL DEFAULT 0 CHECK (failed_approvals BETWEEN 0 AND 5),
  poll_interval_s   smallint NOT NULL DEFAULT 5,
  last_polled_at    timestamptz,
  approved_org_id   uuid,
  approved_member_id uuid,
  device_id         uuid,
  created_at        timestamptz NOT NULL DEFAULT now(),
  expires_at        timestamptz NOT NULL,
  CHECK (expires_at <= created_at + interval '10 minutes')
);
CREATE UNIQUE INDEX device_authorizations_user_code_uq ON device_authorizations (user_code) WHERE status = 'pending';
CREATE INDEX device_authorizations_expiry_ix ON device_authorizations (expires_at) WHERE status = 'pending';
-- at most 1,000 pending rows, enforced in the insert; no list query; hourly cleanup (C-DB-12)

CREATE TABLE console_login_attempts (                               -- no RLS: precedes the organization
  state_hash      bytea PRIMARY KEY CHECK (octet_length(state_hash) = 32),   -- SHA-256 of the OIDC state
  nonce           text NOT NULL CHECK (char_length(nonce) BETWEEN 22 AND 128),
  code_verifier   text NOT NULL CHECK (char_length(code_verifier) BETWEEN 43 AND 128),   -- PKCE (RFC 7636)
  return_to       text CHECK (char_length(return_to) <= 2000 AND return_to ~ '^/([^/\\]|$)'),  -- a console path only (C-BE-03)
  max_age_seconds integer CHECK (max_age_seconds BETWEEN 0 AND 3600),   -- set for a step-up sign-in (C-BE-08)
  created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX console_login_attempts_age_ix ON console_login_attempts (created_at);
-- rows live 10 minutes; /auth/callback takes its row with DELETE … RETURNING (single use); at most 1,000 rows,
-- enforced in the insert; hourly cleanup

CREATE TABLE console_sessions (
  org_id           uuid NOT NULL REFERENCES organizations (id),
  id               uuid NOT NULL,
  session_hash     bytea NOT NULL CHECK (octet_length(session_hash) = 32),
  csrf_hash        bytea NOT NULL CHECK (octet_length(csrf_hash) = 32),
  member_id        uuid NOT NULL,
  baton_session_id uuid NOT NULL,                 -- the execution session with agent 'direct', device web console
  created_at       timestamptz NOT NULL DEFAULT now(),
  last_seen_at     timestamptz NOT NULL DEFAULT now(),
  expires_at       timestamptz NOT NULL,          -- 12 hours absolute
  idle_expires_at  timestamptz NOT NULL,          -- 8 hours idle
  auth_time        timestamptz NOT NULL,          -- the ID token's auth_time; renewed by a fresh sign-in (step-up);
                                                  -- privileged operations need it under 15 minutes old (C-BE-08)
  ended_at         timestamptz,
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, member_id) REFERENCES members (org_id, id)
);
CREATE UNIQUE INDEX console_sessions_hash_uq ON console_sessions (session_hash);

CREATE TABLE texts (                         -- every free text, as a salted commitment (ADR 0016)
  org_id           uuid NOT NULL REFERENCES organizations (id),
  id               uuid NOT NULL,
  field            text NOT NULL CHECK (field ~ '^[a-z_]{2,40}$'),       -- reason, note, comment, body, ...
  author_member_id uuid,
  body             text CHECK (body IS NULL OR char_length(body) <= 200000),
  salt             bytea CHECK (salt IS NULL OR octet_length(salt) = 16),
  commitment       bytea NOT NULL CHECK (octet_length(commitment) = 32),  -- SHA-256(salt || utf8(body))
  redactions       smallint NOT NULL DEFAULT 0,                          -- secrets redacted on write or import
  created_at       timestamptz NOT NULL DEFAULT now(),
  erased_at        timestamptz,
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, author_member_id) REFERENCES members (org_id, id),
  CHECK ((erased_at IS NULL) = (body IS NOT NULL AND salt IS NOT NULL))
);
CREATE INDEX texts_author_ix ON texts (org_id, author_member_id) WHERE erased_at IS NULL;
-- trigger texts_immutable: BEFORE UPDATE rejects any change except (body, salt) → NULL with erased_at set;
-- the commitment, field, author and created_at never change.
"""

TENANT_TABLES = (
    "teams",
    "members",
    "team_members",
    "invitations",
    "service_accounts",
    "agents",
    "runner_environments",
    "runner_member_subjects",
    "runner_token_uses",
    "devices",
    "connector_revocations",
    "delegations",
    "tokens",
    "console_sessions",
    "texts",
)
# Rows that exist before an organization is known: no tenant policy, a cap on inserts, short lives.
PRE_ORGANIZATION_TABLES = ("device_authorizations", "console_login_attempts")

REFERENCES = r"""
-- The reason of a legal hold is a text of the organization itself.
ALTER TABLE baton.organizations ADD CONSTRAINT organizations_legal_hold_reason_text_id_fk
  FOREIGN KEY (id, legal_hold_reason_text_id) REFERENCES baton.texts (org_id, id);
-- A device authorization learns its organization only when it is approved.
ALTER TABLE baton.device_authorizations ADD CONSTRAINT device_authorizations_approved_org_id_fk
  FOREIGN KEY (approved_org_id) REFERENCES baton.organizations (id);
ALTER TABLE baton.device_authorizations ADD CONSTRAINT device_authorizations_approved_member_id_fk
  FOREIGN KEY (approved_org_id, approved_member_id) REFERENCES baton.members (org_id, id);
ALTER TABLE baton.device_authorizations ADD CONSTRAINT device_authorizations_device_id_fk
  FOREIGN KEY (approved_org_id, device_id) REFERENCES baton.devices (org_id, id);
"""

TRIGGERS = r"""
-- A text changes only by erasure: body and salt to null, erased_at set; the commitment and the rest never change.
CREATE FUNCTION baton.texts_immutable() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
BEGIN
  IF NEW.org_id IS DISTINCT FROM OLD.org_id OR NEW.id IS DISTINCT FROM OLD.id OR NEW.field IS DISTINCT FROM OLD.field
     OR NEW.author_member_id IS DISTINCT FROM OLD.author_member_id OR NEW.commitment IS DISTINCT FROM OLD.commitment
     OR NEW.created_at IS DISTINCT FROM OLD.created_at OR NEW.redactions IS DISTINCT FROM OLD.redactions
     OR NOT (OLD.erased_at IS NULL AND NEW.erased_at IS NOT NULL AND NEW.body IS NULL AND NEW.salt IS NULL) THEN
    RAISE EXCEPTION 'a text changes only by erasure' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION baton.texts_immutable() FROM PUBLIC;
CREATE TRIGGER texts_immutable BEFORE UPDATE ON baton.texts FOR EACH ROW EXECUTE FUNCTION baton.texts_immutable();

-- Device authorizations are created before anyone signs in: at most 1,000 may be pending at once. The advisory lock
-- makes concurrent inserts count one after another, so they cannot pass the cap together.
CREATE FUNCTION baton.device_authorizations_cap() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('baton:device-authorizations', 0));
  IF (SELECT count(*) FROM baton.device_authorizations d
       WHERE d.status = 'pending' AND d.expires_at > now()) >= 1000 THEN
    RAISE EXCEPTION 'too many pending device authorizations' USING ERRCODE = 'program_limit_exceeded';
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION baton.device_authorizations_cap() FROM PUBLIC;
CREATE TRIGGER device_authorizations_cap BEFORE INSERT ON baton.device_authorizations
  FOR EACH ROW EXECUTE FUNCTION baton.device_authorizations_cap();

-- Console sign-in attempts live 10 minutes: at most 1,000 at once, counted the same way.
CREATE FUNCTION baton.console_login_attempts_cap() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('baton:console-login-attempts', 0));
  IF (SELECT count(*) FROM baton.console_login_attempts a
       WHERE a.created_at > now() - interval '10 minutes') >= 1000 THEN
    RAISE EXCEPTION 'too many console sign-in attempts in progress' USING ERRCODE = 'program_limit_exceeded';
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION baton.console_login_attempts_cap() FROM PUBLIC;
CREATE TRIGGER console_login_attempts_cap BEFORE INSERT ON baton.console_login_attempts
  FOR EACH ROW EXECUTE FUNCTION baton.console_login_attempts_cap();
"""

LOOKUPS = r"""
-- Owned by baton_resolver, which reads through its resolver_read policies only: these run before the caller's
-- organization is known, so the tenant policy would hide every row. Each returns the minimum.
SET LOCAL ROLE baton_resolver;

CREATE FUNCTION baton.baton_resolve_token(p_hash bytea)
  RETURNS TABLE (org_id uuid, token_id uuid, kind text, expires_at timestamptz, revoked_at timestamptz,
                 grace_until timestamptz)
  LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
  SELECT t.org_id, t.id, t.kind, t.expires_at, t.revoked_at, t.grace_until
    FROM baton.tokens t
   WHERE octet_length(p_hash) = 32 AND t.token_hash = p_hash
$$;

CREATE FUNCTION baton.baton_resolve_console_session(p_hash bytea)
  RETURNS TABLE (org_id uuid, console_session_id uuid, member_id uuid, expires_at timestamptz,
                 idle_expires_at timestamptz, ended_at timestamptz)
  LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
  SELECT s.org_id, s.id, s.member_id, s.expires_at, s.idle_expires_at, s.ended_at
    FROM baton.console_sessions s
   WHERE octet_length(p_hash) = 32 AND s.session_hash = p_hash
$$;

CREATE FUNCTION baton.baton_organization_by_slug(p_slug text) RETURNS uuid
  LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
  SELECT o.id FROM baton.organizations o WHERE o.slug = p_slug
$$;

-- Daily jobs (retention, checkpoints) and data migrations run once per organization.
CREATE FUNCTION baton.baton_organizations() RETURNS SETOF uuid
  LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path = pg_catalog, baton, pg_temp AS $$
  SELECT o.id FROM baton.organizations o ORDER BY o.id
$$;

REVOKE ALL ON FUNCTION baton.baton_resolve_token(bytea), baton.baton_resolve_console_session(bytea),
  baton.baton_organization_by_slug(text), baton.baton_organizations() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_resolve_token(bytea), baton.baton_resolve_console_session(bytea),
  baton.baton_organization_by_slug(text), baton.baton_organizations() TO baton_app;
GRANT EXECUTE ON FUNCTION baton.baton_organizations() TO baton_owner;

RESET ROLE;
"""


def upgrade() -> None:
    execute(TABLES)
    execute(
        tenant_tables(["organizations"], key="id")
        + tenant_tables(TENANT_TABLES)
        + app_grants(["organizations", *PRE_ORGANIZATION_TABLES, *(t for t in TENANT_TABLES if t != "texts")])
        # texts: insert, and update only for erasure (texts_immutable checks the rest)
        + app_grants(["texts"], "SELECT, INSERT")
        + "GRANT UPDATE (body, salt, erased_at) ON baton.texts TO baton_app;\n"
        + lookup_policies("baton_resolver", "resolver_read", ["organizations", "tokens", "console_sessions"])
        + foreign_keys("invitations", [("member_id", "members")])
        + foreign_keys("runner_environments", [("created_by_member_id", "members")])
        + foreign_keys("devices", [("revoked_reason_text_id", "texts")])
        + foreign_keys(
            "tokens",
            [
                ("actor_service_account_id", "service_accounts"),
                ("rotated_from_token_id", "tokens"),
                ("family_id", "tokens"),
            ],
        )
        + REFERENCES
    )
    execute(TRIGGERS)
    execute(LOOKUPS)


def downgrade() -> None:
    forward_only()
