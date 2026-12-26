"""Foundation: schema privileges, shared types, sequences, the journal's mutation guards and pyfly's tables.

Phase: expand (the first revision). It runs after deploy/postgres/install.sql has created the roles, the schemas
and the extensions.

Revision ID: 0001
Revises:
Create Date: 2026-12-21
"""

from alembic import op
from baton_ddl import execute, forward_only
from pyfly.data.relational.framework_schema import mcp_session_admission_table, mcp_sessions_table
from sqlalchemy import MetaData

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    execute("""
GRANT USAGE ON SCHEMA baton, pyfly TO baton_app;
GRANT USAGE ON SCHEMA baton TO baton_readonly;
-- The server refuses to start on a schema behind its code: it reads the version Alembic keeps.
GRANT SELECT ON baton.alembic_version TO baton_app, baton_readonly;
ALTER DEFAULT PRIVILEGES FOR ROLE baton_owner IN SCHEMA baton GRANT SELECT ON TABLES TO baton_readonly;
REVOKE ALL ON SCHEMA baton, pyfly FROM PUBLIC;

-- Path prefix ranges for disjoint source bindings, in byte order.
CREATE TYPE baton.textrange AS RANGE (subtype = text, collation = "C");

-- unaccent is STABLE (its dictionary can change); search needs an IMMUTABLE wrapper with the dictionary named.
CREATE FUNCTION baton.baton_immutable_unaccent(text) RETURNS text
  LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
  SET search_path = pg_catalog, extensions, pg_temp
  AS $$ SELECT extensions.unaccent('extensions.unaccent'::regdictionary, $1) $$;
REVOKE ALL ON FUNCTION baton.baton_immutable_unaccent(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION baton.baton_immutable_unaccent(text) TO baton_app, baton_readonly, baton_search;

CREATE SEQUENCE baton.fencing_token_seq AS bigint START 1 INCREMENT 1 NO CYCLE CACHE 1;
CREATE SEQUENCE baton.live_event_seq AS bigint START 1 INCREMENT 1 NO CYCLE CACHE 1;
GRANT USAGE, SELECT ON SEQUENCE baton.fencing_token_seq, baton.live_event_seq TO baton_app;

-- The journal's mutation guards run as the invoker, so current_user is the real caller: only the owner, inside the
-- retention and erasure functions that set baton.journal_maintenance for their own transaction, may change rows.
CREATE FUNCTION baton.baton_reject_mutation() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
BEGIN
  IF current_user = 'baton_owner' AND current_setting('baton.journal_maintenance', true) = 'on' THEN
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
  END IF;
  RAISE EXCEPTION '% on % is not allowed', TG_OP, TG_TABLE_NAME USING ERRCODE = 'insufficient_privilege';
END $$;

CREATE FUNCTION baton.baton_reject_truncate() RETURNS trigger
  LANGUAGE plpgsql SECURITY INVOKER
  SET search_path = pg_catalog, baton, pg_temp AS $$
BEGIN
  RAISE EXCEPTION 'TRUNCATE on % is not allowed', TG_TABLE_NAME USING ERRCODE = 'insufficient_privilege';
END $$;
REVOKE ALL ON FUNCTION baton.baton_reject_mutation(), baton.baton_reject_truncate() FROM PUBLIC;
""")
    # pyfly's MCP session store keeps its two tables in schema pyfly: no bearer token, no organization, no policy.
    # The framework declares them without a schema; a copy in schema pyfly is created (a schema_translate_map on the
    # migration's connection would also move Alembic's own version table).
    in_pyfly = MetaData()
    for table in (mcp_sessions_table(), mcp_session_admission_table()):
        table.to_metadata(in_pyfly, schema="pyfly")
    in_pyfly.create_all(op.get_bind())
    execute("""
GRANT SELECT, INSERT, UPDATE, DELETE ON pyfly.pyfly_mcp_sessions, pyfly.pyfly_mcp_session_admission TO baton_app;
""")


def downgrade() -> None:
    forward_only()
