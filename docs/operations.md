# Operations

This guide is for the person who runs a baton deployment: how to configure the server, create the organization,
keep its data safe, set retention and legal hold, upgrade, and watch its health.

A deployment is one organization, one or more stateless server replicas, one PostgreSQL 17 database, and a Keycloak
realm. The server keeps no state of its own: every replica reads and writes PostgreSQL.

## Configure the server

Every setting comes from the environment: a key `baton.public-url` is read from `PYFLY_BATON_PUBLIC_URL`, and
`pyfly.data.relational.url` from `PYFLY_DATA_RELATIONAL_URL`. A value the server cannot run with stops it at
startup, naming the key.

| Variable | What it sets |
| --- | --- |
| `PYFLY_PROFILES_ACTIVE` | `prod` (the default) requires an HTTPS public URL and the identity provider; `dev` allows a plain-HTTP loopback address such as `http://127.0.0.1:8000` |
| `PYFLY_BATON_PUBLIC_URL` | The origin people and agents reach, such as `https://baton.example.org`; the MCP resource is its `/mcp` |
| `PYFLY_DATA_RELATIONAL_URL` | The database, as `baton_app`: `postgresql+asyncpg://baton_app:…@db.example.internal:5432/baton` |
| `PYFLY_SERVER_HOST`, `PYFLY_SERVER_PORT` | Where the server listens; `0.0.0.0` and `8080` by default |
| `PYFLY_BATON_OIDC_ISSUER`, `PYFLY_BATON_OIDC_CLIENT_ID`, `PYFLY_BATON_OIDC_CLIENT_SECRET` | The console's sign-in client, such as `https://id.example.org/realms/baton` and `baton-console`; all three or none |
| `PYFLY_BATON_OIDC_PROVIDER_NAME` | What the console's sign-in button names, such as `Acme sign-in` |
| `PYFLY_BATON_MCP_OAUTH_ENABLED` | `true` turns on sign-in through Claude and ChatGPT connectors; off, `/mcp` accepts baton tokens only |
| `PYFLY_BATON_KEYCLOAK_BASE_URL`, `PYFLY_BATON_KEYCLOAK_REALM`, `PYFLY_BATON_KEYCLOAK_CLIENT_ID`, `PYFLY_BATON_KEYCLOAK_CLIENT_SECRET` | baton's own admin client of the realm (`baton-resource`), which connector sign-in needs |
| `PYFLY_BATON_TRUSTED_PROXIES` | The IP addresses of the proxies whose forwarded headers baton trusts, comma-separated |
| `PYFLY_BATON_CHECKPOINT_SINK_KIND`, `PYFLY_BATON_CHECKPOINT_SINK_DIRECTORY` | `directory` and a path: where journal checkpoints are kept outside the database |
| `BATON_CONTRACTS_DIR` | The folder of the contract documents the server reads; the image sets `/app/contracts` |

