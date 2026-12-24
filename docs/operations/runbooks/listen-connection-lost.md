# The live stream's LISTEN connection is lost

Use this runbook when the live stream's dedicated LISTEN connection of a replica drops and does not come back. A
replica holds a second one, for its lesson cache: when that one is lost, follow
[The lesson cache's LISTEN connection is lost](lesson-cache-listen-lost.md).

## Detection

- Each replica holds one live stream connection whose last statement is a `LISTEN` on a live channel; a replica
  without one cannot hear commits:

  ```sql
  SELECT client_addr, backend_start, left(query, 60) FROM pg_stat_activity
   WHERE datname = 'baton' AND usename = 'baton_app' AND query ILIKE 'LISTEN %'
     AND query NOT ILIKE '%baton_lessons_changed%';
  ```

  The query returns one row per running replica.
- The alert `BatonListenConnectionDown` fires when a replica's `baton_live_listen_down_seconds` is more than 5; the
  metric is 0 while the connection listens. Its `instance` label names the replica.
- Readiness of that replica fails at the same moment: its `ListenReadiness` component is `DOWN` with
  `down_seconds`, and the load balancer moves its readers away.

## Impact

- The replica's live streams fall behind by up to a second: a 1-second poll covers the gap while the connection is
  down, so its readers still get every event in order. Its token and console session caches hear no revocation and
  keep a cached caller for their 2 seconds at most.
- The replica is out of the load balancer while its readiness fails, so the other replicas take its readers.
- Changes themselves are not affected: every write still commits and is journaled.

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
