# Local development stack

This folder runs the services the firefly baton server needs on your machine: PostgreSQL 17 and Keycloak 26.8.
The server itself runs beside them and serves the console.
It is for development only; integration and end-to-end tests start their own containers with Testcontainers.

## Start and stop

Run these from the repository root. Docker must be running (`dev docker up` starts Colima on macOS).

```bash
uv run python tools/compose_secrets.py                                   # once: writes .runtime/*.env
docker compose -f deploy/compose/compose.yaml up --detach --wait         # both services healthy
uv run python tools/compose_database.py                                  # installs and migrates the database
docker compose -f deploy/compose/compose.yaml down                       # stop; the data stays in volumes
docker compose -f deploy/compose/compose.yaml down --volumes             # stop and delete the data
```

## What runs

| Service | Address | Credentials | Data |
| --- | --- | --- | --- |
| PostgreSQL 17 | `127.0.0.1:5432`, database `baton` | user `baton`, password `POSTGRES_PASSWORD` in `.runtime/postgres.env` | volume `firefly-baton_postgres-data` |
| Keycloak 26.8 (development mode) with the `baton` realm and the emulation realms | `http://localhost:8080`, realm `http://localhost:8080/realms/baton` | user `admin`, password `KC_BOOTSTRAP_ADMIN_PASSWORD` in `.runtime/keycloak.env` | volume `firefly-baton_keycloak-data` |

Both listen on `127.0.0.1` only. Set `BATON_POSTGRES_PORT` or `BATON_KEYCLOAK_PORT` to use other host ports.

## WAL archiving

[`compose.archive.yaml`](compose.archive.yaml) turns on continuous WAL archiving for the stack's PostgreSQL, as
production runs it: `archive_timeout = 60s`, each segment copied to the volume `postgres-wal-archive`. It is off by
default because nothing deletes old segments: the volume grows by up to about 1 GB an hour while the server writes.
Add it when you want it, and remove the volume when you are done:

```bash
docker compose -f deploy/compose/compose.yaml -f deploy/compose/compose.archive.yaml up --detach --wait
```

The restore drill (`uv run python tools/restore_drill.py`) uses both files in a compose project of its own,
`baton-restore-drill`, and never touches this stack's data; see
[the operations guide](../../docs/operations/back-up-and-restore.md).

Keycloak imports [`deploy/keycloak/realm-baton.json`](../keycloak/README.md) at its first start (`--import-realm`)
and fills its placeholders from `.runtime/keycloak.env`; a realm that exists already is kept, so after changing the
realm file run `down --volumes` and start again. The baton server runs outside the stack, on
`http://127.0.0.1:8000` (Keycloak has 8080), with the settings in `.runtime/server.env`:

```bash
(cd console && npm ci && npx ng build console)                           # once, and after console changes
set -a; . deploy/compose/.runtime/server.env; . deploy/compose/.runtime/database.env; set +a
uv run baton-server
```

The server serves the console at `http://127.0.0.1:8000/`, on the same origin as the API, so the sign-in cookies
and the live stream work as in production. With the `dev` profile that `server.env` sets, it serves the build in
`console/dist/console/browser`; `PYFLY_BATON_CONSOLE_DIR` names another build, and an empty value turns the
console off. Until the console is built, `/` answers as the API does (401). `npx ng serve` (port 4280) sends
`/v1` and `/auth` to this server, for live reloading while you change the console.

## Organization sign-in

Keycloak also imports the realms that stand in for Microsoft Entra ID, Google Workspace, and another OpenID Connect
provider (`deploy/keycloak/realm-*.json`), with their client secrets and the accounts' password in
`.runtime/keycloak.env`. The server of `server.env` signs people in to the console at the `operator` realm, the
deployment's provider; the `baton` realm holds no people. To try organization sign-in, start it with the emulation
settings and a key ring, as [Try organization sign-in locally](../../docs/how-to/try-organization-sign-in-locally.md)
shows.

## Chat connectors

