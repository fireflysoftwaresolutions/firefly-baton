# Local development stack

This folder runs the services the firefly baton server needs on your machine: PostgreSQL 17 and Keycloak 26.8.
It is for development only; integration and end-to-end tests start their own containers with Testcontainers.

## Start and stop

Run these from the repository root. Docker must be running (`dev docker up` starts Colima on macOS).

```bash
uv run python tools/compose_secrets.py                                   # once: writes .runtime/*.env
docker compose -f deploy/compose/compose.yaml up --detach --wait         # both services healthy
docker compose -f deploy/compose/compose.yaml down                       # stop; the data stays in volumes
docker compose -f deploy/compose/compose.yaml down --volumes             # stop and delete the data
```

## What runs

| Service | Address | Credentials | Data |
| --- | --- | --- | --- |
| PostgreSQL 17 | `127.0.0.1:5432`, database `baton` | user `baton`, password `POSTGRES_PASSWORD` in `.runtime/postgres.env` | volume `firefly-baton_postgres-data` |
| Keycloak 26.8 (development mode) | `http://localhost:8080` | user `admin`, password `KC_BOOTSTRAP_ADMIN_PASSWORD` in `.runtime/keycloak.env` | volume `firefly-baton_keycloak-data` |

Both listen on `127.0.0.1` only. Set `BATON_POSTGRES_PORT` or `BATON_KEYCLOAK_PORT` to use other host ports.

## Secrets

No secret is committed. `tools/compose_secrets.py` generates random passwords into `.runtime/`, which git
ignores, with permissions for your user only. It keeps existing files, because PostgreSQL and Keycloak keep the
password they first started with; `--force` replaces them, after `down --volumes`.

## See also

[Repository layout](../../docs/architecture/layout.md) · [MCP authorization with Keycloak](../../contracts/mcp-auth.md)
