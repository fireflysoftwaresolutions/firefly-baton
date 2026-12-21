-- firefly baton: deployment check of a PostgreSQL 17 database (C-DB-02, C-DB-11 and the TLS and role rules of
-- docs/architecture/data-model.md). Run it as the superuser or the administrator, connected to the baton database,
-- after install.sql and the migrations:
--
--   psql "host=… dbname=baton user=postgres sslmode=verify-full" -At -f deploy/postgres/verify.sql
--
-- It returns one row per failed check, so an empty answer means the deployment passes.

SELECT check_name, detail FROM (
  SELECT 'server is PostgreSQL 17' AS check_name, current_setting('server_version') AS detail
   WHERE current_setting('server_version_num')::int / 10000 <> 17
  UNION ALL
  SELECT 'ssl is on', current_setting('ssl') WHERE current_setting('ssl') <> 'on'
  UNION ALL
  SELECT 'TLS 1.2 or later', current_setting('ssl_min_protocol_version')
   WHERE current_setting('ssl_min_protocol_version') NOT IN ('TLSv1.2', 'TLSv1.3')
  UNION ALL
  SELECT 'passwords are SCRAM-SHA-256', current_setting('password_encryption')
   WHERE current_setting('password_encryption') <> 'scram-sha-256'
  UNION ALL
  SELECT 'connections are logged (owner logins alert)', current_setting('log_connections')
   WHERE current_setting('log_connections') <> 'on'
  UNION ALL
  SELECT 'WAL is archived', current_setting('archive_mode') WHERE current_setting('archive_mode') <> 'on'
  UNION ALL
  SELECT 'pg_hba.conf has hostssl and scram-sha-256 lines only',
         format('line %s: %s %s', line_number, type, coalesce(auth_method, error))
    FROM pg_catalog.pg_hba_file_rules
   WHERE type <> 'hostssl' OR auth_method <> 'scram-sha-256' OR error IS NOT NULL
  UNION ALL
  SELECT 'PUBLIC has no privilege on the database', d.datname
    FROM pg_catalog.pg_database d, aclexplode(d.datacl) a
   WHERE d.datname = current_database() AND a.grantee = 0
  UNION ALL
  SELECT 'no baton role bypasses row-level security or is a superuser', r.rolname
    FROM pg_catalog.pg_roles r
   WHERE r.rolname LIKE 'baton\_%' AND (r.rolsuper OR r.rolbypassrls)
  UNION ALL
  SELECT 'the lookup and search roles cannot log in', r.rolname
    FROM pg_catalog.pg_roles r
   WHERE r.rolname IN ('baton_resolver', 'baton_search') AND r.rolcanlogin
  UNION ALL
  SELECT 'the schema is migrated', 'baton.alembic_version is missing'
   WHERE to_regclass('baton.alembic_version') IS NULL
) failures
ORDER BY check_name;
