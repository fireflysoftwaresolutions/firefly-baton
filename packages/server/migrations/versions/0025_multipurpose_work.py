# ruff: noqa: E501
# The DDL is the text of docs/architecture/data-model.md (revision three: Portfolio, Coordination, Ledger, Execution,
# Work, "Multipurpose work", "Playbook runs and checkpoints", "Findings and citations"), kept line for line.
"""Multipurpose work: sources of every kind, document parts and datasets, the connector lease, findings, citations,
checkpoints, playbook runs, capabilities and the registry references of items, results and checks (ADR 0031 to
ADR 0040, ADR 0042 item 11, ADR 0043 decision 7).

Phase: expand. New tables, nullable or defaulted columns, and wider checks only, so the running version keeps
working. Every check or foreign key on an existing table is added ``NOT VALID`` (new rows are checked at once, with
a brief lock and no scan) and validated after the commit (``VALIDATIONS``, env.py), and every index on an existing
table is built concurrently (``CONCURRENT_INDEXES``).

``document_aliases`` and ``corpus_entries`` answer the whole attribution of who reported or added them, so they store
it whole (data-model.md, Conventions, "Attribution columns"), under the ``reported_by_`` and ``added_by_`` prefixes.

``invitations.invited_by`` is null only for the bootstrap admin binding (issuer and subject, no email, role admin),
which ``baton-server bootstrap`` inserts before any member exists.

Contract, in the release after the registry has seeded every organization and the backfill revision has run:
``results.kind_ref``, ``checks.kind_ref``, ``checks.independent`` and ``work_items.template_ref`` become ``NOT NULL``;
``work_items.type`` gains its foreign key to ``item_types``; ``claims_enforcement_ck`` is validated once the claims
on documents and datasets written before this revision are marked advisory.

``claims_connector_ck`` carries no ``carried_by_handoff_id IS NULL`` clause (ADR 0042 item 11): a chat or Cowork
session hands off its non-file claims like any other. A connector claim names its session whatever its state, and a
granted one has its own lease end (``claims_connector_lease_ck``), as the other lease classes check theirs.
``claims.ended_reason`` takes ``session_stale``: a connector session's waiting claim withdrawn when the session
went stale (R7.3). The claims on documents move to ``claims_docs_ix``, which covers parts too, and the old
``claims_doc_ix`` is dropped once it is built.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-21
"""

from baton_ddl import ConcurrentIndex, Validation, app_grants, execute, forward_only, tenant_tables

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

_checks: list[Validation] = []


def check(table: str, name: str, expression: str, *, validate: bool = True) -> str:
    """``ADD CONSTRAINT … CHECK … NOT VALID``, validated after the commit unless ``validate`` is false."""
    if validate:
        _checks.append(Validation(table, name))
    return f"ALTER TABLE baton.{table} ADD CONSTRAINT {name} CHECK ({expression}) NOT VALID;\n"


def reference(table: str, name: str, columns: str, target: str, target_columns: str = "(org_id, id)") -> str:
    """A foreign key added ``NOT VALID`` and validated after the commit."""
    _checks.append(Validation(table, name))
    return (
        f"ALTER TABLE baton.{table} ADD CONSTRAINT {name} FOREIGN KEY {columns} "
        f"REFERENCES baton.{target} {target_columns} NOT VALID;\n"
    )


PROVIDERS = (
    "('git', 'sharepoint', 'onedrive', 'google_drive', 'confluence', 'notion', 'web', 'local', 's3', 'gcs', "
    "'azure_blob', 'postgresql', 'bigquery', 'snowflake', 'file', 'other')"
)

