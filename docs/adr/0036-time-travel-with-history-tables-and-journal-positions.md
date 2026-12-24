# ADR 0036: Time travel: history tables kept by triggers, journal positions as the time axis, `as_of` reads

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** the developer (design v9, R51) and the tech lead (Morpheus), D80, D81, D84; designed by the Software
  architect (The Architect); Database engineer (Dozer) and Backend engineer (Tank) consulted on the lock order;
  Frontend engineer (Trinity) informed
- **Applies:** R51, D80, D81, OQ-57, OQ-61
- **Amends:** [ADR 0004](0004-state-tables-and-hash-chained-journal.md) (transactions and positions),
  [ADR 0007](0007-live-fan-out-listen-notify-sse.md) (the live lock allocates the position),
  [ADR 0016](0016-personal-data-erasure-and-retention.md) (erasure and retention of history)

## Context

Every state must be readable as of any past moment (R51.1): claims, sessions and presence, work items, plans, notes,
policies, handoffs, runs and steps, results and approvals, members, devices and tokens, through `as_of` (a time or a
journal position) on every read of the API, MCP, the CLI and the console, with the journal position each answer
reflects. The tech lead's decision D80 chose history tables kept by triggers in the same transaction, the journal
position as the time axis, and the journal as the proof. Two replicas must answer the same `as_of` read the same
(R50.3).

Forces:

- **Requirements:** a future time or a position past the head is refused (R51.2); a record read before it existed
  answers 404 (R51.3); erased personal data never comes back (R51.4); moments older than retention are refused with
  the oldest kept (R51.5); D51's limits on others' history apply (D81); today's permissions decide what a past moment
  shows (OQ-61); writes with `as_of` are refused (R51.8).
- **What must not change:** one transaction per command, the lock order with the live lock last, state tables as
  the source of current reads (ADR 0004), the hook budget.
- **Constraints:** PostgreSQL 17 (no system-versioned tables; `transaction_timeout` exists since 17); journal
  entries are hashed before commit, so they cannot hold a value assigned at commit; tenant RLS makes range and GiST
  operators non-leakproof, so `as_of` filters must be btree-friendly.

## Decision

1. **A journal position per writing transaction.** Every transaction that changes state calls
   `baton_commit_position()` as its last statement, inside the live lock it already takes (ADR 0007): it allocates
   the next value of `journal_position_seq` and inserts one `journal_transactions` row (`position`, the transaction's
   `txn` uuid from `baton.txn`, `committed_at = greatest(clock_timestamp(), previous committed_at)`). Because the lock
   is held to the commit, positions are in commit order across the deployment, and a reader that sees position N sees
   every position below it. Journal entries record their transaction's `txn`; their position is that row's. The
   function refuses a transaction older than 30 seconds (`clock_timestamp() - now()`), which `transaction_timeout`
   also enforces for the server's role, so a row's start time and its position never disagree by more than that.
2. **History tables written by triggers.** Each tracked state table `t` has `t_history` with the same columns plus
   `sys_from_txn`, `sys_from_at`, `sys_to_txn`, `sys_to_at`. The state row carries `sys_from_txn` and `sys_from_at`
   (set by a `BEFORE` trigger when a tracked column changes). An `AFTER UPDATE OR DELETE` trigger copies the old
   version into `t_history` with `sys_to_txn = baton.txn` and `sys_to_at = now()`, unless the old version was
   written by the same transaction (no zero-length versions). Volatile columns that are not journaled (heartbeat
   times, a session's lease end, the claim map's last-seen) are not tracked: changing only them writes no history,
   and `as_of` answers leave them out.
3. **`as_of` reads.** `as_of` is a journal position (an integer) or an RFC 3339 time, which resolves to the greatest
   position with `committed_at` at or before it. A read at position P runs in one `REPEATABLE READ READ ONLY`
   transaction and returns, for each table, the current rows with `position(sys_from_txn) ≤ P` and the history rows
   with `position(sys_from_txn) ≤ P < position(sys_to_txn)`. The start and end times prefilter the candidates on
   btree indexes (`sys_from_at ≤ committed_at(P)` and `sys_to_at > committed_at(P) − 30 s`), and only rows inside
   that 30-second window need the position lookup. Every read answers `Baton-Journal-Position` (the head position for
   a current read) and, for `as_of`, `Baton-As-Of` with the resolved time; MCP answers carry `journal_position`.
