# A migration is stuck or failed

Use this runbook when `alembic upgrade head` hangs, fails, or a release starts against a database that is behind.

## Detection

- The migration job fails or runs far longer than in the release's rehearsal.
- Readiness fails on every replica of the new release while the database's migrations are behind the code: the
  `SchemaReadiness` component is `DOWN`. Check the revision by hand:

  ```bash
  cd packages/server
  PYFLY_DATA_RELATIONAL_URL='postgresql+asyncpg://baton_owner:…@db.example.internal:5432/baton' uv run alembic current
  ```

  The answer must end with `(head)`.

## Impact

- New code against an old schema fails on the first statement that needs the new columns or tables.
- A migration waiting on a lock holds every statement queued behind it.

## Steps

1. Find what the migration waits for, as an admin:

   ```sql
   SELECT pid, wait_event_type, state, now() - query_start AS running, left(query, 80)
     FROM pg_stat_activity WHERE datname = 'baton' AND state <> 'idle' ORDER BY query_start;
   ```

2. If a long transaction blocks it, end that transaction (`SELECT pg_cancel_backend(<pid>)`) and let the migration
   go on.
3. If a revision failed, read its error, fix the cause and run `alembic upgrade head` again: revisions are
   forward-only, so roll forward with a new revision when the fix is in the schema. Never edit an applied revision.
   The error `revision 0046 found its tables busy for 30 seconds; run alembic upgrade again` needs no fix: run
   `alembic upgrade head` again at a time of low traffic.
4. Keep the old release's replicas running until the migration is at head: the expand step keeps them working.

## Verification

1. `alembic current` prints the newest revision with `(head)`.
2. Readiness answers `200` on every replica of the new release.

## See also

[Upgrade a deployment](../upgrade.md) · [The PostgreSQL guide](../../../deploy/postgres/README.md)