The `baton` realm sends every Claude and ChatGPT connector sign-in to baton's broker. `server.env` holds what the
broker needs: its client secret (`PYFLY_BATON_BROKER_CLIENT_SECRET`, the same value as `BATON_BROKER_CLIENT_SECRET`
in `keycloak.env`), the realm's broker endpoint as its one redirect, a P-256 signing key of this stack's own, and the
connectors' issuer. Connectors stay off until you start the server with them on:

```bash
set -a; . deploy/compose/.runtime/server.env; . deploy/compose/.runtime/database.env; set +a
PYFLY_BATON_MCP_OAUTH_ENABLED=true uv run baton-server
```

Keycloak calls the broker's token and key endpoints (`/auth/broker/token`, `/auth/broker/jwks`) itself, from its
container, at `BATON_BACK_CHANNEL_URL` (`http://host.docker.internal:8000`); the browser uses
`http://127.0.0.1:8000`. Colima and Docker Desktop forward `host.docker.internal` to your computer's `127.0.0.1`.
On Linux it is Docker's host gateway, which a server bound to `127.0.0.1` cannot answer, and a server bound to that
gateway no longer answers `http://127.0.0.1:8000`, the address the browser, `baton login` and the realm's redirects
use. On Linux, start the server with `PYFLY_SERVER_HOST=0.0.0.0`, as the setup tools suggest, and keep port 8000
closed to other machines with a host firewall: it then listens on every network interface.

## Database

`tools/compose_database.py` makes the stack's database ready for the server in one command. It runs
[`deploy/postgres/install.sql`](../postgres/install.sql) as the stack's superuser (roles, schemas, and extensions),
gives the login roles `baton_owner` (runs the migrations) and `baton_app` (what the server connects as) passwords of
their own, writes their URLs to `.runtime/database.env` (`BATON_OWNER_URL` and `PYFLY_DATA_RELATIONAL_URL`), and
runs the migrations as `baton_owner`. It prints each step and the command that starts the server, and never a
password.

Every step is safe to repeat: run it again after you pull new migrations, or after a step failed and you fixed what
its message names (it exits 2 and says which step failed and why). It keeps the passwords that `database.env` holds;
delete that file to get new ones. `--port` names another host port (the default is `BATON_POSTGRES_PORT`, else
5432), and `--project-name` the compose project when you start the stack with `-p`.

| Message | What to do |
| --- | --- |
| `the stack has no secrets yet` | Run `uv run python tools/compose_secrets.py`, start the stack, then run it again. |
| `PostgreSQL of the stack does not answer` | Start the stack with `docker compose -f deploy/compose/compose.yaml up --detach --wait`. |
| `docker is not on the PATH` | Install and start Docker Desktop or Colima. |
| `install.sql failed` or `the migrations failed` | Read the PostgreSQL or migration error it quotes, fix it, and run it again. |

## Secrets

No secret is committed. `tools/compose_secrets.py` generates random passwords, client secrets, and the broker's
signing key into `.runtime/`, which git ignores, with permissions for your user only: `postgres.env`,
`keycloak.env` (the admin password, `BATON_PUBLIC_URL`, `BATON_BACK_CHANNEL_URL`, the `baton` realm's broker and
admin client secrets, and the emulation realms' values) and `server.env` (the same secrets under the server's
`PYFLY_BATON_*` names, and the broker's key ring). It keeps the generated values and the origin, because PostgreSQL
and Keycloak keep what they first started with, adds what a file lacks, and writes the settings that follow from the
stack's layout, such as the realm the console signs in at, as they are now. `--force` replaces everything, after
`down --volumes`. `--public-url` sets another origin for the server.

A stack started before the realm sent connector sign-ins to the broker keeps its old `baton` realm, because
Keycloak imports a realm only at its first start. Run `uv run python tools/compose_secrets.py` again, then recreate
Keycloak alone, which keeps the database:

```bash
docker compose -f deploy/compose/compose.yaml rm --stop --force keycloak
docker volume rm firefly-baton_keycloak-data
docker compose -f deploy/compose/compose.yaml up --detach --wait
```

## See also

[Repository layout](../../docs/architecture/layout.md) · [MCP authorization with Keycloak](../../contracts/mcp-auth.md)