4. **Refusals.** A future time or a position past the head answers 422 `as-of-in-future`; a moment older than the
   oldest kept position answers 422 `as-of-before-retention` with `oldest_as_of`; a record that did not exist answers
   404 with `did_not_exist_as_of`; a write with `as_of` answers 400 `as-of-on-write`. A time resolution is final once
   the time is more than 10 seconds old; for a more recent time the answer names the position it used, and repeating
   the read with that position is exact.
5. **Permissions are today's.** A past moment shows only what the reader may see now (OQ-61); other members'
   sessions and presence that ended more than 24 hours before the read need the admin or auditor role and
   `X-Baton-Access-Reason`, journaled as `access.member_history_read` (D51, D81).
6. **The journal is the proof.** History rows are never updated by the server: `baton_app` has `SELECT` and
   `INSERT` only on history tables, and the journal's mutation guards apply. `baton verify state` compares the state
   and history at a position with the journal's fold ([ADR 0035](0035-determinism-and-state-verification.md)).
7. **Retention and erasure.** History tables are partitioned by month of `sys_to_at` and dropped with the journal's
   partitions past retention; the oldest kept moment is the oldest kept position. Cleanup that removes ended rows
   from a state table (claims after 30 days) is itself a journaled change, so `as_of` before the cleanup still finds
   the row in history. Erasure pseudonymizes a member's personal columns in the history rows in the same definer
   function and transaction as the state rows, and texts are shared by id, so an erased text is erased in every
   version (R51.4).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../architecture/diagrams/time-travel-dark.svg">
  <img src="../architecture/diagrams/time-travel-light.svg" alt="A command changes state rows; triggers copy each old version into its history table; the journal entry is appended; at the end, under the live lock, the transaction gets the next journal position. An as_of read resolves a time to a position and reads current and history rows valid at that position." width="100%">
</picture>

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. History tables by triggers, positions allocated under the live lock, a transaction table mapping each transaction to its position (chosen) | Exact, cheap writes (one more row under the lock), btree-friendly reads; a 30-second transaction ceiling | **Chosen** (D80) |
| B. Rebuild every past state from the journal on demand | No new tables, but every `as_of` read replays history; breaks the read budgets | Rejected by D80 |
| C. Event sourcing (pyfly `eventsourcing`) | Natural time travel, but replaces the state tables and doubles the journal's role | Rejected by D80 ([`pyfly-native.md`](../architecture/pyfly-native.md)) |
| D. Positions stamped into history rows at commit (deferred triggers or updates) | Reads need no position lookup, but history inserts or updates run under the global live lock | Rejected: longer global lock hold |
| E. `tstzrange` validity columns with GiST indexes | Idiomatic temporal SQL, but range operators are not leakproof under RLS, so the indexes are not used | Rejected |
| F. Time (not position) as the axis | Familiar, but two transactions in the same microsecond, and start times out of commit order, make answers ambiguous | Rejected: time resolves to a position |

## Threats

Pending the Security engineer's review.

| Entry point | Threat | Mitigation |
| --- | --- | --- |
| Every read with `as_of` | Information disclosure: rebuilding a colleague's working day (DPIA R1) | D51's limits with the access reason, journaled (D81) |
| History rows | Resurrection of erased personal data | Erasure rewrites the history rows in the same definer function |
| History tables | Tampering by a database operator | Insert-only grants, mutation guards, state verification against the journal, positions in checkpoints |
| Past moments after a permission change | Reading what one could see then but not now | Today's permissions decide (OQ-61) |

## Consequences

- Every tracked table gains two columns and a history table with a trigger pair; data-model.md lists them, their
  indexes and their retention.
- Writers pay one `journal_transactions` insert under the live lock and one history insert per changed row outside
  it; `as_of` reads have their own budget ([ADR 0038](0038-performance-budgets-and-caches.md)).
- The console's board, claims map, item, run and trace get a time control (R51.7); while it shows the past it says
  "As of Dec 20, 17:00 (journal position 1,204,330)" and offers no action.
- Long data migrations that change tracked rows run in batches under 30 seconds, each journaled.
- A past-moment run read (getRun with `as_of`) answers the run and its steps as they stood, but the details beside
  each step are read as they are now: its last checkpoint, and for a step its playbook defines, its needs, the marks
  of its results and its results. Checkpoints are insert-only rows (no history table); a step's checkpoints as of a
  moment are listed by `listStepCheckpoints` with `as_of`, which keeps those recorded by that position. Only whether
  the run's pinned playbook version was withdrawn is read as of the moment.

## Changelog

- **2026-12-24:** a past-moment getRun reads its steps' details, the last checkpoint included, as they are now; the
  step's checkpoint list is the read for a past moment.
