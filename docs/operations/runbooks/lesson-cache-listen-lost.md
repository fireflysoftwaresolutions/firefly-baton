# The lesson cache's LISTEN connection is lost

Use this runbook when a replica's lesson cache stops hearing lesson changes: its dedicated LISTEN connection to
PostgreSQL drops and does not come back. The live stream's connection is another one, with its own runbook,
[The live stream's LISTEN connection is lost](listen-connection-lost.md).

## Detection

- No metric, alert or readiness check covers this connection: the replica stays ready, and its live streams work.
  What you notice is a lesson an author added, changed or retired that briefly reads as before on other replicas.
- Each replica holds one lesson cache connection whose last statement is `LISTEN "baton_lessons_changed"`:

  ```sql
  SELECT client_addr, backend_start FROM pg_stat_activity
   WHERE datname = 'baton' AND usename = 'baton_app' AND query ILIKE 'LISTEN %baton_lessons_changed%';
  ```

  The query returns one row per running replica; a replica missing from it has lost the connection.

## Impact

- Until the connection is back, a lesson change made on another replica reaches this replica's agents and briefings
  only when its cached lessons expire, 60 seconds at most after they were read. A change made on this replica is seen
  here at once.
- When the connection comes back, the replica empties every organization's cached lessons, since it may have missed
  changes: the next read of each organization's lessons goes to the database.
- Nothing else is affected: lessons are stored and journaled as usual, and the live stream, readiness and sign-in do
  not depend on this connection.

## Steps

1. The replica reconnects by itself within about a second. Wait 10 seconds and run the query in Detection again.
2. If its row does not come back, check what refuses the connection: `max_connections` reached, a connection limit on
   `baton_app`, a rule in `pg_hba.conf`, or a transaction pooler in front of PostgreSQL (LISTEN needs a direct
   connection). The same cause often takes the live stream's connection too: check it with its runbook.
3. Fix the cause, or restart the replica if the cause is gone and the connection still does not return.

## Verification

1. The query in Detection returns one row per running replica.
2. A lesson retired in the console stops appearing in another replica's briefing at once, not a minute later.

## See also

[The live stream's LISTEN connection is lost](listen-connection-lost.md) · [Monitor a deployment](../monitor.md)