PORTFOLIO = (
    "ALTER TABLE baton.sources DROP CONSTRAINT sources_kind_check;\n"
    + check("sources", "sources_kind_check", "kind IN ('git', 'documents', 'folder', 'dataset', 'corpus', 'uri')")
    + """
ALTER TABLE baton.sources
  ADD COLUMN provider       text NOT NULL DEFAULT 'other',
  ADD COLUMN path_case      text NOT NULL DEFAULT 'sensitive',
  ADD COLUMN base_uri       text,            -- folder: the library it syncs (D75)
  ADD COLUMN base_source_id uuid,            -- folder: the documents source of base_uri, when registered
  ADD COLUMN corpus_version integer;         -- corpus: current version (R42.4)
"""
    + check("sources", "sources_provider_check", f"provider IN {PROVIDERS}")
    + check("sources", "sources_path_case_check", "path_case IN ('sensitive', 'insensitive')")
    + check("sources", "sources_base_uri_check", "char_length(base_uri) BETWEEN 3 AND 2048")
    + check("sources", "sources_corpus_version_check", "corpus_version >= 1")
    + check("sources", "sources_corpus_ck", "(kind = 'corpus') = (corpus_version IS NOT NULL)")
    + check("sources", "sources_base_uri_ck", "base_uri IS NULL OR kind = 'folder'")
    + check("sources", "sources_no_userinfo_ck", "normalized_url !~ '^[a-z][a-z0-9+.-]*://[^/@]*@'")
    + reference("sources", "sources_base_source_id_fk", "(org_id, base_source_id)", "sources")
    + r"""
CREATE TABLE baton.document_aliases (            -- a URI and a provider id that name one document of a source
  org_id        uuid NOT NULL,
  id            uuid NOT NULL,                 -- dal_ at the edge
  source_id     uuid NOT NULL,
  uri_key       text NOT NULL COLLATE "C" CHECK (char_length(uri_key) BETWEEN 3 AND 2048),   -- normalized, path casefolded when path_case is insensitive
  provider_id   text NOT NULL CHECK (provider_id ~ '^(sharepoint|onedrive|gdrive|confluence|notion):\S{1,255}\S{0,45}$'),
  reported_by_member_id uuid NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  reported_by_agent_id uuid,
  reported_by_device_id uuid,
  reported_by_device_label text CONSTRAINT document_aliases_reported_by_device_label_ck CHECK (reported_by_device_label IN ('web_console', 'connector', 'cloud', 'runner')),
  reported_by_session_id uuid,
  reported_by_lane_id uuid,
  reported_by_service_account_id uuid,
  reported_by_on_behalf_member_id uuid,
  reported_by_trust text CONSTRAINT document_aliases_reported_by_trust_ck CHECK (reported_by_trust IN ('system', 'device_hook', 'git_hook', 'device_cli', 'console', 'mcp_device', 'mcp_connector', 'cloud_runner', 'cloud_reported', 'service', 'replayed', 'imported')),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, source_id) REFERENCES baton.sources (org_id, id),
  FOREIGN KEY (org_id, reported_by_member_id) REFERENCES baton.members (org_id, id)
);
CREATE UNIQUE INDEX document_aliases_uri_uq ON baton.document_aliases (org_id, source_id, uri_key);       -- one id per URI: a contradiction is 409 alias-conflict
CREATE INDEX document_aliases_provider_ix ON baton.document_aliases (org_id, source_id, provider_id);

CREATE TABLE baton.corpus_entries (              -- R42.4: a versioned list; an entry is never deleted, only ended
  org_id             uuid NOT NULL,
  id                 uuid NOT NULL,            -- cpe_ at the edge
  source_id          uuid NOT NULL,            -- a source of kind corpus
  uri                text CHECK (char_length(uri) BETWEEN 3 AND 2048),
  result_id          uuid,                     -- a document version
  title              text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 300),
  client_retrieved_at timestamptz NOT NULL,    -- information only (R50.1)
  added_in_version   integer NOT NULL CHECK (added_in_version >= 1),
  removed_in_version integer CHECK (removed_in_version > added_in_version),
  added_by_member_id uuid NOT NULL,
  added_at           timestamptz NOT NULL DEFAULT now(),
  added_by_agent_id uuid,
  added_by_device_id uuid,
  added_by_device_label text CONSTRAINT corpus_entries_added_by_device_label_ck CHECK (added_by_device_label IN ('web_console', 'connector', 'cloud', 'runner')),
  added_by_session_id uuid,
  added_by_lane_id uuid,
  added_by_service_account_id uuid,
  added_by_on_behalf_member_id uuid,
  added_by_trust text CONSTRAINT corpus_entries_added_by_trust_ck CHECK (added_by_trust IN ('system', 'device_hook', 'git_hook', 'device_cli', 'console', 'mcp_device', 'mcp_connector', 'cloud_runner', 'cloud_reported', 'service', 'replayed', 'imported')),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, source_id) REFERENCES baton.sources (org_id, id),
  FOREIGN KEY (org_id, result_id) REFERENCES baton.results (org_id, id),
  FOREIGN KEY (org_id, added_by_member_id) REFERENCES baton.members (org_id, id),
  CHECK ((uri IS NULL) <> (result_id IS NULL))
);
CREATE INDEX corpus_entries_version_ix ON baton.corpus_entries (org_id, source_id, added_in_version, id);
CREATE INDEX corpus_entries_list_ix ON baton.corpus_entries (org_id, source_id, added_at, id);   -- listCorpusEntries' order
-- entries of version v: added_in_version <= v AND (removed_in_version IS NULL OR removed_in_version > v)
"""
)

