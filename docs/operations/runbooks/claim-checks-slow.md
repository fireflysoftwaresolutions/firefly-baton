# Claim checks are slow

Use this runbook when one-path claim checks take longer than their 200 ms budget at p99 (NFR-1).

## Detection

- The alert `BatonClaimChecksSlow` fires when the p99 of one-path checks, read from
  `baton_claim_check_duration_seconds` (`operation="check"`, `paths="1"`) across the replicas, stays over 200 ms for
  5 minutes. The histogram counts every claim check and claim request the claim service answers, from the REST API,
  hook events and MCP, by operation and by number of paths (`1`, at most `1000`, at most `10000`).
- See which replicas are slow, and whether larger checks and claim requests slowed down with them:

  ```promql
  histogram_quantile(0.99, sum by (instance, operation, paths, le) (rate(baton_claim_check_duration_seconds_bucket[5m])))
  ```

- Compare with the request rate: `sum(rate(baton_claim_check_duration_seconds_count[5m]))`.

## Impact

- Every hook waits longer before an edit or a commit. A client that waits past its own budget (1.5 s for each batch
  of a push) takes baton for unreachable and works uncoordinated for 30 seconds, so edits go unchecked.
- No answer is wrong: a slow check decides as a fast one does.

## Steps

1. Look at the replicas' CPU. A replica whose workers use every CPU it has is at its capacity: add workers or
   replicas (ADR 0057 sizes a replica at 4 workers on 4 vCPUs, about 330 one-path checks a second), or shed the
   heaviest automation.
2. Look at the database: slow statements and waits in `pg_stat_activity`, and the live lock (see
   [The live lock saturates](live-lock-saturated.md)). If PostgreSQL is failing over, follow
   [PostgreSQL down or failing over](postgresql-down.md).
3. If one source's checks are slow and others are not, count its live claims whose patterns start with a wildcard
   (`**/…`, `*.md`): every check reads those whose first segment can match the first folder of a checked path, and
   thousands of them make each check map thousands of claims.

## Verification

1. The p99 query in Detection reads under 0.2 for 10 minutes, and the alert resolves.
2. Clients stop reporting baton unreachable (`baton doctor` on a member's machine).

## See also

[Architecture overview: performance budgets](../../architecture/overview.md#performance-budgets)
