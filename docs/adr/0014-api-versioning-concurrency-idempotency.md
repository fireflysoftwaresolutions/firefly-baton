# ADR 0014: Path versioning, ETag and If-Match, persisted idempotency keys, cursor pages, problem details

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus)

## Context

The API has an OpenAPI 3.1 contract (R15.1), RFC 9457 problem details (R15.2), cursor pages of 50 by default and 500
at most (R15.3), idempotency keys whose replay returns the first answer for 24 hours and whose reuse with another body
answers 422 (R15.4), a path version kept 6 months after the next (R15.5), and no lost updates on items, note
sections and plans (R21.3, R23.4). Hooks retry on timeouts (EC-12). MCP tools and devkit's batch calls cannot always
send headers.

## Decision

1. **Versioning.** `/v1` in the path. Within v1 only additive changes: new operations, new optional fields, new
   enum values (clients must treat unknown enum values as "other"), new problem types. A breaking change ships as
   `/v2`; `/v1` then answers with `Deprecation` and `Sunset` headers for at least 6 months.
2. **Optimistic concurrency.** Versioned records (work items, note sections, plans, policies, delivery policies,
   initiatives, lessons, project records) carry `version` (integer). `GET` returns `ETag: "<version>"`; `PATCH` and
   `PUT` require `If-Match` (428 without it) or a `base_version` body field (MCP and batches); a stale version
   answers 412 with the problem type `stale-version` and the current representation in the `current` member.
   Note sections each have their own version (R21.2).
3. **Idempotency.** Every mutating operation accepts `Idempotency-Key` (1 to 200 visible ASCII characters; MCP
   tools take `idempotency_key`). baton stores `(org, principal, key)` with the method, the route template, the
   SHA-256 of the canonical request body, the status and the response body **in the same transaction as the
   mutation**, for 24 hours. A replay returns the stored answer with `Idempotency-Replayed: true`; another body
   answers 422 `idempotency-key-reuse`; a concurrent duplicate waits on the key's row and then replays. pyfly's
   cache-based `IdempotencyWebFilter` is not used, because it caches after the commit and does not compare bodies.
   The stored response never holds a token secret (C-DB-05): a replay of a token-issuing operation revokes the token
   issued under the key and returns a new one in the same shape ([ADR 0024](0024-agent-held-tokens-and-step-up.md), D54).
4. **Pages.** `?limit=` (default 50, at most 500) and `?cursor=` (opaque base64url of the last sort key and id);
   responses `{ "items": [...], "next_cursor": "…" | null }`; sorts are stable on `(sort key, id)`.
5. **Problem details.** `application/problem+json` with `type` = `https://baton.firefly.dev/problems/<slug>`,
   `title`, `status`, `detail`, `instance` (the request id), and extension members per type (`conflicts`,
   `allowed_transitions`, `current`, `holder`, `retry_after`, `errors`). The list of types is in
   [openapi.yaml](../../contracts/openapi.yaml) (`components.schemas.ProblemType`).
6. **Actions.** State transitions are `POST` on the resource with a colon action (`POST /v1/claims/{id}:release`)
   or on a transitions subresource for state machines with many events (`POST /v1/items/{id}/transitions`).

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| Header versioning (`Accept: …;version=1`) | Clean URLs, but invisible in logs and harder for hooks | Rejected |
| Last-write-wins on items and notes | Simple, but loses concurrent edits (EC-22) | Rejected |
| pyfly's cache idempotency filter | Ready, but not transactional, no body comparison | Rejected |
| Offset pagination | Simple, but unstable under inserts and slow at depth | Rejected |

## Consequences

- The idempotency table is written on every mutation; expired keys are deleted in batches every 10 minutes
  ([data-model.md](../architecture/data-model.md#live-events-notices-idempotency-keys)).
- SDK and CLI generate a key per logical operation (hook retries reuse it; the outage buffer stores it per event).

> **Amended by [ADR 0024](0024-agent-held-tokens-and-step-up.md)** (2026-12-21): token-issuing operations store no
> secret, and their replay re-issues the token (D54).
>
> **Amended by [ADR 0033](0033-schema-registry-and-versioned-definitions.md)** (2026-12-21): writes name the registry version they follow.
>
> **Amended by [ADR 0035](0035-determinism-and-state-verification.md)** (2026-12-21): every list declares its sort keys (`x-baton-sort`); operations without an idempotency key say why (`x-baton-idempotency`).
>
> **Amended by [ADR 0036](0036-time-travel-with-history-tables-and-journal-positions.md)** (2026-12-21): every read takes `as_of` and answers `Baton-Journal-Position`; `Baton-Min-Position` reads one's own write.
