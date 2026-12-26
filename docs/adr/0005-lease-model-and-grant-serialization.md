# ADR 0005: Lease classes, heartbeats, database clock, global fencing, per-scope advisory locks

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus); Backend engineer (Tank) consulted
- **Settles:** OQ-1; applies D6 and D8

## Context

Claims are leases with a time to live, renewed by heartbeats, ended at session end or expiry, with a fencing token
strictly greater than every earlier token of any overlapping resource (R4). Work item locks survive session end and
renew while their holder works on the linked branch (R24, D6). Hooks fire only on tool and turn events: an agent
that thinks for 12 minutes without a tool call sends nothing (OQ-1). Session end hooks are unreliable (Claude Code
1.5 s, Codex 1 s and at most 3 s, Antigravity none). Two replicas may receive conflicting requests at the same
moment; no two incompatible grants may ever overlap (NFR-7). At v1 scale 300 sessions hold up to 50,000 claims.

## Decision

### Lease classes

| Class | Resources | Lease end | Renewed by | Ends |
| --- | --- | --- | --- | --- |
| Session-bound | Paths, documents, named resources, activities | `LEAST(sessions.lease_end, claims.hold_until)` | Every heartbeat and every call of the session: `sessions.lease_end = now() + lease time` | Session end (released), lease end (expired), maximum hold (expired) |
| Member-bound | Work item locks | `claims.lease_end` (grant + lock time, default 8 h) | A heartbeat or call of any live session of the holder member in the project whose branch equals the lock's linked branch, at most once every 5 minutes per lock | Release, done, cancel, lease end (expired) |
| Handoff-carried | Any claim a pending handoff carries | `handoffs.expires_at` | Not renewed | Acceptance (transferred), decline or withdrawal (back to the sender's live session with a new token, else released), window end (expired) |

A session-bound claim stores no lease end of its own, so one heartbeat updates one `sessions` row instead of every
claim row. The lease time is the session project's policy value; it applies at the next renewal, and a renewal
never shortens a lease (`GREATEST(current, now() + lease)`), so no claim is cut short (R8.4). The maximum hold
(default 8 h, D8) applies to session-bound claims; work item locks have no total cap (architect's interpretation,
listed for the tech lead).

### Heartbeats (OQ-1)

The session-start hook starts one detached `baton heartbeat` process per host session. It finds the host process
by walking its ancestors to the host executable (`claude`, `codex`, the IDE's agent process), posts
`POST /v1/sessions/{id}/heartbeat` every 30 seconds with `activity: false`, and exits within one interval of the host
process ending, the session ending, the session token expiring or 12 hours. Hook, MCP and CLI calls of the session
also count (`activity: true`), and only those move a session from idle to active. It is not the offline daemon:
it holds no state, no cache and no claims.

### Database clock

Every lease decision uses PostgreSQL `now()` inside the deciding transaction: grant time, lease end, expiry checks.
Answers carry the lease end as a timestamp and as seconds remaining (R4.1); clients never compare clocks.

### Fencing

One PostgreSQL sequence `fencing_token_seq` (`bigint`, no cycle) for the whole deployment, `nextval` inside the grant
transaction. Grants of overlapping resources are serialized by the scope lock, so a later grant always draws a
larger number; non-overlapping grants may interleave, which R4.7 allows. A renewal keeps the token; a new grant, a
transfer, a return to the sender, an upgrade or a path extension by move keeps or draws as [claims.md](../architecture/claims.md#fencing)
specifies.

### Grant serialization

Every command that can change the granted set of a scope (request, release, expire, break, transfer, withdraw,
upgrade, promote waiters) runs in one READ COMMITTED transaction that first takes
`pg_advisory_xact_lock(scope_lock_key)` for each scope it touches, in ascending key order, with
`scope_lock_key = hashtextextended('baton:claim-scope:' || org_id || ':' || scope, 0)`. Scopes: one per git source
for paths, one per normalized document authority (scheme and host) for documents, one per kind and name for named
resources, one per work item and one per activity. Inside the lock it expires due claims of the scope (lazy expiry),
evaluates conflicts and the queue, writes, appends the journal entries and commits. Checks (read-only) take no lock
and evaluate expiry with `now()` in the query.

A sweeper (pyfly `@scheduled`, every second on every replica) finds due expiries through partial indexes, takes the
due rows with `FOR UPDATE SKIP LOCKED`, and runs the same expire-and-promote procedure per scope. Several replicas
sweep in parallel without double work; NFR-2's 5-second bound holds with one replica alive.

## Options considered

| Option | Correctness | Contention | Fit | Verdict |
| --- | --- | --- | --- | --- |
| A. Transaction-level advisory lock per scope, READ COMMITTED (chosen) | Correct when every writer takes the lock first, enforced by one module | Grants in one scope queue for milliseconds; other scopes in parallel | Safe with transaction poolers; ends with the transaction | **Chosen** |
| B. SERIALIZABLE transactions with the overlap check | Correct without discipline | Conflicting grants abort and retry; predicate locks on pattern checks raise false conflicts | Safe | Rejected: retry storms at 500 checks per second |
| C. Row locks on existing claims (`FOR UPDATE`) | Misses two first claims racing on an empty scope | — | — | Rejected |
| D. Session-level advisory locks as the leases | The lock is the lease; dies with a connection, breaks with poolers and failover; no journal | — | Poor | Rejected |
| E. An exclusion constraint on a range or pattern type | Correct for intervals, but glob overlap is not a GiST operator | — | — | Rejected; used for intervals elsewhere ([data-model.md](../architecture/data-model.md)) |
| Heartbeat: long leases without a background process | Simple | A crash blocks waiters for the whole lease | — | Rejected |
| Heartbeat: a per-device daemon | One process per machine | It is the deferred offline daemon (Won't in v1) | — | Rejected for v1 |
| Per-claim lease end renewed by each heartbeat | Simple model | 50,000 row updates every 30 s | — | Rejected for the session-lease indirection |

## Consequences

- The scope lock module (`coordination.application.scope`) is the only code allowed to change claim states; a test
  asserts every state-changing repository method requires an open scope.
- A session that sleeps keeps its claims until the lease end (10 minutes by default) even though it is stale after
  90 seconds; waiters wait at most that long.
- Session end hooks are an early release only; the lease is the real release path.
- The heartbeat process is a new moving part on the device; `baton doctor` reports whether it runs.

> **Amended by [ADR 0029](0029-parked-claims-after-an-accepted-handoff.md)** (2026-12-21): a fourth lease class,
> **parked**: the claims of a handoff accepted while the receiver has no active or idle coding session in the
> project are held by the receiver member with no session (`lease_end` = accept time + maximum hold) until their
> next coding session adopts them with new tokens, or they lapse (`handoff_window`). Accepts and coding session
> starts take a park key per member and project before the scope locks (D65).
>
> **Amended by [ADR 0031](0031-sources-resources-and-part-claims.md)** (2026-12-21): document parts and datasets are claimable resources with their own scopes; their claims are advisory.
>
> **Amended by [ADR 0040](0040-non-file-claims-in-chat-sessions.md)** (2026-12-21): a fifth lease class, `connector`, for non-file claims of connector sessions.