IDENTITY = (
    # the bootstrap admin binding names no inviter: baton-server bootstrap inserts it before any member exists
    "ALTER TABLE baton.invitations ALTER COLUMN invited_by DROP NOT NULL;\n"
    + check(
        "invitations",
        "invitations_inviter_ck",
        "invited_by IS NOT NULL OR (oidc_subject IS NOT NULL AND email IS NULL AND org_role = 'admin')",
    )
    + "ALTER TABLE baton.agents ADD COLUMN surfaces text[] NOT NULL DEFAULT '{}';\n"
    + check("agents", "agents_surfaces_check", "cardinality(surfaces) <= 20")
    + r"""
CREATE TABLE baton.agent_capabilities (          -- R46.1; capability keys are registry documents of kind capability
  org_id         uuid NOT NULL,
  agent_id       uuid NOT NULL,
  capability     text NOT NULL CHECK (capability ~ '^[a-z][a-z0-9_]{0,39}$'),
  PRIMARY KEY (org_id, agent_id, capability),
  FOREIGN KEY (org_id, agent_id) REFERENCES baton.agents (org_id, id) ON DELETE CASCADE
);
CREATE INDEX agent_capabilities_route_ix ON baton.agent_capabilities (org_id, capability, agent_id);    -- routing (R45.2)

CREATE TABLE baton.watch_client_events (         -- baton watch idempotency by device and client_seq (ADR 0039)
  org_id      uuid NOT NULL,
  device_id   uuid NOT NULL,
  client_seq  bigint NOT NULL CHECK (client_seq >= 1),
  received_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, device_id, client_seq),
  FOREIGN KEY (org_id, device_id) REFERENCES baton.devices (org_id, id)
);
CREATE INDEX watch_client_events_age_ix ON baton.watch_client_events (received_at);   -- 30-day cleanup
"""
)

PART_SCHEMES = (
    "('heading', 'content_control', 'bookmark', 'sheet', 'range', 'named_range', 'slide', 'page', 'block', "
    "'text_quote')"
)
ENDED_REASONS = (
    "('released', 'session_end', 'session_stale', 'lease', 'max_hold', 'handoff_window', 'wait_time', 'withdrawn', "
    "'broken', 'transferred', 'returned', 'denied', 'queue_full', 'member_removed', 'device_lost', 'token_revoked', "
    "'item_closed')"
)

