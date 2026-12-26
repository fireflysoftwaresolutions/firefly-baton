-- firefly baton: installation of a PostgreSQL 17 database, before the first migration.
--
-- Run once per database, as a superuser or the managed service's administrator, connected to the database that
-- will hold baton (any name):
--
--   psql "host=… dbname=baton user=postgres sslmode=verify-full" -v ON_ERROR_STOP=1 -f deploy/postgres/install.sql
--
-- Then give the login roles their passwords from the secret manager (ALTER ROLE … PASSWORD) and run the migrations
-- as baton_owner. Roles are cluster-wide: running this for a second database on the same cluster keeps them.
-- What each role may do is in docs/architecture/data-model.md, "Roles and grants". The file is plain SQL (no psql
-- meta-commands), so a driver can run it as one script.

-- Roles. baton_owner and baton_app never bypass row-level security; the lookup and search roles cannot log in.
DO $roles$
DECLARE
  wanted CONSTANT text[][] := ARRAY[
    ['baton_owner',    'LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS'],
    ['baton_app',      'LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION'],
    ['baton_readonly', 'LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS'],
    ['baton_backup',   'LOGIN REPLICATION'],
    ['baton_resolver', 'NOLOGIN NOSUPERUSER NOBYPASSRLS'],
    ['baton_search',   'NOLOGIN NOSUPERUSER NOBYPASSRLS']];
  i int;
BEGIN
  FOR i IN 1 .. array_length(wanted, 1) LOOP
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = wanted[i][1]) THEN
      EXECUTE format('ALTER ROLE %I %s', wanted[i][1], wanted[i][2]);
    ELSE
      EXECUTE format('CREATE ROLE %I %s', wanted[i][1], wanted[i][2]);
    END IF;
  END LOOP;
END
$roles$;

-- The migrations create the lookup and search functions as their owners; baton_owner may SET ROLE to them but does
-- not inherit their policies.
GRANT baton_resolver, baton_search TO baton_owner WITH INHERIT FALSE, SET TRUE;

-- No CONNECT and, above all, no TEMPORARY for PUBLIC: a temporary table would shadow the tables a definer
-- function reads.
DO $database$
BEGIN
  EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO baton_owner, baton_app, baton_readonly', current_database());
END
$database$;
REVOKE ALL ON SCHEMA public FROM PUBLIC;

-- Extensions live in their own schema, owned by the installer: baton_owner cannot create extensions, and no baton
-- role can write in this schema.
CREATE SCHEMA IF NOT EXISTS extensions;
REVOKE ALL ON SCHEMA extensions FROM PUBLIC;
GRANT USAGE ON SCHEMA extensions TO baton_owner, baton_app, baton_readonly, baton_search;
CREATE EXTENSION IF NOT EXISTS btree_gist WITH SCHEMA extensions;   -- uuid equality inside exclusion constraints
CREATE EXTENSION IF NOT EXISTS pg_trgm    WITH SCHEMA extensions;   -- trigram search on titles and paths
CREATE EXTENSION IF NOT EXISTS unaccent   WITH SCHEMA extensions;   -- accent-insensitive full-text search

CREATE SCHEMA IF NOT EXISTS baton AUTHORIZATION baton_owner;
CREATE SCHEMA IF NOT EXISTS pyfly AUTHORIZATION baton_owner;
-- PostgreSQL 16 and later: a function's owner needs CREATE on the function's schema.
GRANT USAGE, CREATE ON SCHEMA baton TO baton_resolver, baton_search;

-- Search paths end with pg_temp, so a temporary relation is never found before a real one.
ALTER ROLE baton_owner    SET search_path = baton, extensions, pg_catalog, pg_temp;
ALTER ROLE baton_app      SET search_path = baton, pyfly, extensions, pg_catalog, pg_temp;
ALTER ROLE baton_readonly SET search_path = baton, extensions, pg_catalog, pg_temp;

-- Server-side bounds for the runtime role; long jobs raise them with SET LOCAL in their own transactions.
ALTER ROLE baton_app SET statement_timeout = '5s';
-- No JIT compilation for the runtime role: its statements are short tenant reads and writes, and a read whose estimate
-- passes jit_above_cost (an as_of read's correlated history filters) spent seconds compiling for milliseconds of work.
ALTER ROLE baton_app SET jit = off;
ALTER ROLE baton_app SET lock_timeout = '2s';
ALTER ROLE baton_app SET idle_in_transaction_session_timeout = '10s';
-- A writing transaction gets its journal position within 30 seconds of its start (ADR 0036): PostgreSQL 17 ends any
-- transaction of the runtime role that runs longer. Read-only jobs that need more lift it with SET LOCAL.
ALTER ROLE baton_app SET transaction_timeout = '30s';
ALTER ROLE baton_readonly SET default_transaction_read_only = on;
