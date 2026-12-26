# ADR 0038: Published performance budgets, load tests, checked query plans, and caches with exact invalidation

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** the developer (design v9, R53) and the tech lead (Morpheus), D83, D84; designed by the Software
  architect (The Architect); the Performance analyst (The Merovingian), the Release engineer (Link) and the Database
  engineer (Dozer) consulted at their next steps
- **Applies:** R53, D83, NFR-1 to NFR-3, NFR-6, NFR-13
- **Amends:** [ADR 0028](0028-pyfly-native-implementation.md) (what pyfly `cache` may hold)

## Context

baton must publish performance budgets per path, load test at the NFR-6 scale, check query plans, cache only with
exact invalidation, keep payloads minimal, and profile every path that misses its budget before it ships (R53).

## Decision

1. **The budget table** ([overview.md](../architecture/overview.md#performance-budgets)) is normative: each row names
   the path, its percentile targets, its payload ceiling and the test that measures it. A budget change is a
   contract change with a reason.
2. **Load tests at NFR-6 scale** (`e2e/perf/`): six scenarios run nightly on the default branch and on every release
   candidate, not on pull requests (D83): steady state, the check burst, a grant storm, the live stream fan-out,
   `as_of` reads over a year of history, and MCP chat agents. A missed budget on a release candidate blocks the
   release unless a profile and a fix or the Product owner's waiver are attached (R53.5).
3. **Query plans.** The hot queries of data-model.md are captured with `EXPLAIN (FORMAT JSON, COSTS OFF)` against a
   seeded database in CI; the normalized plan shape (node types, index names, join order) is compared with the
   committed one, and a change fails until the Database engineer reviews and records it (R53.3).
4. **Caches with exact invalidation (R53.4).** Only what the cache map allows is cached: compiled schema validators
   per registry reference (immutable, never invalidated), the effective policy per project, the lesson recall set
   per project, and token validation for 2 seconds (ADR 0009). The mutable entries are pyfly `@cacheable` over
   `TransactionAwareCache`, evicted after commit on the writer's replica and on every other replica by `NOTIFY
   baton_cache` with the key, and each entry stores the journal position it was read at: a read that must reflect a
   write acknowledged at position N (the client sends `Baton-Min-Position: N`) bypasses an entry older than N. Claim
   state, sessions and anything a grant decides on are never cached (NFR-7).
5. **Minimal payloads.** List answers carry summaries; details on demand. MCP tool answers stay within their
   character budgets (text part at most 6,000 characters, the board and briefing within R38.12), and each MCP tool's
   budget is in its `x-baton.budget` field (mcp-tools.json).
6. **Profiles.** A path over budget ships only with a profile (py-spy or pyfly observability spans, and the query
   plans) attached to the release check (R53.5).

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. Budgets as a normative table, nightly and release-candidate load tests, plan shapes in CI, a cache map with NOTIFY eviction and position-stamped entries (chosen) | Measured where it matters; CI time per pull request unchanged | **Chosen** (D83) |
| B. Load tests on every pull request | Earlier signal, but multiplies CI time against the one-run-per-push rule | Rejected (D83) |
| C. A shared cache (Redis) | Cross-replica hits, but another stateful system and its own invalidation race | Rejected for v1 |
| D. Caching claim state for checks | Faster checks, but a stale grant breaks mutual exclusion | Rejected (NFR-7) |

## Consequences

- `Baton-Min-Position` joins the request headers; every answer carries `Baton-Journal-Position`, so a client that
  wrote at N reads its own write.
- The Release engineer adds the nightly performance job and the plan-shape check; the Performance analyst owns the
  scenarios and the profiles.