COORDINATION = (
    "ALTER TABLE baton.claims DROP CONSTRAINT claims_kind_check, DROP CONSTRAINT claims_lease_class_check,\n"
    "  DROP CONSTRAINT claims_ended_reason_check;\n"
    + check(
        "claims", "claims_kind_check", "kind IN ('path', 'doc', 'doc_part', 'dataset', 'named', 'item', 'activity')"
    )
    + check("claims", "claims_lease_class_check", "lease_class IN ('session', 'member', 'parked', 'connector')")
    + check("claims", "claims_ended_reason_check", f"ended_reason IN {ENDED_REASONS}")
    + """
ALTER TABLE baton.claims
  ADD COLUMN enforcement       text NOT NULL DEFAULT 'enforced',   -- D90
  ADD COLUMN part_scheme       text,                               -- kind 'doc_part' (claims.md)
  ADD COLUMN part_value        text,                               -- canonical part value
  ADD COLUMN part_label        text,
  ADD COLUMN dataset_namespace text,                               -- kind 'dataset'
  ADD COLUMN dataset_name      text COLLATE "C",
  ADD COLUMN partition         jsonb;                              -- [[key, value], …] sorted by key
"""
    + check("claims", "claims_enforcement_check", "enforcement IN ('enforced', 'advisory')")
    + check("claims", "claims_part_scheme_check", f"part_scheme IN {PART_SCHEMES}")
    + check("claims", "claims_part_value_check", "char_length(part_value) BETWEEN 1 AND 600")
    + check("claims", "claims_part_label_check", "char_length(part_label) <= 200")
    + check("claims", "claims_dataset_namespace_check", "char_length(dataset_namespace) BETWEEN 1 AND 300")
    + check("claims", "claims_dataset_name_check", "char_length(dataset_name) BETWEEN 1 AND 1000")
    + check("claims", "claims_partition_check", "partition IS NULL OR jsonb_typeof(partition) = 'array'")
    + check(
        "claims",
        "claims_doc_part_ck",
        "kind <> 'doc_part' OR (doc_uri IS NOT NULL AND part_scheme IS NOT NULL AND part_value IS NOT NULL)",
    )
    + check("claims", "claims_part_kind_ck", "(part_scheme IS NULL) = (kind <> 'doc_part')")
    + check(
        "claims",
        "claims_dataset_ck",
        "kind <> 'dataset' OR (dataset_namespace IS NOT NULL AND dataset_name IS NOT NULL)",
    )
    + check(
        "claims",
        "claims_connector_ck",
        "lease_class <> 'connector' OR (holder_session_id IS NOT NULL AND kind <> 'item')",
    )
    + check(
        "claims",
        "claims_connector_lease_ck",
        "state <> 'granted' OR lease_class <> 'connector' OR lease_end IS NOT NULL",
    )
    + check(
        "claims",
        "claims_enforcement_ck",
        "enforcement = 'advisory' OR kind NOT IN ('doc', 'doc_part', 'dataset')",
        validate=False,
    )
)

RESULT_KIND_KEY = "^[a-z][a-z0-9_]{0,39}$"

