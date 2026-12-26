# ruff: noqa: E501
# The DDL is the text of docs/architecture/data-model.md, kept line for line.
"""Search: one document per searchable record, and the functions every search goes through.

Phase: expand. Full-text match and LIKE are not leakproof, so under the tenant policy PostgreSQL never uses their
GIN indexes. The functions are owned by baton_search, whose only policy on search_documents is search_read (true),
and filter the organization (unset: nothing) and the reader's visible projects themselves.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-21
"""

from baton_ddl import app_grants, execute, forward_only, lookup_policies, tenant_tables

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

TABLES = r"""
CREATE TABLE search_documents (
  org_id     uuid NOT NULL,
  kind       text NOT NULL CHECK (kind IN ('item', 'note_section', 'plan', 'lesson', 'comment', 'initiative')),
  record_id  uuid NOT NULL,
  project_id uuid,
  initiative_id uuid,
  title      text NOT NULL,
  body       text NOT NULL DEFAULT '',
  tsv        tsvector GENERATED ALWAYS AS (
               setweight(to_tsvector('simple', baton_immutable_unaccent(coalesce(title, ''))), 'A') ||
               setweight(to_tsvector('simple', baton_immutable_unaccent(left(coalesce(body, ''), 100000))), 'B')) STORED,
  author_member_id uuid,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, kind, record_id)
);
CREATE INDEX search_documents_tsv_gin   ON search_documents USING gin (tsv);
CREATE INDEX search_documents_title_trgm ON search_documents USING gin (lower(title) gin_trgm_ops);
CREATE INDEX search_documents_project_ix ON search_documents (org_id, project_id);
"""

FUNCTIONS = r"""
SET LOCAL ROLE baton_search;

-- Words, accent-insensitive, ranked; p_projects is the reader's visible project set and is never widened.
-- The snippet is the body's first 200 characters, computed only for the rows the limit keeps.
CREATE FUNCTION baton.baton_search_documents(p_query text, p_projects uuid[], p_kinds text[], p_limit int)
  RETURNS TABLE (kind text, record_id uuid, project_id uuid, initiative_id uuid, title text, updated_at timestamptz,
                 rank real, snippet text)
  LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path = pg_catalog, baton, extensions, pg_temp AS $$
  SELECT d.kind, d.record_id, d.project_id, d.initiative_id, d.title, d.updated_at, ts_rank_cd(d.tsv, q.query),
         left(d.body, 200)
    FROM baton.search_documents d,
         websearch_to_tsquery('simple', baton.baton_immutable_unaccent(p_query)) AS q (query)
   WHERE d.org_id = nullif(current_setting('baton.org_id', true), '')::uuid
     AND d.tsv @@ q.query
     AND (d.project_id = ANY (p_projects) OR d.project_id IS NULL)
     AND d.kind = ANY (p_kinds)
   ORDER BY 7 DESC, d.updated_at DESC
   LIMIT least(greatest(coalesce(p_limit, 20), 1), 100)
$$;

-- Titles containing a fragment of at least three characters (duplicates to reconcile, pickers).
CREATE FUNCTION baton.baton_search_titles(p_fragment text, p_projects uuid[], p_kinds text[], p_limit int)
  RETURNS TABLE (kind text, record_id uuid, project_id uuid, initiative_id uuid, title text, updated_at timestamptz,
                 similarity real)
  LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path = pg_catalog, baton, extensions, pg_temp AS $$
  SELECT d.kind, d.record_id, d.project_id, d.initiative_id, d.title, d.updated_at,
         extensions.similarity(lower(d.title), lower(p_fragment))
    FROM baton.search_documents d
   WHERE d.org_id = nullif(current_setting('baton.org_id', true), '')::uuid
     AND char_length(p_fragment) >= 3
     AND lower(d.title) LIKE
         '%' || replace(replace(replace(lower(p_fragment), '\', '\\'), '%', '\%'), '_', '\_') || '%'
     AND (d.project_id = ANY (p_projects) OR d.project_id IS NULL)
     AND d.kind = ANY (p_kinds)
   ORDER BY 7 DESC, d.updated_at DESC
   LIMIT least(greatest(coalesce(p_limit, 20), 1), 100)
$$;

REVOKE ALL ON FUNCTION baton.baton_search_documents(text, uuid[], text[], int),
  baton.baton_search_titles(text, uuid[], text[], int) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_search_documents(text, uuid[], text[], int),
  baton.baton_search_titles(text, uuid[], text[], int) TO baton_app;
RESET ROLE;
"""


def upgrade() -> None:
    execute(TABLES)
    execute(
        tenant_tables(["search_documents"])
        + app_grants(["search_documents"])
        + lookup_policies("baton_search", "search_read", ["search_documents"])
    )
    execute(FUNCTIONS)


def downgrade() -> None:
    forward_only()
