# ADR 0028: pyfly natively in every layer of the server

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** the developer and the tech lead (Morpheus), D85; designed by the Software architect (The Architect);
  Backend engineer (Tank), Senior engineer (Neo) and Database engineer (Dozer) consulted
- **Applies:** D85
- **Amends:** [ADR 0002](0002-pyfly-postgresql-uv-workspace.md), [ADR 0003](0003-modular-monolith-of-bounded-contexts.md)

## Context

ADR 0002 chose pyfly 26.11.8 as the server's framework, and ADR 0003 kept the domain free of any framework. The
server as built uses pyfly at its edges only: 5 imports in 153 files, plain SQLAlchemy, hand-written ports, its own
page, error, problem, request context, authentication, rate limit, log redaction, and idempotency code. firefly
koinon, a production pyfly application, uses `@service` 196 times, `@repository` 106, `@rest_controller` 69 and
`@transactional` 333. The developer's order (D85): use pyfly natively in every layer.

Forces:

- **What must not change:** the contracts (`contracts/openapi.yaml`, `mcp-tools.json`, `events.md`, `hooks.md`),
  the claim algorithm and its lock order (claims.md), database time for leases, the hash-chained journal (ADR 0004),
  RLS by `baton.org_id` (ADR 0011), and a domain that unit tests run without a database or a web server.
- **Constraints:** pyfly from the git tag `v26.11.08`; PostgreSQL 17 only; the server runs on Linux, macOS and
  Windows CI (ADR 0022); the engineers are building now, so the move has to happen in small, green steps.
