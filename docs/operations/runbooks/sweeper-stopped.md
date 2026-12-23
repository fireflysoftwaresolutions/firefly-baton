# The sweeper stopped

Use this runbook when claims whose lease or maximum hold ended are not expired within seconds.

## Detection

- The alert `BatonClaimExpiryLag` fires when `baton_claim_expiry_lag_seconds` stays over 5 for a minute on any
  replica. The metric is how long the oldest ended claim has waited for that replica's sweeper, and it grows by a
  second each second the sweeper does not pass; it reads `NaN` until the sweeper's first pass on the replica.
- Confirm by hand, counting granted claims past their maximum hold:

  ```sql
  SELECT count(*) FROM baton.claims WHERE state = 'granted' AND hold_until < now() - interval '5 seconds';
  ```

  More than 0 for longer than a minute means no sweeper runs.
- The replicas' logs show `claim sweep failed` or `claim sweep of a scope failed`.

## Impact

- Waiting requests are promoted late, and the claims map shows claims that have ended.
- No decision is wrong: every grant still expires ended claims lazily before it decides.

## Steps

1. Read the replicas' logs for the sweep's error and fix its cause (often the database: see
   [PostgreSQL down or failing over](postgresql-down.md)).
2. The sweeper runs every second on every replica; if no replica runs it, restart one replica to restart its
   scheduler.

## Verification

1. The query in Detection returns 0.
2. The logs show no new sweep error for 5 minutes.

## See also

[The database clock jumps](database-clock-jump.md)