LEDGER = (
    "ALTER TABLE baton.results DROP CONSTRAINT results_kind_check;\n"
    + check("results", "results_kind_check", f"kind ~ '{RESULT_KIND_KEY}'")
    + "ALTER TABLE baton.results ADD COLUMN kind_ref text;   -- the registry version its details follow\n"
    + reference("results", "results_kind_ref_fk", "(org_id, kind_ref)", "schema_documents", "(org_id, ref)")
    + """
ALTER TABLE baton.checks
  ADD COLUMN kind        text NOT NULL DEFAULT 'tests',   -- check kind key (R44.3)
  ADD COLUMN kind_ref    text,
  ADD COLUMN evidence    jsonb NOT NULL DEFAULT '{}'::jsonb,   -- validated by kind_ref; no contents
  ADD COLUMN independent boolean;                           -- runner is not the producing member and session (ADR 0032)
"""
    + check("checks", "checks_kind_check", f"kind ~ '{RESULT_KIND_KEY}'")
    + check("checks", "checks_evidence_check", "pg_column_size(evidence) <= 32768")
    + reference("checks", "checks_kind_ref_fk", "(org_id, kind_ref)", "schema_documents", "(org_id, ref)")
    + """
ALTER TABLE baton.approvals ADD COLUMN evidence_result_ids uuid[] NOT NULL DEFAULT '{}';
   -- a run step that requires no check: the results it produced (D124)
"""
    + check(
        "approvals",
        "approvals_one_evidence_kind_ck",
        "cardinality(evidence_check_ids) = 0 OR cardinality(evidence_result_ids) = 0",
    )
    + r"""
CREATE TABLE baton.findings (                    -- R44.1; the result row (kind finding) holds attribution and state
  org_id            uuid NOT NULL,
  result_id         uuid NOT NULL,
  statement_text_id uuid NOT NULL,             -- up to 2,000 characters, erasable
  confidence        text CHECK (confidence IN ('low', 'medium', 'high')),
  topic             text CHECK (topic ~ '^(question|topic):.{1,159}$'),
  project_id        uuid,
  PRIMARY KEY (org_id, result_id),
  FOREIGN KEY (org_id, result_id) REFERENCES baton.results (org_id, id),
  FOREIGN KEY (org_id, project_id) REFERENCES baton.projects (org_id, id),
  FOREIGN KEY (org_id, statement_text_id) REFERENCES baton.texts (org_id, id)
);
CREATE INDEX findings_topic_ix ON baton.findings (org_id, project_id, topic) WHERE topic IS NOT NULL;

CREATE TABLE baton.citations (                   -- R44.1, ADR 0032; ordinal is the order given
  org_id              uuid NOT NULL,
  id                  uuid NOT NULL,           -- cit_ at the edge
  finding_result_id   uuid NOT NULL,
  ordinal             smallint NOT NULL CHECK (ordinal BETWEEN 1 AND 50),
  target_uri          text CHECK (char_length(target_uri) BETWEEN 3 AND 2048),
  target_key          text COLLATE "C" NOT NULL,   -- normalized URI, 'doi:<doi>' or 'result:<uuid>': the trace up from a source (R44.6)
  doi                 text CHECK (doi ~ '^10\.[0-9]{4,9}/\S{1,255}\S{0,45}$'),
  target_result_id    uuid,
  part                jsonb,                   -- a PartSelector of the cited document
  client_retrieved_at timestamptz NOT NULL,    -- information only (D87, R50.1)
  etag                text CHECK (char_length(etag) <= 300),
  last_modified       text CHECK (char_length(last_modified) <= 100),
  exact_text_id       uuid,                    -- the quote (at most 500 characters), erasable (D89); null with store_quotes off
  prefix_text_id      uuid,
  suffix_text_id      uuid,
  quote_sha256        bytea NOT NULL CHECK (octet_length(quote_sha256) = 32),   -- server-computed, quote-normalization-v1
  archive_url         text CHECK (char_length(archive_url) <= 2048),
  client_archive_at   timestamptz,
  latest_outcome      text CHECK (latest_outcome IN ('unchanged', 'changed', 'gone', 'unreachable')),
  latest_check_id     uuid,
  latest_checked_at   timestamptz,
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, finding_result_id) REFERENCES baton.findings (org_id, result_id),
  FOREIGN KEY (org_id, target_result_id) REFERENCES baton.results (org_id, id),
  FOREIGN KEY (org_id, latest_check_id) REFERENCES baton.checks (org_id, id),
  FOREIGN KEY (org_id, exact_text_id) REFERENCES baton.texts (org_id, id),
  FOREIGN KEY (org_id, prefix_text_id) REFERENCES baton.texts (org_id, id),
  FOREIGN KEY (org_id, suffix_text_id) REFERENCES baton.texts (org_id, id),
  UNIQUE (org_id, finding_result_id, ordinal),
  CHECK (num_nonnulls(target_uri, doi, target_result_id) = 1)
);
CREATE INDEX citations_target_ix ON baton.citations (org_id, target_key, finding_result_id);

CREATE TABLE baton.check_citation_outcomes (     -- R44.4: one row per citation a fact check covered
  org_id          uuid NOT NULL,
  check_id        uuid NOT NULL,
  citation_id     uuid NOT NULL,
  outcome         text NOT NULL CHECK (outcome IN ('unchanged', 'changed', 'gone', 'unreachable')),
  observed_sha256 bytea CHECK (octet_length(observed_sha256) = 32),   -- the passage found now, hashed and discarded
  http_status     smallint CHECK (http_status BETWEEN 100 AND 599),
  PRIMARY KEY (org_id, check_id, citation_id),
  FOREIGN KEY (org_id, check_id) REFERENCES baton.checks (org_id, id),
  FOREIGN KEY (org_id, citation_id) REFERENCES baton.citations (org_id, id)
);
CREATE INDEX check_citation_outcomes_citation_ix ON baton.check_citation_outcomes (org_id, citation_id, check_id);
"""
)

