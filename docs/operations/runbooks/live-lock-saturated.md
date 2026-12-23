# The live lock saturates

Use this runbook when commits slow down because every writing transaction waits for the live lock.

## Detection

- Writes get slower across every project at once; the hook round trip and claims go past their budgets.
- Transactions wait for the live lock, `pg_advisory_xact_lock(hashtextextended('baton:live', 0))`, which every
  writing transaction takes at commit to get its journal position:

  ```sql
  SELECT count(*) AS waiting FROM pg_locks
   WHERE locktype = 'advisory' AND NOT granted
     AND ((classid::bigint << 32) | objid::bigint) = hashtextextended('baton:live', 0);
  ```

  A count that stays higher than the number of replicas means the lock is the bottleneck.

## Impact

- Every change waits longer; at the limit, requests run into `statement_timeout` (5 seconds for `baton_app`) and
  answer `503`. Nothing is lost: a change either commits with its journal entry or not at all.

## Steps

1. Find long writing transactions that hold the lock:

   ```sql
   SELECT pid, now() - xact_start AS open_for, left(query, 80) FROM pg_stat_activity
    WHERE datname = 'baton' AND backend_xid IS NOT NULL ORDER BY xact_start LIMIT 10;
   ```

2. Shed load: pause bulk work (imports, backfills) and ask the heaviest automation to slow down.
3. If one transaction holds the lock for seconds, cancel it (`SELECT pg_cancel_backend(<pid>)`); its client retries.
4. If the load is more than one lock can carry, record it for the next release: the per-organization lock key
   is the planned next step (ADR 0007).

## Verification

1. The waiting count returns to 0 or 1 between commits.
2. Claims and hook answers are back within their budgets.

## See also

[Architecture overview: performance budgets](../../architecture/overview.md#performance-budgets)
