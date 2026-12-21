# ADR 0007: Live fan-out with an ordered live-event table, LISTEN/NOTIFY and SSE

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus)

## Context

The console and the CLI receive presence, claim, queue, handoff, work item and journal events by server-sent events,
filtered by what the reader may see (R10.1). A reconnect with the last event id receives every missed event of the
last hour, in order, with none twice (R10.2). Events reach every replica within one second (R10.4, NFR-2). Agents
get their updates in hook answers and MCP tool answers, not by push (research correction accepted by the product
owner). pyfly's database event bus uses LISTEN/NOTIFY as a wake-up but its outbox guarantees no order.

## Decision

1. **`live_events` table.** Every writing transaction that produces a live-visible fact inserts one row per fact as
   its last statement: `id bigint` from a sequence, organization, project or null, CloudEvents `type`, subject,
   audience (a visibility key: project, member, organization admins), and the event JSON (at most 16 KiB). Rows
   live 2 hours.
2. **Commit order.** Before inserting, the transaction takes `pg_advisory_xact_lock(live_lock_key)` (one global key),
   so ids are allocated and committed in the same order and a reader that has seen id N will never later see a
   smaller id commit. The lock is held from the insert to the commit, under a millisecond. At v1 scale the global
   lock is far from saturated, and v1 keeps one global key. The next step, before logical decoding, is a key per
   organization (`hashtextextended('baton:live:' || org_id, 0)`) with each replica's reader keeping one cursor per
   organization, since order matters only within an organization's stream; past that, logical decoding ordered by
   LSN replaces the lock. Neither step changes the stream contract.
3. **Wake-up.** The same transaction runs `NOTIFY baton_live, '<org_id>:<last id>'` (about 60 bytes, far below the
   8,000-byte payload limit; the payload carries no data). Each replica holds one dedicated `LISTEN` connection; on
   a notification it reads `WHERE id > last_seen ORDER BY id LIMIT 500` and fans out to its connections. A 1-second
   poll covers lost notifications and a reconnecting listener.
4. **SSE.** `GET /v1/stream` with `Last-Event-ID`; `id:` is the live event id, `event:` the CloudEvents type,
   `data:` the CloudEvent JSON ([events.md](../../contracts/events.md#live-stream)). A gap older than the table's
   retention answers one `baton.stream.reload` event. A comment line every 15 seconds keeps proxies open. Filters by
   project and type are query parameters; authorization is applied per event at fan-out.
5. **Presence volume.** Heartbeats produce no live events; session state changes do (active, idle, stale, ended),
   and a `presence.digest` event per project every 30 seconds carries the last-seen times of its live sessions.
6. **Agents.** A session's pending notices (a grant from the queue, a break, a lease warning, a handoff, a request)
   are kept in `session_notices` and returned, once, in the next hook answer or MCP tool answer of that session.

## Options considered

| Option | Order and replay | Latency | Moving parts | Verdict |
| --- | --- | --- | --- | --- |
| A. Ordered `live_events` plus NOTIFY wake-up plus SSE (chosen) | Gap-free cursor | Sub-second | One table, one listener per replica | **Chosen** |
| B. pyfly outbox relay as the SSE source | At-least-once, unordered | Sub-second | Existing | Rejected: R10.2 needs order and no duplicates |
| C. NOTIFY carrying the event | No replay; 8,000-byte limit | Lowest | Least | Rejected |
| D. Redis or NATS pub/sub | Replay needs streams | Low | A new stateful system | Rejected for v1 |
| E. Logical decoding (pgoutput) | Commit order by LSN | Low | Replication slot management | Later, if the per-organization lock saturates |
| G. One live lock per organization | Gap-free per organization; readers keep a cursor per organization | Sub-second | One key per organization | Next, at the hosted multi-organization target (data design review) |
| F. WebSockets | Bidirectional | Low | Proxies, auth on upgrade | Rejected: the stream is one-way; SSE works with cookies and reconnects natively |

## Consequences

- Writers pay one global lock at commit; the lock order puts it last ([overview](../architecture/overview.md#cross-cutting-rules)).
- A replica keeps one extra database connection for LISTEN, outside the pool.
- MCP clients learn of changes on their next call; the MCP App polls its board tool every 10 seconds while visible (D29).

## Changelog

- **2026-12-21:** v1 keeps the global live lock; the per-organization key is named as the step before logical
  decoding (Database engineer's data design review).

> **Amended by [ADR 0036](0036-time-travel-with-history-tables-and-journal-positions.md)** (2026-12-21): the live lock also allocates the journal position (`baton_commit_position()`) before the live events.