EXECUTION = (
    """
ALTER TABLE baton.progress_runs
  ADD COLUMN playbook_ref    text,                 -- the pinned playbook version (R49.2); null without a playbook
  ADD COLUMN playbook_digest bytea,
  ADD COLUMN item_id         uuid,                 -- the work item the run serves
  ADD COLUMN inputs          jsonb NOT NULL DEFAULT '{}'::jsonb;   -- ids and text ids only
"""
    + check("progress_runs", "progress_runs_playbook_digest_check", "octet_length(playbook_digest) = 32")
    + check("progress_runs", "progress_runs_inputs_check", "pg_column_size(inputs) <= 16384")
    + check("progress_runs", "progress_runs_playbook_ck", "(playbook_ref IS NULL) = (playbook_digest IS NULL)")
    + reference(
        "progress_runs", "progress_runs_playbook_ref_fk", "(org_id, playbook_ref)", "schema_documents", "(org_id, ref)"
    )
    + reference("progress_runs", "progress_runs_item_id_fk", "(org_id, item_id)", "work_items")
    + """
ALTER TABLE baton.run_steps
  ADD COLUMN definition_key text,                  -- the playbook step it instantiates
  ADD COLUMN instance       integer,               -- instances many
  ADD COLUMN performer      jsonb,                 -- {"role": …} or {"capability": …}
  ADD COLUMN optional       boolean NOT NULL DEFAULT false,
  ADD COLUMN outcome        text,                  -- the outcome it closed with
  ADD COLUMN session_id     uuid;                  -- the session running it, for resumption
"""
    + check("run_steps", "run_steps_definition_key_check", "definition_key ~ '^[a-z][a-z0-9-]{0,39}$'")
    + check("run_steps", "run_steps_instance_check", "instance BETWEEN 1 AND 500")
    + check("run_steps", "run_steps_outcome_check", "outcome ~ '^[a-z][a-z0-9_]{0,39}$'")
    + check("run_steps", "run_steps_outcome_ck", "outcome IS NULL OR state IN ('done', 'skipped')")
    + reference("run_steps", "run_steps_session_id_fk", "(org_id, session_id)", "sessions")
    + r"""
CREATE TABLE baton.run_step_checkpoints (        -- R52.7, ADR 0037
  org_id        uuid NOT NULL,
  id            uuid NOT NULL,                 -- scp_ at the edge
  run_id        uuid,
  step_id       uuid,
  activity_id   uuid,
  cause         text NOT NULL CHECK (cause IN ('note', 'result', 'claim', 'resume_note', 'session_ended')),
  note_text_id  uuid,                          -- the resume note (up to 2,000 characters)
  result_ids    uuid[] NOT NULL DEFAULT '{}' CHECK (cardinality(result_ids) <= 200),
  claim_ids     uuid[] NOT NULL DEFAULT '{}' CHECK (cardinality(claim_ids) <= 200),
  session_id    uuid,
  recorded_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, id),
  FOREIGN KEY (org_id, run_id) REFERENCES baton.progress_runs (org_id, id),
  FOREIGN KEY (org_id, step_id) REFERENCES baton.run_steps (org_id, id),
  FOREIGN KEY (org_id, activity_id) REFERENCES baton.activities (org_id, id),
  FOREIGN KEY (org_id, note_text_id) REFERENCES baton.texts (org_id, id),
  FOREIGN KEY (org_id, session_id) REFERENCES baton.sessions (org_id, id),
  CHECK ((step_id IS NULL) <> (activity_id IS NULL)),
  CHECK ((step_id IS NULL) = (run_id IS NULL))
);
CREATE INDEX run_step_checkpoints_step_ix ON baton.run_step_checkpoints (org_id, step_id, recorded_at DESC, id) WHERE step_id IS NOT NULL;
CREATE INDEX run_step_checkpoints_activity_ix ON baton.run_step_checkpoints (org_id, activity_id, recorded_at DESC, id) WHERE activity_id IS NOT NULL;
"""
)

