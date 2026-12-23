# The LISTEN connection is lost

Use this runbook when a replica's dedicated LISTEN connection to PostgreSQL drops and does not come back.

## Detection

- Each replica holds one connection whose last statement is a `LISTEN`; a replica without one cannot hear commits:

  ```sql
  SELECT client_addr, backend_start, left(query, 40) FROM pg_stat_activity
   WHERE datname = 'baton' AND usename = 'baton_app' AND query ILIKE 'LISTEN %';
  ```

  The query returns one row per running replica.
- The alert `BatonListenConnectionDown` fires when a replica's `baton_live_listen_down_seconds` is more than 5; the
  metric is 0 while the connection listens. Its `instance` label names the replica.
- Readiness of that replica fails at the same moment: its `ListenReadiness` component is `DOWN` with
  `down_seconds`, and the load balancer moves its readers away.

## Impact

- The replica's live streams and caches fall behind: consoles and hooks on that replica see changes late.
- Changes themselves are not affected: every write still commits and is journaled.
- Not built yet: a 1-second poll that covers the gap while the connection is down. Until it is, a replica catches
  up only when the connection is back.

## Steps

1. The replica reconnects by itself within about a second and re-reads the events it missed. Wait 10 seconds and
   run the query again.
2. If it does not come back, check what refuses it: `max_connections` reached, a connection limit on `baton_app`, a
   rule in `pg_hba.conf`, or a transaction pooler in front of PostgreSQL (LISTEN needs a direct connection).
3. Fix the cause, or restart the replica if the cause is gone and the connection still does not return.

## Verification

1. The query in Detection returns one row per running replica.
2. A change made in the console reaches another console's board within a second.

## See also

[The live lock saturates](live-lock-saturated.md) · [Monitor a deployment](../monitor.md)
