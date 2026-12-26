# PostgreSQL for firefly baton

This folder prepares a PostgreSQL 17 server and database for the baton server: the one-time installation (roles,
schemas, extensions), the server settings, client authentication over TLS only, and a deployment check. The design
behind every line is in [the data model](../../docs/architecture/data-model.md).

| File | What it is |
| --- | --- |
| `install.sql` | The installation block, run once per database by a superuser or the managed service's administrator |
| `postgresql.baton.conf` | Server settings for v1, included from `postgresql.conf` |
| `pg_hba.conf` | Client authentication: `hostssl` and SCRAM-SHA-256 only |
| `verify.sql` | The deployment check: one row per failed check, empty when the deployment passes |
| `revocations.sql` | After a restore: the revocations, sign-in changes, legal hold changes, and project grant and team membership changes a database's journal holds from an hour before the restored moment, one JSON line each, for `baton-server revocations reapply` ([restore runbook](../../docs/operations/runbooks/restore.md)) |
| `erasures.sql` | After a restore: the member erasures a database's journal holds from an hour before the restored moment, one JSON line each, for `baton-server erasures reapply` ([restore runbook](../../docs/operations/runbooks/restore.md)) |
| `data-requests.sql` | After a restore and its erasures: the data requests a database's journal holds open, asked from an hour before the restored moment, after a head line with its newest entry, one JSON line each, for `baton-server data-requests reapply` ([restore runbook](../../docs/operations/runbooks/restore.md)) |

## Install a database

1. Put `postgresql.baton.conf` in the server's `conf.d` and include it from `postgresql.conf`; replace
   `pg_hba.conf` with this one; install the server certificate and key where the settings name them; restart.
2. Create the database and run the installation as the superuser, connected to it:

   ```bash
   createdb --encoding=UTF8 --locale=C.UTF-8 --template=template0 baton
   psql "host=db.example.internal dbname=baton user=postgres sslmode=verify-full" -v ON_ERROR_STOP=1 \
     -f deploy/postgres/install.sql
   ```

3. Give the three login roles their passwords from the secret manager (`ALTER ROLE baton_owner PASSWORD …`, and
   the same for `baton_app` and `baton_readonly`). The `baton_owner` credential goes to the migration job only, never
   to the server's environment.
4. Run the migrations as `baton_owner` from `packages/server`:

   ```bash
   cd packages/server
   PYFLY_DATA_RELATIONAL_URL='postgresql+asyncpg://baton_owner:…@db.example.internal:5432/baton' \
     uv run alembic upgrade head
   ```

5. Run the deployment check and fix every row it returns:

   ```bash
   psql "host=db.example.internal dbname=baton user=postgres sslmode=verify-full" -At -f deploy/postgres/verify.sql
   ```

The server connects as `baton_app` with `sslmode=verify-full` (asyncpg: `connect-args.ssl: true` and
`SSL_CERT_FILE` naming the CA bundle).

## Roles

| Role | Logs in | Used by |
| --- | --- | --- |
| `baton_owner` | yes | the migration job only; owns the schemas, tables and the journal's definer functions |
| `baton_app` | yes | the server; never bypasses row-level security, and can neither change nor truncate the journal |
| `baton_readonly` | yes | auditor tooling and reports; read only, obeys row-level security |
| `baton_backup` | yes | physical backups and WAL streaming |
| `baton_resolver` | no | owns the lookups that run before the organization is known |
| `baton_search` | no | owns the search functions |

`install.sql` is idempotent. A second run keeps the roles with their settings, also when it installs another database
on the same cluster.

## What to watch in production

- **Owner logins.** `log_connections` is on: alert on any `baton_owner` login outside a migration window. The owner
  can turn triggers off, which the external checkpoint sink covers.
- **Backups.** Base backups daily and WAL archiving (`archive_timeout = 60s`) through pgBackRest or WAL-G, which set
  `archive_command` in their own include file. Keep backups and WAL at most 30 days, so an erased text leaves them
  within the erasure window; a restore re-applies every revocation and legal hold change, then every
  `member.erased`, before writes open; an erasure a legal hold holds keeps its member deactivated and its request
  approved, and the data request job runs it when the hold ends
  ([restore runbook](../../docs/operations/runbooks/restore.md), steps 5 and 6).
- **Disk.** Journal partitions are created three months ahead and dropped when retention empties them; the server's
  maintenance jobs do both.

## See also

[Data model](../../docs/architecture/data-model.md) · [Security controls](../../docs/security/controls.md) ·
[Local development stack](../compose/README.md)
