# PostgreSQL down or failing over

Use this runbook when the database stops answering, or while a managed PostgreSQL fails over to its standby.

## Detection

- Readiness fails on every replica at once: `http://<replica>:9090/actuator/health/readiness` answers `503`.
- Changes answer `503` with the problem type `unavailable`; reads that need the database fail the same way.
- Hooks report fail-open warnings, and `baton status` on a device shows an outage and a growing buffer.

## Impact

- No change is accepted while PostgreSQL is down; no change acknowledged before it went down is lost (commits are
  synchronous).
- Clients keep working uncoordinated: hooks fail open by default and buffer their events for replay.
- Live streams end; consoles reconnect when a replica is ready again.

## Steps

1. Confirm that PostgreSQL itself is down, not the network between the replicas and it:

   ```bash
   pg_isready --host=db.example.internal --port=5432 --dbname=baton
   ```

2. On a managed service, follow its failover; the replicas reconnect to the same address without a restart.
3. On your own host, read the PostgreSQL log for the reason it stopped (disk full: see
   [Disk full on the database host](database-disk-full.md)) and start it again.
4. If the host or its data is lost, restore instead: see [A restore is needed](restore.md).
5. Leave the replicas running: each one reconnects its pool and its LISTEN connection by itself.

## Verification

1. Readiness answers `200` on every replica.
2. A change goes through, for example `baton task add "Check the database is back" --project <key>`.
3. Devices drain their buffers: `baton status` shows no outage and an empty buffer within a few minutes.
4. Verify each project's journal: `baton journal verify --project <key>` prints `verified`.

## See also

[A replica crashes](replica-crash.md) · [A restore is needed](restore.md) · [Operations guide](../../operations.md)