The Keycloak realm and the settings it needs from baton are in [the realm's guide](../deploy/keycloak/README.md);
the database installation is in [the PostgreSQL guide](../deploy/postgres/README.md). With connector sign-in on, the
protected resource metadata names your realm:

```bash
curl -s https://baton.example.org/.well-known/oauth-protected-resource/mcp
```

The answer starts with `{"resource":"https://baton.example.org/mcp","authorization_servers":["https://id.example.org/realms/baton"]`.

## Create the organization

A new deployment has no organization until you create it with its first admin. The admin needs an account in the
realm first; its user ID is the subject baton binds.

1. Create the admin's account in Keycloak, and read its ID. With Keycloak's admin CLI, inside the Keycloak
   container (it asks for Keycloak's admin password):

   ```bash
   /opt/keycloak/bin/kcadm.sh config credentials --server http://localhost:8080 --realm master --user admin
   /opt/keycloak/bin/kcadm.sh create users -r baton -s username=sam -s email=sam@example.org -s emailVerified=true -s enabled=true
   /opt/keycloak/bin/kcadm.sh get users -r baton -q username=sam -q exact=true --fields id --format csv --noquotes
   ```

   Set a password for the account, or let the person set one, as your realm does it.

2. With the server's settings in the environment, create the organization:

   ```bash
   baton-server bootstrap --slug example --name "Example" \
     --admin-issuer https://id.example.org/realms/baton --admin-subject <the ID from step 1>
   ```

   It prints `organization example created (…); sign in to the console as <subject> at <issuer> to become its admin`,
   and refuses when an organization exists already.

3. The admin signs in to the console. The first sign-in redeems the binding and makes them the organization's admin;
   they invite everyone else from **Members**.

## Back up and restore

- **The database.** Take a base backup every day and archive the write-ahead log continuously
  (`archive_timeout = 60s`) with pgBackRest or WAL-G; `deploy/postgres/postgresql.baton.conf` holds the settings and
  the role `baton_backup` does the streaming. Keep backups and archived WAL for 30 days at most, so that erased
  personal data leaves them within the erasure window.
- **Restore.** Restore the base backup and the WAL, re-apply every member erasure recorded since the backup, verify
  the journal, and only then open writes. The targets are a recovery point of 5 minutes and a recovery time of 1
  hour.
- **Checkpoints.** Point the checkpoint sink at storage outside the database host. Every hour the server writes a
  checkpoint for each chain that changed; without a sink, `baton journal verify` answers
  `NOT verified: sink_unreadable`.
- **The journal, offline.** An admin or auditor exports a chain as JSON lines with its checkpoints, and anyone can
  verify the file without the server:

  ```bash
  baton journal export --project acme/eu-fee-launch --output eu-fee-launch.jsonl
  baton journal verify --file eu-fee-launch.jsonl
  ```

  The check prints `verified offline: 104 entries, last hash …; 1 checkpoints checked`, and exits with code 3 when
  the file does not verify.

## Set retention and legal hold

The journal keeps 13 months by default; an admin sets 3 to 120 months. While a legal hold is on, nothing ages out,
and the oldest moment you can read stays where it is. Read the current values:

```bash
baton org show --json
```

The answer holds `retention_months` and `legal_hold`. v1 has no console page or `baton` command to change them: an
admin changes them through the REST operation `updateOrganization`, `PATCH /v1/organization`, with the organization's
current version in `If-Match` and a reason of at least 10 characters:

```json
{"legal_hold": true, "legal_hold_reason": "Audit of the EU fee launch", "reason": "Keep every record during the audit."}
```

The operation needs an admin: a console session of an admin, or an admin token. The
[REST contract](../contracts/openapi.yaml) has its fields.

## Upgrade

baton's schema changes only through its migrations, which are forward-only: a release adds migrations and never
changes an applied one. The server issues no DDL.

1. Run the new release's migrations as `baton_owner`, from `packages/server` (or the release's migration job):

   ```bash
   PYFLY_DATA_RELATIONAL_URL='postgresql+asyncpg://baton_owner:…@db.example.internal:5432/baton' \
     uv run alembic upgrade head
   ```

2. Check that the database is at the newest revision:

   ```bash
   PYFLY_DATA_RELATIONAL_URL='postgresql+asyncpg://baton_owner:…@db.example.internal:5432/baton' uv run alembic current
   ```

   It prints the revision with `(head)`, such as `0044 (head)`.

3. Replace the server replicas one by one. Each one fails readiness on `SIGTERM`, finishes its requests within 30
   seconds, and stops; clients retry their idempotent requests on another replica.

The `baton_owner` credential goes to the migration job only, never to the server's environment.

## Watch its health

The server answers health on its management port, 9090 by default (`PYFLY_MANAGEMENT_SERVER_PORT`). Keep that port
on the internal network: it also serves metrics and an administration page.

| Endpoint | Answers |
| --- | --- |
| `http://<replica>:9090/actuator/health` | `200` and `{"status":"UP"}` while the server and its database are up, `503` otherwise; the image's health check calls it |
| `http://<replica>:9090/actuator/health/liveness` | Whether the process runs |
| `http://<replica>:9090/actuator/health/readiness` | Whether the replica takes requests; it fails without PostgreSQL and while the replica shuts down |
| `http://<replica>:9090/actuator/prometheus` | Metrics in the Prometheus format |
| `https://<your baton>/v1/meta` | On the public port, without a token: the service, its version, and the sign-in endpoints |

```bash
curl -s http://127.0.0.1:9090/actuator/health/readiness
```

A replica that cannot reach PostgreSQL refuses every change with `503`, and clients keep working: hooks fail open by
default and replay their events when baton is back.

## See also

[Getting started](getting-started.md) · [The PostgreSQL guide](../deploy/postgres/README.md) ·
[The Keycloak realm](../deploy/keycloak/README.md) · [Architecture overview: failure catalog](architecture/overview.md#failure-catalog) ·
[ADR 0037: resilience and recovery](adr/0037-resilience-and-recovery.md)