- **Quality attributes:** less baton code for the same behavior (locality in pyfly's tested modules), one
  component model, the same tests passing before and after.

## Decision

The server uses pyfly in every layer, as [the pyfly design](../architecture/pyfly-native.md) specifies with a
verified pattern per layer:

1. **Domain:** aggregates, entities, value objects, domain events and in-memory specifications on `pyfly.domain`;
   errors as `pyfly.kernel` exceptions whose `code` is the contract's problem slug. Both import only the standard
   library (verified), so the domain stays testable without a container. Import rule 2 becomes: the domain may
   import `pyfly.domain` and `pyfly.kernel`, nothing else of pyfly.
2. **Application:** `@service` with constructor injection; commands and queries as pyfly CQRS handlers on the
   command and query buses, shared by REST, MCP and the hook endpoints; `@transactional` boundaries with pyfly's
   `@retry` outside them; integration events through pyfly's publisher and PostgreSQL outbox; jobs with
   `@scheduled` and its PostgreSQL lock.
3. **Persistence:** `@repository` classes extending `Repository[Model, ID]` with pyfly entity models (`Base`,
   `UtcDateTime`), derived queries and specifications; pyfly's `Mapper` between models and aggregates; keyset
   pages with `KeysetPosition` behind the contract's cursors; the tenant setting as an `AfterBeginCustomizer`; raw
   SQL only where pyfly has no API (advisory locks, definer functions, `clock_timestamp()`, the fencing sequence,
   `NOTIFY`), inside the repository's session.
4. **Web:** `@rest_controller` with the mapping decorators and `Valid[Body[…]]`, `PathVar`, `QueryParam`,
   `Header`; one `@controller_advice` rendering the contract's RFC 9457 problems; pyfly filters for correlation,
   transaction ids, security headers, logging, metrics and tracing; baton tokens as a pyfly authentication filter
   setting `SecurityContext`; `@pre_authorize` with a `PermissionEvaluator`; the live stream on `@sse_mapping`;
   `/mcp` on `McpServer`.
5. **Platform:** `@pyfly_application`, `create_app` and `launch`; `pyfly.yaml` with profiles and
   `@config_properties`; pyfly logging with its redaction engine, metrics, tracing and actuator health;
   `pyfly.testing` with slices, `PyFlyTestClient` and Testcontainers PostgreSQL.
6. **Every pyfly module** has a decision with its reason in the pyfly design's module table, and every hand-written
   piece it replaces is listed with its owner. Not adopted, each for a stated reason: `IdempotencyWebFilter` (no
   principal scope, no body check, not transactional), `CsrfFilter` (fixed header names that differ from the
   contract's), the audit journal (baton's chain is a published contract; pyfly's `ArchiveSink` is adopted for the
   checkpoint sink), event sourcing (D80 chose history tables), session, idp, feature flags, ecm, plugins, rule
   engine, transactional, messaging, websocket, starters, admin, shell, config server, and agentic.
7. **Order of the move:** platform first (Release, Backend and Database engineers), then the contexts in two
   parallel lines (Backend engineer with coordination, execution, identity and handoffs; Senior engineer with work,
   ledger, inbox and knowledge, each with the Database engineer's repositories), then MCP, then the deletion of
   the replaced modules (QA engineer).

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. pyfly in every layer, domain on `pyfly.domain` and `pyfly.kernel` only (D85) | Less baton code, one component model, koinon's proven patterns; the domain now depends on two pyfly packages, which import only the standard library | **Chosen** |
| B. pyfly in every layer including the domain (ORM-mapped aggregates, `class Claim(Base, AggregateRoot)`) | One class per aggregate, no mapper; the domain then imports SQLAlchemy and needs a database to test, and claims.md's procedures would be tied to ORM state | Rejected |
| C. Keep pyfly at the edges, hand-written ports and plumbing (today) | No move; but baton keeps maintaining its own problem handler, rate limiter, redaction, request context and pages, which pyfly already tests | Rejected by D85 |
| D. Adopt every pyfly module, idempotency and CSRF filters included | Most native; but the idempotency filter would break R52.3 and the contract's key reuse rule, and the CSRF filter's fixed names would change the contract | Rejected for those two modules only |

## Threats

The move changes code, not entry points; it keeps every control and moves some into pyfly:

| Entry point | Threat | Mitigation |
| --- | --- | --- |
| Every REST route | A controller registered without authorization (elevation) | `@pre_authorize` on every handler; the contract test fails when a route's `x-baton-authorization` and the evaluator disagree, or a route is missing from the document |
| Bearer tokens and the console cookie | Spoofing through a filter ordering mistake (a route reached before authentication) | `BatonAuthenticationFilter` at a fixed `@order` before every baton filter; a test sends each route without credentials and expects 401 or `security: []` |
| Logs | Tokens or access reasons written to logs (information disclosure) | pyfly redaction with baton's token pattern and `deny-fields`; a test logs a token and an access reason and asserts neither appears |
| Idempotency keys | A replay with another body, or across principals (tampering) | baton's idempotency store, scoped per principal with the body digest, written in the command's transaction |
| Tenant setting | A read unit without `baton.org_id` (cross-tenant read) | The `AfterBeginCustomizer` makes every unit, read auto units included, set it; the RLS tests run every repository with the policy on |

## Consequences

- About half of `shared/web`, `shared/persistence` and `shared/kernel` goes; what stays (TypeIDs, attribution,
  text framing, the database clock, advisory locks and the lock order, the journal, the idempotency store, NOTIFY
  channels, the console CSRF check) is listed in the pyfly design as extensions on top of pyfly.
- Aggregates declare their fields as class annotations so the mapper can build them, and each repository
  registers a projection for the way back.
- pyfly's behavior becomes part of baton's: a pyfly upgrade re-runs the pyfly design's verification table before
  the pin moves.
- Two claims could not be verified before writing (method security with a command argument, and its order with
  `@transactional`); the first platform step tests them and corrects the design if they fail.

> **Amended by [ADR 0037](0037-resilience-and-recovery.md)** (2026-12-21): pyfly `resilience`, `client` and the `eda` outbox serve recovery.
>
> **Amended by [ADR 0038](0038-performance-budgets-and-caches.md)** (2026-12-21): what pyfly `cache` may hold, with exact invalidation.
