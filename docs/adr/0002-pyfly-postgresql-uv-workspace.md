# ADR 0002: pyfly 26.11.8 on PostgreSQL 17, in a uv workspace monorepo

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus)

## Context

baton lives in the open Firefly ecosystem and is built on pyfly (spec v3, recorded decision). firefly koinon is a
production pyfly application on PostgreSQL. The server, the CLI, the SDK and the devkit importer share wire models
and the claim pattern language; the CLI and SDK must run on Python 3.11 or later (NFR-16) while the server uses
Python 3.13. PyPI's `pyfly` is an unrelated load-testing package.

## Decision

- **Framework:** pyfly 26.11.8, depended on from git at tag `v26.11.08` (an annotated tag; it points to commit
  `24b1cfe82a534c49ee03bd3a03396c5557f0d5eb`, the commit `uv.lock` pins): `pyfly = { git = "https://github.com/fireflyframework/fireflyframework-pyfly.git", tag = "v26.11.08" }`
  with the extras `fastapi, security, data-relational, postgresql, observability, client, mcp, cache` and, for tests,
  `testing, testcontainers`. Never `pyfly` from PyPI.
- **Database:** PostgreSQL 17 through SQLAlchemy async with asyncpg (`postgresql+asyncpg://`); Alembic migrations
  with pyfly's migration `env.py`, run with `uv run alembic upgrade head` from `packages/server` (D57); Testcontainers (`postgres:17`) in every integration and end-to-end test.
  No SQLite or in-memory database stands in for PostgreSQL in tests of persistence.
- **Repository:** a uv workspace monorepo with one lockfile (`uv.lock`) and these distributions:
  `firefly-baton-server`, `firefly-baton-protocol`, `firefly-baton-sdk`, `firefly-baton-cli`,
  `firefly-baton-devkit-import`, plus the Angular workspace `console/` and the end-to-end suite `e2e/`
  ([layout.md](../architecture/layout.md)).
- **Tooling:** ruff, pyright in strict mode for `protocol`, `sdk` and `cli` and the domain packages, pytest with
  pytest-asyncio, import-linter for the layering rules, Hypothesis for the property-based claim tests.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. pyfly on PostgreSQL in a uv workspace (chosen) | Ecosystem fit, koinon as a reference, one lockfile; pyfly's MCP transport lacks push | **Chosen** |
| B. Plain FastAPI and SQLAlchemy | Fewer framework rules, but outside the ecosystem and without pyfly's security, outbox, scheduling and MCP | Rejected by the product decision |
| C. One repository per package | Independent versioning, but contract drift between the server, CLI and SDK and five CI pipelines | Rejected: the protocol package must move with the server |
| D. Event store (EventStoreDB, Kafka) as the primary store | Natural journal, but projections for every query, two systems in every transaction | Rejected in [ADR 0004](0004-state-tables-and-hash-chained-journal.md) |

## Consequences

- `firefly-baton-protocol` and `firefly-baton-sdk` must stay importable on Python 3.11 (no 3.12+ syntax), checked in
  CI with a 3.11 job.
- pyfly upgrades are a deliberate change of the tag in one place; CI fails if `pyfly` resolves from PyPI.
- import-linter and Hypothesis are new development dependencies of this repository, recorded here.

## Changelog

- **2026-12-21:** the commit named for `v26.11.08` was the annotated tag object (`3cff637`); the tag points to commit
  `24b1cfe82a534c49ee03bd3a03396c5557f0d5eb`, which `uv.lock` pins (Release engineer). Migrations run with
  `uv run alembic upgrade head`; the server takes no `cli` extra of pyfly, so there is no `pyfly db` command (D57).

> **Amended by [ADR 0028](0028-pyfly-native-implementation.md)** (2026-12-21): pyfly is used natively in every layer
> (D85): the domain on `pyfly.domain` and `pyfly.kernel`, CQRS handlers on the command and query buses,
> `@repository` with `Repository` and `Mapper`, `@rest_controller` in web
> ([the pyfly design](../architecture/pyfly-native.md)).
