# ADR 0003: One deployable built from bounded-context modules with hexagonal layers

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus)

## Context

The domain has eleven bounded contexts ([overview](../architecture/overview.md#bounded-contexts)). Several commands
cross contexts in one transaction: a handoff acceptance transfers claims (coordination), changes item assignees
(work), moves runs (execution) and appends journal entries; a session end releases claims, abandons activities and
orphans runs. Ten implementers build in parallel, so the seams must be explicit. The v1 scale is one organization.

## Decision

- One server deployable (`baton_server`) with one package per bounded context. Each context has three layers:
  `domain` (aggregates, value objects, domain events, pure policies: imports only the standard library,
  `baton_server.shared.kernel` and `baton_protocol`), `application` (commands, queries, handlers, ports as `Protocol`
  classes, the context's published `api.py`), and `adapters` (`persistence`, `web`, others: pyfly, SQLAlchemy).
- Contexts call each other only through the other context's `application/api.py` or by handling its domain events
  in process, inside the same transaction. Never another context's `domain` internals, repositories or tables.
- One transaction per command through pyfly's `@transactional` unit of work; domain events raised inside it are
  dispatched synchronously before commit; the journal append runs in the same unit.
- import-linter contracts enforce the layers and the context independence in CI ([layout.md](../architecture/layout.md#dependency-rules)).

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. Modular monolith with hexagonal contexts (chosen) | One transaction across contexts; seams enforced by lint; one deploy | **Chosen** |
| B. Microservices per context | Independent deploys, but distributed transactions for handoffs and session ends, and a journal split across services | Rejected: correctness needs one transaction |
| C. One layered application without contexts | Fast to start, but ten implementers would collide in shared modules and the domain would leak into controllers | Rejected |
| D. CQRS with asynchronous projections everywhere | Scales reads, but every read-your-write becomes eventual; hooks need fresh answers | Rejected for v1; queries read state tables directly |

## Consequences

- A context can be extracted later only with its tables; cross-context foreign keys are allowed only to the shared
  identity and portfolio keys, never into another context's internal tables.
- In-process events mean a slow reaction slows the command; reactions must stay small and never call the network.
- pyfly's `CommandBus` and `QueryBus` are optional: application services may be called directly. Controllers stay
  thin: parse, authorize through the principal, call the service, map the result.

> **Amended by [ADR 0028](0028-pyfly-native-implementation.md)** (2026-12-21): pyfly is used natively in every layer
> (D85): the domain on `pyfly.domain` and `pyfly.kernel`, CQRS handlers on the command and query buses,
> `@repository` with `Repository` and `Mapper`, `@rest_controller` in web
> ([the pyfly design](../architecture/pyfly-native.md)).
