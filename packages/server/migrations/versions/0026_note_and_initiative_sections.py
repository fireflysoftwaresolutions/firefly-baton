# ruff: noqa: E501
# The DDL is the text of docs/architecture/data-model.md, "Portfolio", kept line for line.
"""Sections of kind other on project notes, and the authored sections of an initiative (D130, D131).

Phase: expand; nothing to contract. ``note_sections.section`` takes ``other-<slug>`` besides the four fixed kinds,
with a ``title`` that a section of kind other must have and the others must not (``note_sections_title_ck``); the
service counts at most 30 of them inside the write's transaction, under the project row's lock. ``created_at`` is
the section's first write, the order of the sections of kind other (D156); the rows written before this revision
get the revision's time (a constant default, so no row is rewritten).
``initiative_sections`` is the same shape for an initiative's sections its fields do not hold (decisions and
gotchas, links, kind other), with the whole attribution of its last writer, like ``note_sections``. Its history is
kept like every tracked table's (the next revision).

The work item and plan human id checks that the devkit importer needs (11 to 13 characters after the prefix) are
widened by revision 0025, with the registry's prefixes.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-21
"""

from baton_ddl import Validation, app_grants, execute, forward_only, tenant_tables

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

TRUST = (
    "('system', 'device_hook', 'git_hook', 'device_cli', 'console', 'mcp_device', 'mcp_connector', 'cloud_runner', "
    "'cloud_reported', 'service', 'replayed', 'imported')"
)
DEVICE_LABEL = "('web_console', 'connector', 'cloud', 'runner')"
SECTION_TITLE = "char_length(title) BETWEEN 1 AND 120 AND title !~ '[[:cntrl:]]'"

NOTES = f"""
ALTER TABLE baton.note_sections DROP CONSTRAINT note_sections_section_check;
ALTER TABLE baton.note_sections ADD CONSTRAINT note_sections_section_check
  CHECK (section ~ '^(purpose|current_state|decisions_gotchas|links|other-[a-z0-9][a-z0-9-]{{0,59}})$') NOT VALID;
ALTER TABLE baton.note_sections ADD COLUMN title text;   -- kind other only (D130)
ALTER TABLE baton.note_sections ADD COLUMN created_at timestamptz NOT NULL DEFAULT now();   -- the first write (D156)
ALTER TABLE baton.note_sections ADD CONSTRAINT note_sections_title_check CHECK ({SECTION_TITLE}) NOT VALID;
ALTER TABLE baton.note_sections ADD CONSTRAINT note_sections_title_ck
  CHECK ((section LIKE 'other-%') = (title IS NOT NULL)) NOT VALID;

CREATE TABLE baton.initiative_sections (            -- the authored sections an initiative's fields do not hold (D130)
  org_id         uuid NOT NULL,
  initiative_id  uuid NOT NULL,
  section        text NOT NULL CHECK (section ~ '^(decisions_gotchas|links|other-[a-z0-9][a-z0-9-]{{0,59}})$'),
  title          text CHECK ({SECTION_TITLE}),
  text_id        uuid NOT NULL,
  version        integer NOT NULL DEFAULT 1 CHECK (version >= 1),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  updated_by_member_id uuid,
  updated_by_agent_id uuid,
  updated_by_device_id uuid,
  updated_by_device_label text CONSTRAINT initiative_sections_updated_by_device_label_ck CHECK (updated_by_device_label IN {DEVICE_LABEL}),
  updated_by_session_id uuid,
  updated_by_lane_id uuid,
  updated_by_service_account_id uuid,
  updated_by_on_behalf_member_id uuid,
  updated_by_trust text CONSTRAINT initiative_sections_updated_by_trust_ck CHECK (updated_by_trust IN {TRUST}),
  created_at     timestamptz NOT NULL DEFAULT now(),   -- the first write (D156)
  PRIMARY KEY (org_id, initiative_id, section),
  CONSTRAINT initiative_sections_title_ck CHECK ((section LIKE 'other-%') = (title IS NOT NULL)),
  FOREIGN KEY (org_id, initiative_id) REFERENCES baton.initiatives (org_id, id),
  FOREIGN KEY (org_id, text_id) REFERENCES baton.texts (org_id, id),
  FOREIGN KEY (org_id, updated_by_member_id) REFERENCES baton.members (org_id, id)
);
"""

VALIDATIONS = (
    Validation("note_sections", "note_sections_section_check"),
    Validation("note_sections", "note_sections_title_check"),
    Validation("note_sections", "note_sections_title_ck"),
)


def upgrade() -> None:
    execute(NOTES + tenant_tables(["initiative_sections"]) + app_grants(["initiative_sections"]))


def downgrade() -> None:
    forward_only()
