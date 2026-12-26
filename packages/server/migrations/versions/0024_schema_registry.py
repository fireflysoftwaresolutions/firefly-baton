# ruff: noqa: E501
# The DDL is the text of docs/architecture/data-model.md, "Schema registry and item types", kept line for line.
"""The schema registry and item types (ADR 0033): versioned documents, immutable once published.

Phase: expand; nothing to contract. ``schema_documents`` holds one row per published version, in either namespace
(``baton`` for the release's built-in documents, loaded at start; ``org`` for the organization's). A version is
never updated or deleted: ``schema_documents_immutable`` lets only a withdrawal through, once, and only with the
fixed version named (D82). ``item_types`` holds the organization's work item types with their current template;
a built-in type never changes its prefix (``item_types_prefix_fixed``), so the ids already issued keep naming it.

The references a document holds are foreign keys: its project (a project playbook), its publisher, the texts of its
reasons, and the version that fixed it.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-21
"""

from baton_ddl import app_grants, execute, forward_only, tenant_tables

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None

TABLES = r"""
CREATE TABLE baton.schema_documents (            -- R48.3: one row per published version; immutable (ADR 0033)
  org_id          uuid NOT NULL REFERENCES baton.organizations (id),
  ref             text NOT NULL CHECK (ref ~ '^(baton|org):[a-z-]+/[a-z][a-z0-9_-]{0,62}@[1-9][0-9]{0,8}$'),
  namespace       text NOT NULL CHECK (namespace IN ('baton', 'org')),
  kind            text NOT NULL CHECK (kind IN ('meta', 'item-type', 'playbook', 'result-kind', 'check-kind', 'evidence-kind',
                    'capability', 'handoff-package', 'briefing', 'journal-payload', 'live-event', 'webhook', 'mcp-tool', 'hook-event')),
  name            text NOT NULL CHECK (name ~ '^[a-z][a-z0-9_-]{0,62}$'),
  version         integer NOT NULL CHECK (version >= 1),
  project_id      uuid,                          -- a project playbook (R45.5)
  title           text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
  meta_ref        text,                          -- null for meta-schemas and payload schemas
  document        jsonb NOT NULL CHECK (pg_column_size(document) <= 65536),
  digest          bytea NOT NULL CHECK (octet_length(digest) = 32),   -- SHA-256 of RFC 8785 JCS(document)
  published_at    timestamptz NOT NULL DEFAULT now(),
  published_by_member_id uuid,                   -- null for the baton namespace
  reason_text_id  uuid,
  withdrawn_at    timestamptz,
  withdrawn_by_ref text,                         -- the fixed version (D82)
  withdraw_reason_text_id uuid,
  PRIMARY KEY (org_id, ref),
  FOREIGN KEY (org_id, project_id) REFERENCES baton.projects (org_id, id),
  FOREIGN KEY (org_id, withdrawn_by_ref) REFERENCES baton.schema_documents (org_id, ref),
  FOREIGN KEY (org_id, published_by_member_id) REFERENCES baton.members (org_id, id),
  FOREIGN KEY (org_id, reason_text_id) REFERENCES baton.texts (org_id, id),
  FOREIGN KEY (org_id, withdraw_reason_text_id) REFERENCES baton.texts (org_id, id),
  UNIQUE (org_id, namespace, kind, name, version),
  CHECK (ref = namespace || ':' || kind || '/' || name || '@' || version),
  CHECK ((withdrawn_at IS NULL) = (withdrawn_by_ref IS NULL)),
  CHECK (withdrawn_by_ref IS NULL OR withdrawn_by_ref <> ref),
  CHECK (namespace = 'org' OR (project_id IS NULL AND published_by_member_id IS NULL)),
  CHECK (project_id IS NULL OR kind = 'playbook')
);
CREATE INDEX schema_documents_latest_ix ON baton.schema_documents (org_id, kind, namespace, name, version DESC) WHERE withdrawn_at IS NULL;
CREATE INDEX schema_documents_project_ix ON baton.schema_documents (org_id, project_id) WHERE project_id IS NOT NULL;

CREATE TABLE baton.item_types (                  -- R41.1
  org_id        uuid NOT NULL REFERENCES baton.organizations (id),
  key           text NOT NULL CHECK (key ~ '^[a-z][a-z0-9-]{0,39}$'),
  name          text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
  prefix        text NOT NULL CHECK (prefix ~ '^[A-Z]{1,3}$' AND prefix NOT IN ('P', 'L', 'D', 'E', 'M', 'R', 'AC', 'EC', 'UC', 'OQ', 'NFR', 'PO')),
  built_in      boolean NOT NULL,
  hidden        boolean NOT NULL DEFAULT false,
  template_ref  text NOT NULL,                   -- the current template version
  created_at    timestamptz NOT NULL DEFAULT now(),
  version       integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  PRIMARY KEY (org_id, key),
  FOREIGN KEY (org_id, template_ref) REFERENCES baton.schema_documents (org_id, ref)
);
CREATE UNIQUE INDEX item_types_prefix_uq ON baton.item_types (org_id, prefix);
"""

