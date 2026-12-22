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
| Keycloak 26.8 (development mode) with the `baton` realm | `http://localhost:8080`, realm `http://localhost:8080/realms/baton` | user `admin`, password `KC_BOOTSTRAP_ADMIN_PASSWORD` in `.runtime/keycloak.env` | volume `firefly-baton_keycloak-data` |

Both listen on `127.0.0.1` only. Set `BATON_POSTGRES_PORT` or `BATON_KEYCLOAK_PORT` to use other host ports.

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

No secret is committed. `tools/compose_secrets.py` generates random passwords and client secrets into
`.runtime/`, which git ignores, with permissions for your user only: `postgres.env`, `keycloak.env` (the admin
password, `BATON_PUBLIC_URL` and the realm's two client secrets) and `server.env` (the same client secrets under
the server's `PYFLY_BATON_*` names). It keeps existing values, because PostgreSQL and Keycloak keep the password
they first started with, and adds only what a file lacks; `--force` replaces everything, after `down --volumes`.
`--public-url` sets another origin for the server.

## See also

[Repository layout](../../docs/architecture/layout.md) · [MCP authorization with Keycloak](../../contracts/mcp-auth.md)
