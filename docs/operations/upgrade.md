# Upgrade a deployment

This guide moves a baton deployment to a newer release: the database's migrations first, then the server replicas
one at a time, without stopping the service. A deployment of a build from before the first release is the one
exception: it stops its replicas before the migrations
([From a build before the first release](#from-a-build-before-the-first-release)).

## How upgrades work

- **Migrations only move forward.** A release adds migrations and never changes one that ran, and no migration
  takes a database back: to go back, restore a backup.
- **The server never changes the schema.** Only the migration job does, as `baton_owner`; that credential never
  reaches the server's environment.
- **A replica checks the revision.** Readiness fails while the database's migrations are behind the replica's code,
  so the load balancer sends no requests to a replica that is too new for its database.
- **Old replicas of a release stay ready on a migrated database** while you replace them: a database ahead of a
  replica's code leaves it ready, because schema changes follow expand, migrate, contract across releases. A build
  from before the first release does not: revision `0089` removes columns it still reads.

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

### From a build before the first release

A build from before the first release still reads each member's copy of the sign-in issuer and subject, which
revision `0089` removes: once `0089` has run, that build cannot read members. This one time, upgrade in this order:

1. **Stop every replica of the earlier build before you run the migrations.** The service is down from then until
   the first replica of the new release is ready.
2. **Run the migrations** as [Run the migrations](#1-run-the-migrations) says. Before it removes anything, `0089`
   links each member that has a sign-in subject to its identity of the deployment provider. If it cannot link some
   of them, it removes nothing and stops with an error that names up to ten of them, such as:

   ```text
   organization 0193e0c4-…: 2 members with a sign-in subject and no identity of the deployment provider (members 0193e0c5-…, 0193e0c6-…); link or correct them, then run alembic upgrade again
   ```

   A member it cannot link has a subject without an issuer, an issuer longer than 500 characters or a subject
   longer than 255, or a subject that another member's identity already holds. Link or correct those members, then
   run `alembic upgrade head` again: it removes nothing until it can link every member. Until the migrations
   finish, the service stays down, so plan the time to fix members into the upgrade's window.
3. **Start the replicas of the new release** ([Replace the replicas](#3-replace-the-replicas-one-at-a-time)); no
   old replica is left to stop.

Like `0046`, `0089` waits for a moment when no request uses `members`, and after 30 seconds of a busy table it stops
with `revision 0089 found members busy for 30 seconds; run alembic upgrade again`: run it again.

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
