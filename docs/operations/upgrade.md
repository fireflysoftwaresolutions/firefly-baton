# Upgrade a deployment

This guide moves a baton deployment to a newer release: the database's migrations first, then the server replicas
one at a time, without stopping the service.

## How upgrades work

- **Migrations only move forward.** A release adds migrations and never changes one that ran, and no migration
  takes a database back: to go back, restore a backup.
- **The server never changes the schema.** Only the migration job does, as `baton_owner`; that credential never
  reaches the server's environment.
- **A replica checks the revision.** Readiness fails while the database's migrations are behind the replica's code,
  so the load balancer sends no requests to a replica that is too new for its database.
- **Old replicas stay ready on a migrated database** while you replace them: a database ahead of a replica's code
  leaves it ready, because schema changes follow expand, migrate, contract across releases.

## Before you begin

- Read the release's section of the [CHANGELOG](../../CHANGELOG.md).
- Verify the new image: [Install and verify the server image](install-the-server-image.md).
- Take a fresh base backup, or check that last night's finished: [Back up and restore](back-up-and-restore.md).

## 1. Run the migrations

From a checkout of the new release's tag, as `baton_owner` (or with your release's migration job):

```bash
cd packages/server
PYFLY_DATA_RELATIONAL_URL='postgresql+asyncpg://baton_owner:…@db.example.internal:5432/baton' uv run alembic upgrade head
```

Or from the new release's server image:

```bash
export PYFLY_DATA_RELATIONAL_URL=<the same baton_owner URL as in the commands above>
docker run --rm --env PYFLY_DATA_RELATIONAL_URL --entrypoint alembic \
  ghcr.io/fireflysoftwaresolutions/firefly-baton-server:<version> upgrade head
```

From a release before revision `0046`, which adds organization sign-in, run the migrations at a time of low traffic.
`0046` changes 10 tables that hold rows, among them `organizations`, `team_members`, and the console's sign-in
tables, and it waits for a moment when no request is using any of them. Requests wait for it less than a second
once it has them. Under steady traffic it can find them busy for 30 seconds and stop with this error:

```text
revision 0046 found its tables busy for 30 seconds; run alembic upgrade again
```

Nothing is lost: the database stays at the last revision that completed, and the old replicas keep serving. Run
`alembic upgrade head` again, at a quieter moment if the error repeats.

## 2. Check the revision

```bash
PYFLY_DATA_RELATIONAL_URL='postgresql+asyncpg://baton_owner:…@db.example.internal:5432/baton' uv run alembic current
```

It prints the newest revision with `(head)`, such as `0065 (head)`.

From the image: `docker run --rm --env PYFLY_DATA_RELATIONAL_URL --entrypoint alembic ghcr.io/fireflysoftwaresolutions/firefly-baton-server:<version> current`.

## 3. Replace the replicas one at a time

Start a replica of the new image, wait until it is ready, then stop one old replica, and repeat. On `SIGTERM` a
replica:

1. fails readiness at once and ends its live streams, so readers reconnect to another replica;
2. keeps serving for the drain delay, 5 seconds by default (`baton.shutdown.drain-delay`), while the load balancer
   moves away;
3. stops accepting, finishes its open requests within 30 seconds, and stops.

The replica's supervisor tells each of its workers the stop. A second `SIGTERM` during those steps stops every
worker at once: each closes the requests it still holds, and the replica exits within 2 seconds.

Ctrl+C in a terminal reaches the workers as well as the supervisor. On Linux and macOS the workers take it from the
supervisor alone, so one Ctrl+C stops the replica without draining and lets its open requests finish, and a second
one stops it at once. A worker takes `SIGINT` only from its supervisor: to stop one worker, send it `SIGTERM`. On
Windows each worker takes the console's Ctrl+C itself as well as its supervisor's, so the first Ctrl+C closes the
open requests.

Clients retry their idempotent requests on another replica, so people and agents see no error.

From a release before revision `0063`, which keys each agent by its person, host, and device, replace the replicas
right after the migrations. Once `0063` ran, a replica of the older version cannot register a new agent, and a
session it starts on a device the person's agent was never on stays with the agent it found. Agents and sessions
that exist keep working.

## 4. Check the deployment

```bash
curl -s https://baton.example.org/v1/meta
```

The answer names the new `version`. Then check readiness on each replica, and watch the alerts for an hour; see
[Monitor a deployment](monitor.md).

## If a migration stops

A migration that fails leaves the database at the last revision that completed, and the new replicas stay unready.
Follow the runbook [A migration is stuck](runbooks/migration-stuck.md).

## See also

[Release a version](release.md) · [Deploy baton](deploy.md) · [Back up and restore](back-up-and-restore.md) ·
[Resilience](../concepts/resilience.md)