GUARDS = r"""
-- A published version never changes: an update may only withdraw it, once, naming the fixed version and the reason;
-- the version columns that history stamps (sys_from_txn, sys_from_at) may follow. No role deletes a version.
CREATE FUNCTION baton.schema_documents_immutable() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
DECLARE
  kept CONSTANT text[] := ARRAY['withdrawn_at', 'withdrawn_by_ref', 'withdraw_reason_text_id', 'sys_from_txn', 'sys_from_at'];
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'a published schema version is never deleted' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF (to_jsonb(NEW) - kept) IS DISTINCT FROM (to_jsonb(OLD) - kept) THEN
    RAISE EXCEPTION 'schema version % is immutable: publish a new version', OLD.ref USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF OLD.withdrawn_at IS NOT NULL
     AND (NEW.withdrawn_at, NEW.withdrawn_by_ref, NEW.withdraw_reason_text_id)
         IS DISTINCT FROM (OLD.withdrawn_at, OLD.withdrawn_by_ref, OLD.withdraw_reason_text_id) THEN
    RAISE EXCEPTION 'schema version % is withdrawn already', OLD.ref USING ERRCODE = 'object_not_in_prerequisite_state';
  END IF;
  RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END $$;
REVOKE ALL ON FUNCTION baton.schema_documents_immutable() FROM PUBLIC;
CREATE TRIGGER schema_documents_immutable BEFORE UPDATE OR DELETE ON baton.schema_documents
  FOR EACH ROW EXECUTE FUNCTION baton.schema_documents_immutable();
CREATE TRIGGER schema_documents_no_truncate BEFORE TRUNCATE ON baton.schema_documents
  FOR EACH STATEMENT EXECUTE FUNCTION baton.baton_reject_truncate();

-- The ids of a built-in type's items carry its prefix: renaming or hiding the type keeps it.
CREATE FUNCTION baton.item_types_prefix_fixed() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
BEGIN
  IF OLD.built_in AND NEW.prefix IS DISTINCT FROM OLD.prefix THEN
    RAISE EXCEPTION 'built-in type % keeps its prefix %', OLD.key, OLD.prefix USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.built_in IS DISTINCT FROM OLD.built_in OR NEW.key IS DISTINCT FROM OLD.key THEN
    RAISE EXCEPTION 'a type keeps its key and its built-in mark' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION baton.item_types_prefix_fixed() FROM PUBLIC;
CREATE TRIGGER item_types_prefix_fixed BEFORE UPDATE ON baton.item_types
  FOR EACH ROW EXECUTE FUNCTION baton.item_types_prefix_fixed();
"""


def upgrade() -> None:
    execute(
        TABLES
        + tenant_tables(["schema_documents", "item_types"])
        + app_grants(["schema_documents", "item_types"], "SELECT, INSERT, UPDATE")
    )
    execute(GUARDS)


def downgrade() -> None:
    forward_only()