WORK = (
    "ALTER TABLE baton.work_items DROP CONSTRAINT work_items_type_check, DROP CONSTRAINT work_items_human_id_check;\n"
    + check("work_items", "work_items_type_check", "type ~ '^[a-z][a-z0-9-]{0,39}$'")
    + check("work_items", "work_items_human_id_check", "human_id ~ '^[A-Z]{1,3}-[0-9a-z]{11,13}$'")
    + """
ALTER TABLE baton.work_items
  ADD COLUMN template_ref text,
  ADD COLUMN fields       jsonb NOT NULL DEFAULT '{}'::jsonb;   -- typed field values, validated against template_ref; free text by text id
"""
    + check(
        "work_items",
        "work_items_template_ref_check",
        "template_ref ~ '^(baton|org):item-type/[a-z][a-z0-9-]{0,39}@[1-9][0-9]{0,8}$'",
    )
    + check(
        "work_items", "work_items_fields_check", "jsonb_typeof(fields) = 'object' AND pg_column_size(fields) <= 16384"
    )
    + reference(
        "work_items", "work_items_template_ref_fk", "(org_id, template_ref)", "schema_documents", "(org_id, ref)"
    )
    + "ALTER TABLE baton.plans DROP CONSTRAINT plans_human_id_check;\n"
    + check("plans", "plans_human_id_check", "human_id ~ '^P-[0-9a-z]{11,13}$'")
)

NEW_TABLES = [
    "document_aliases",
    "corpus_entries",
    "agent_capabilities",
    "watch_client_events",
    "findings",
    "citations",
    "check_citation_outcomes",
    "run_step_checkpoints",
]

GRANTS = (
    tenant_tables(NEW_TABLES)
    + app_grants(["document_aliases", "corpus_entries", "citations"], "SELECT, INSERT, UPDATE")
    + app_grants(["agent_capabilities", "watch_client_events"])
    + app_grants(["findings", "check_citation_outcomes", "run_step_checkpoints"], "SELECT, INSERT")
)

VALIDATIONS = tuple(_checks)

CONCURRENT_INDEXES = (
    ConcurrentIndex(
        "claims_docs_ix",
        "claims",
        "(org_id, doc_uri text_pattern_ops)",
        where="kind IN ('doc', 'doc_part') AND state IN ('granted', 'waiting')",
        drops=("claims_doc_ix",),
    ),
    ConcurrentIndex(
        "claims_dataset_ix",
        "claims",
        "(org_id, dataset_namespace, dataset_name text_pattern_ops)",
        where="kind = 'dataset' AND state IN ('granted', 'waiting')",
    ),
    ConcurrentIndex(
        "claims_connector_due_ix", "claims", "(lease_end)", where="state = 'granted' AND lease_class = 'connector'"
    ),
    ConcurrentIndex("checks_kind_ix", "checks", "(org_id, result_id, kind, ran_at DESC)"),
    ConcurrentIndex(
        "progress_runs_playbook_ix",
        "progress_runs",
        "(org_id, playbook_ref, started_at DESC, id)",
        where="playbook_ref IS NOT NULL",
    ),
    ConcurrentIndex(
        "run_steps_definition_uq",
        "run_steps",
        "(org_id, run_id, definition_key, instance)",
        unique=True,
    ),
    ConcurrentIndex("run_steps_session_ix", "run_steps", "(org_id, session_id)", where="state = 'running'"),
    ConcurrentIndex("work_items_template_ix", "work_items", "(org_id, template_ref)"),
    ConcurrentIndex("work_items_type_ix", "work_items", "(org_id, type)"),
    ConcurrentIndex("plans_imported_path_ix", "plans", "(org_id, path_hint)", where="imported"),
)


def upgrade() -> None:
    execute(PORTFOLIO + IDENTITY + COORDINATION + LEDGER + EXECUTION + WORK)
    execute(GRANTS)


def downgrade() -> None:
    forward_only()
