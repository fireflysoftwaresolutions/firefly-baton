# Repository layout, packages, dependency rules and file scopes

How the repository is organized so ten implementers can build in parallel without touching each other's files.
Decisions: [ADR 0002](../adr/0002-pyfly-postgresql-uv-workspace.md) (workspace),
[ADR 0003](../adr/0003-modular-monolith-of-bounded-contexts.md) (contexts and layers),
[ADR 0018](../adr/0018-console-and-mcp-app-build.md) (console), [ADR 0019](../adr/0019-packaging-for-agent-hosts.md)
(packaging), [ADR 0022](../adr/0022-client-platforms.md) (platforms),
[ADR 0033](../adr/0033-schema-registry-and-versioned-definitions.md) (the registry context),
[ADR 0039](../adr/0039-baton-watch-companion.md) (`baton watch`).

## Contents

- [Tree](#tree)
- [Python distributions](#python-distributions)
- [The server package](#the-server-package)
- [Ports per aggregate](#ports-per-aggregate)
- [Dependency rules](#dependency-rules)
- [File scope of each implementer](#file-scope-of-each-implementer)
- [Plan of work](#plan-of-work)
- [Commands](#commands)

## Tree

```text
firefly-baton/
├── AGENTS.md, CLAUDE.md, README.md, LICENSE, NOTICE
├── pyproject.toml            uv workspace root (virtual); ruff, pyright, pytest, import-linter configuration
├── uv.lock                   one lockfile for every Python package
├── .python-version           3.13
├── packages/
│   ├── protocol/             firefly-baton-protocol      → src/baton_protocol/   (Python 3.11+, standard library only)
│   ├── server/               firefly-baton-server        → src/baton_server/, migrations/, tests/   (Python 3.13)
│   ├── sdk/                  firefly-baton-sdk           → src/baton_sdk/        (Python 3.11+)
│   ├── cli/                  firefly-baton-cli           → src/baton_cli/        (Python 3.11+; the `baton` command)
│   └── devkit-import/        firefly-baton-devkit-import → src/baton_import/     (Python 3.11+)
├── console/                  Angular 22 workspace: projects/console, projects/live-board, projects/baton-ui
├── integrations/             host packages: Claude Code and Codex plugins, marketplaces, skill, ChatGPT app
├── e2e/                      end-to-end suite (pytest): harness/, scenarios/, contract/devkit/, perf/
├── contracts/                openapi.yaml, mcp-tools.json and the contract documents;
│                             schemas/ (meta-schemas, item types, result, check and evidence kinds, capabilities)
│                             and playbooks/: the built-in registry documents, checked by tools/check_contract_documents.py
├── deploy/                   docker/ (server image), compose/ (local stack), keycloak/ (realm), postgres/ (settings, roles)
├── docs/                     MkDocs Material site; docs/architecture/ and docs/adr/ belong to the architect
├── brand/                    identity assets (UX designer)
├── tools/                    scripts CI and developers run (contract checks, fixture capture)
└── .github/                  workflows, CODEOWNERS, dependabot
```

## Python distributions

| Distribution | Import package | Python | Depends on | Purpose |
| --- | --- | --- | --- | --- |
| `firefly-baton-protocol` | `baton_protocol` | 3.11+ | standard library only | Shared by every client and the server: path normalization and the pattern language (`paths`), the canonical hook event (`hooks`), TypeID codec (`ids`), canonical JSON and journal hashing (`canonical`), problem type slugs (`problems`) |
| `firefly-baton-server` | `baton_server` | 3.13 | `pyfly[fastapi,security,data-relational,postgresql,observability,client,mcp,cache,scheduling]` from git tag `v26.11.08`, `asyncpg`, `alembic`, `jsonschema`, `baton_protocol` | The server |
| `firefly-baton-sdk` | `baton_sdk` | 3.11+ | `httpx`, `baton_protocol`; extras `claude-agent-sdk`, `openai-agents` | Typed client for every operation; host SDK helpers |
| `firefly-baton-cli` | `baton_cli` | 3.11+ | `baton_sdk`, `baton_protocol`, `keyring`, `platformdirs`; extra `watch` adds `watchfiles==1.3.0` | The `baton` command, hook adapters, git hooks, heartbeat, outage buffer, and `baton watch` (`baton_cli.watch`, ADR 0039) |
| `firefly-baton-devkit-import` | `baton_import` | 3.11+ | `baton_sdk`, `baton_protocol` | Parses a devkit handoff repository into import records |

pyfly is declared once, in the server's `pyproject.toml`:
`pyfly = { git = "https://github.com/fireflyframework/fireflyframework-pyfly.git", tag = "v26.11.08" }` under
`[tool.uv.sources]`. PyPI's `pyfly` is a different project; CI fails if it resolves from PyPI.

## The server package

```text
packages/server/src/baton_server/
├── app.py                  @pyfly_application, create_app(), lifespan (MCP transport, listeners, scheduler)
├── main.py                 launch("baton_server.main:app", …): `baton-server`
├── configuration.py        typed settings (pyfly Config), profiles dev, test, prod
├── shared/
│   ├── kernel/             ids (uuid7, TypeID), clock (DatabaseClock port), attribution, principal, errors (DomainError, TransitionNotAllowed),
│   │                       domain events base, pagination (Cursor), authored text and the framing function, versions,
│   │                       assignment (the one rule of who may change which role of which unit, and person-required, ADR 0044)
│   ├── persistence/        unit of work (@transactional with SET LOCAL baton.*), advisory lock helper, retry policy, idempotency store,
│   │                       live event writer, NOTIFY helper, base SQLAlchemy metadata and table conventions
│   └── web/                problem details handlers, idempotency filter, ETag and If-Match helpers, cursor helpers, CSRF check,
│                           authentication filter (baton tokens, console cookie), surface switch check, rate limits
├── identity/               domain/ application/ adapters/{persistence, web, oidc}   (members, teams and leads, agents, capacity, capabilities, away periods)
├── portfolio/              domain/ application/ adapters/{persistence, web}            (projects and their settings and time zone, milestones, sources of every kind, corpora, document aliases, policies)
├── registry/               domain/ application/ adapters/{persistence, web}            (schema registry, item types and templates, playbook documents, validation)
├── work/                   domain/ application/ adapters/{persistence, web}            (items, plans and their work, owners and settings, RACI roles of items, distribution, the work board, comments, labels, search)
├── execution/              domain/ application/ adapters/{persistence, web}            (sessions and their places, presence, lanes, activities, runs, steps and their RACI roles, playbook runs, checkpoints, decisions)
├── coordination/           domain/ application/ adapters/{persistence, web}            (claims of every kind, parts, datasets, scopes, sweeper)
├── ledger/                 domain/ application/ adapters/{persistence, web}            (results of every kind, findings, citations, checks, approvals, trace, accounting)
├── handoffs/               domain/ application/ adapters/{persistence, web}
├── inbox/                  domain/ application/ adapters/{persistence, web}            (requests, take requests and their deciders, notifications, inbox)
├── knowledge/              domain/ application/ adapters/{persistence, web}            (lessons, recall, briefing composer)
├── journal/                domain/ application/ adapters/{persistence, web, sink}      (append, positions, verify, state verification, export, checkpoints, retention, erasure)
└── integration/
    ├── rest/               router assembly, OpenAPI document serving, contract test helpers
    ├── hooks/              POST /v1/sessions, /events, /heartbeat, /replay, /git-events, /watch/events orchestration (answers built here)
    ├── live/               LISTEN connection, fan-out, SSE endpoint, presence digest
    ├── mcp/                tools, resources, prompts, session resolution, text renderer, ui resource
    │   └── oauth/          protected resource metadata, challenges, JWT validation for /mcp
    └── devkit/             import API endpoints and the record appliers
packages/server/migrations/ alembic env.py, versions/
packages/server/tests/      unit/ (per context), integration/ (Testcontainers), contract/ (openapi), mcp/, property/
```

Each context's layers:

| Layer | Holds | May import |
| --- | --- | --- |
| `domain/` | Aggregates (`pyfly.domain.AggregateRoot`), entities, value objects, domain events, specifications, state machines, pure policies (overlap, compatibility, calibration); errors as `pyfly.kernel` exceptions | standard library, `pyfly.domain`, `pyfly.kernel`, `baton_server.shared.kernel`, `baton_protocol` |
| `application/` | `@service` beans; pyfly CQRS commands, queries and their `@command_handler` / `@query_handler` classes with `@transactional`; ports (`typing.Protocol`); the context's published `api.py`; event listeners reacting to other contexts; `@scheduled` jobs (`jobs.py`) | its own `domain`, `shared.kernel`, pyfly (not web), other contexts' `application.api` and `domain.events` only |
| `adapters/persistence/` | pyfly entity models (`Base`) and `@repository` classes extending `Repository[Model, ID]`, with the `Mapper` projections to and from aggregates | its `application` ports, `shared.persistence`, SQLAlchemy, pyfly data |
| `adapters/web/` | pyfly `@rest_controller` classes sending commands and queries on the buses; request and response models (pydantic) matching `contracts/openapi.yaml` | its `application`, `shared.web`, pyfly web |

## Ports per aggregate

The persistence adapters implement these ports (Database engineer); the context owners write the ports first, as
the seam both sides build against.

| Context | Port | Main operations |
| --- | --- | --- |
| identity | `OrganizationRepository`, `TeamRepository`, `MemberRepository` (capacity and capabilities inside), `AwayPeriodRepository`, `AgentRepository`, `DeviceRepository`, `TokenStore`, `DelegationRepository`, `RunnerEnvironmentRepository`, `DeviceAuthorizationStore`, `ConsoleSessionStore` | get, add, save with version; `TokenStore.resolve(hash)` through `baton_resolve_token` |
| portfolio | `ProjectRepository`, `SourceRepository`, `BindingRepository` (exclusion constraint violations raise `BindingOverlap`), `GrantRepository`, `NoteRepository`, `InitiativeRepository`, `PolicyRepository`, `DeliveryPolicyRepository`, `CorpusRepository`, `DocumentAliasRepository`, `MilestoneRepository` | get, add, save with version, `resolve_by_remote(url, path)`, `resolve_document(source, uri)` |
| registry | `SchemaDocumentRepository` (insert-only, withdraw once), `ItemTypeRepository`, `ValidatorCache` (compiled validators per reference) | `get(ref)`, `latest(kind, namespace, name)`, `publish(document)`, `validate(ref, instance) -> errors` |
| work | `WorkItemRepository`, `DependencyGraph` (cycle check under the dependency lock), `PlanRepository` (revisions, anchors, settings, its work), `ItemRolesRepository`, `BoardRepository` (ranks, WIP limits, board reads), `LoadReader` (load over visible projects, never stored), `LabelRepository`, `CommentRepository`, `WatchRepository`, `SearchIndex` | get by human id or uuid, save with version, list with filters and cursor |
| execution | `SessionRepository` (heartbeat as one update), `LaneRepository`, `ActivityRepository`, `RunRepository` (steps and their roles inside), `CheckpointRepository`, `CapabilityIndex` (routing), `DecisionRepository`, `MessageRepository`, `StatusRepository`, `SessionLogRepository`, `NoticeQueue`, `ClientEventLog` | get, save, due queries for the sweeper |
| coordination | `ClaimScope` (opened by `ClaimScopes.open(org_id, scopes)`: candidates, granted set, waiters, insert, end, promote), `ClaimRepository` (reads), `FencingSequence` | everything that changes a claim runs on an open `ClaimScope` |
| ledger | `ResultRepository`, `FindingRepository` (citations inside), `CheckRepository`, `ApprovalRepository`, `TraceGraph` (add edge, walk), `IntervalStore` | — |
| handoffs | `HandoffRepository` | — |
| inbox | `RequestRepository` (take requests and their deciders inside), `InboxRepository` | — |
| knowledge | `LessonRepository`, `RecallMarks`, `LessonCache` | — |
| journal | `JournalPort.append(chain, entry)`, `TextStore` (commitments), `ChainReader`, `CheckpointStore`, `CheckpointSink` (external), `RetentionGateway` (definer functions), `PositionPort` (`commit_position()`, `resolve(as_of)`, `head()`), `StateFold` (the `after` fold for state verification) | `append` only inside an open unit of work |
| shared | `AsOfReader` (`shared/persistence`: the current-plus-history union at a position for every tracked table, one `REPEATABLE READ READ ONLY` unit) | used by every context's read repositories |

## Dependency rules

Enforced by import-linter contracts in the root `pyproject.toml` and run in CI:

1. **Layers** inside each context: `adapters` → `application` → `domain`.
2. **The domain imports only pyfly's domain and kernel:** `baton_server.*.domain` may import the standard library,
   `pyfly.domain`, `pyfly.kernel` (both import only the standard library), `baton_server.shared.kernel` and
   `baton_protocol`; never the rest of `pyfly`, `sqlalchemy`, `fastapi`, `starlette`, `pydantic`, `httpx`,
   `asyncpg` or any `adapters` module ([ADR 0028](../adr/0028-pyfly-native-implementation.md),
   [the pyfly design](pyfly-native.md#the-import-rule)).
3. **Context independence:** `baton_server.<a>` may import `baton_server.<b>` only through `<b>.application.api`
   and `<b>.domain.events`; never `<b>.domain` internals, `<b>.application` handlers or `<b>.adapters`.
4. **Shared kernel** `baton_server.shared.kernel` imports only the standard library, `pyfly.domain`, `pyfly.kernel`
   and `baton_protocol`.
5. **Protocol** `baton_protocol` imports only the standard library and stays Python 3.11 compatible.
6. **Hook start path:** `baton_cli.hook` imports only the standard library, `baton_protocol` and
   `baton_cli.hook.*` at module level (start under 100 ms); everything else is imported lazily.
7. **SDK** imports `httpx`, the standard library and `baton_protocol`; the integrations import their host SDKs
   lazily inside functions.
8. **Portability of the server code:** no hard dependency on uvloop or Linux-only system calls, so CI can run it on
   macOS and Windows runners ([ADR 0022](../adr/0022-client-platforms.md)).
9. **Persistence only in adapters:** no SQL text outside `adapters/persistence/`, `shared/persistence/` and
   `migrations/`.

## File scope of each implementer

Each step owns exactly these paths; anything else needs the owner's or the tech lead's agreement. Shared files
(the root `pyproject.toml`, `uv.lock`) change through their owner on request.

| Implementer (step) | Owns | Reads |
| --- | --- | --- |
| Software architect (The Architect) | `docs/architecture/**`, `docs/adr/**`, `contracts/**` (with `contracts/schemas/**` and `contracts/playbooks/**`), `AGENTS.md`, `CLAUDE.md`, `tools/check_contract_documents.py` and its test | everything |
| Backend engineer (Tank): identity and access, sessions and presence, coordination, journal, live stream, then the execution ledger | `packages/server/src/baton_server/shared/kernel/**`, `shared/web/**`, `identity/{domain,application,adapters/web,adapters/oidc}/**`, `execution/{domain,application,adapters/web}/**`, `coordination/{domain,application,adapters/web}/**`, `journal/{domain,application,adapters/web,adapters/sink}/**`, `ledger/{domain,application,adapters/web}/**`, `handoffs/{domain,application,adapters/web}/**`, `privacy/{domain,application,adapters/web}/**` and `privacy/adapters/restore_command.py`, `integration/{rest,hooks,live}/**`, `packages/protocol/src/baton_protocol/{paths,ids,canonical,problems}/**` and its tests, `app.py`, `main.py`, `configuration.py`, `packages/server/tests/unit/{identity,execution,coordination,journal,ledger,handoffs,privacy}/**`, `packages/server/tests/property/**` | contracts, data model |
| Senior engineer (Neo): portfolio, work items, plans and specs, notes, search, reports, inbox, knowledge, the registry | `packages/server/src/baton_server/{portfolio,work,inbox,knowledge,registry}/{domain,application,adapters/web}/**`, `packages/server/tests/unit/{portfolio,work,inbox,knowledge,registry}/**` | contracts (with `contracts/schemas/**` and `contracts/playbooks/**`), data model |
| Database engineer (Dozer): persistence adapters and migrations | `packages/server/src/baton_server/*/adapters/persistence/**`, `shared/persistence/**`, `packages/server/migrations/**`, `packages/server/tests/integration/**`, `deploy/postgres/**` | ports, data model |
| AI engineer (Rama-Kandra): the MCP adapter | `packages/server/src/baton_server/integration/mcp/**` except `oauth/`, `packages/server/tests/mcp/**` | contracts/mcp*, application APIs |
| Security engineer (The Keymaker): `mcp-oauth`, then the threat model | `packages/server/src/baton_server/integration/mcp/oauth/**`, `deploy/keycloak/**`, `docs/security/**` | everything |
| DevEx engineer (Kid): CLI, SDK, hooks, git hooks, `baton watch`, `packaging` | `packages/cli/**` (with `baton_cli/watch/**`), `packages/sdk/**`, `packages/protocol/src/baton_protocol/hooks/**` and its tests, `integrations/**` | contracts/hooks.md, packaging.md, openapi.yaml, ADR 0039 |
| Frontend engineer (Trinity): the console and `mcp-app` | `console/**` | openapi.yaml, mcp-app.md, `brand/tokens.*` |
| QA engineer (Mouse): the end-to-end suite | `e2e/**` except `e2e/contract/devkit/` | everything |
| Migration engineer (The Trainman): the devkit importer and its contract tests | `packages/devkit-import/**`, `packages/server/src/baton_server/integration/devkit/**`, `e2e/contract/devkit/**` | ADR 0015, openapi `imports` tag |
| Release engineer (Link): CI, images, compose | root `pyproject.toml`, `uv.lock` (on request), `.python-version`, `.github/**`, `deploy/{docker,compose}/**`, `tools/**`, `.pre-commit-config.yaml`, `.gitignore` | everything |
| Technical writer (Ghost): docs site and README | `docs/**` except `docs/architecture/**`, `docs/adr/**`, `docs/security/**`; `mkdocs.yml`, `README.md` | everything |
| UX designer (Sati) | `brand/**` | — |

Overlaps resolved by these rules: the persistence adapter directory of every context belongs to the Database
engineer, everything else of a context to its owner; `integration/hooks` composes coordination, execution and
knowledge through their `api.py` (Backend engineer), and the Senior engineer exposes `knowledge.application.api`
for lessons recall and the briefing; the server's `pyproject.toml` belongs to the Backend engineer, the root one to
the Release engineer.

## Plan of work

Steps with their dependencies; each starts when the contracts here and the steps before it allow. Kinds of work in
brackets follow devkit's catalog.

| # | Step | Owner | Depends on | Delivers |
| --- | --- | --- | --- | --- |
| 1 | `scaffold` [ci] | Release engineer | contracts | uv workspace with the five package skeletons, root tool configuration with the import-linter contracts, CI running lint, type check, unit tests, contract lint, compose with PostgreSQL 17 and Keycloak |
| 2 | `kernel-and-protocol` [backend] | Backend engineer | 1 | `shared.kernel`, `baton_protocol.paths` (with the property suite), `ids`, `canonical` |
| 3 | `persistence-base` [database] | Database engineer | 1 | roles, extensions, `shared.persistence` (unit of work with `SET LOCAL`, advisory locks, idempotency store, live writer), first migrations for identity, portfolio and journal tables, RLS test harness |
| 4 | `identity` [backend] | Backend engineer | 2, 3 | tokens, device flow, console BFF, roles, surface switches (the runner exchange is later, ADR 0041) |
| 5 | `journal` [backend] | Backend engineer | 2, 3 | append with the chain guard, texts, verify, export, checkpoints, retention and erasure functions |
| 6 | `portfolio` [backend] | Senior engineer | 4, 5 | projects, sources and bindings, grants, notes, policies, initiatives |
| 7 | `coordination` [backend] | Backend engineer | 5, 6 | claims, scopes, sweeper, checks, fencing, the 1,000-request concurrency test |
| 8 | `execution` [backend] | Backend engineer | 5, 6, 7 | sessions, heartbeats, lanes, presence, activities, runs, decisions, messages, notices |
| 9 | `hooks-endpoint-and-live` [backend] | Backend engineer | 7, 8 | session events, replay, git events, SSE and LISTEN fan-out |
| 10 | `work` [backend] | Senior engineer | 6, 7 | items, locks through coordination, dependencies, hierarchy, labels, comments, watchers, plans, anchors, search |
| 11 | `inbox-knowledge-reports` [backend] | Senior engineer | 8, 10 | requests, inbox, lessons and recall, briefing composer, team views |
| 12 | `ledger-handoffs` [backend] | Backend engineer | 8, 10 | results, checks, approvals, trace, accounting, handoffs |
| 13 | `persistence-rest` [database] | Database engineer | 3, then in step with 6 to 12 | the remaining tables, indexes, plans checked with `EXPLAIN`, partition jobs |
| 14 | `cli-sdk-hooks` [devex] | DevEx engineer | 2 (protocol), contracts; integrates with 9 | SDK, CLI, Claude Code and Codex parsers and renderers with fixtures, git hooks, outage buffer, heartbeat, credentials on three platforms |
| 15 | `mcp` [ai] | AI engineer | 4, then 7 to 12 as they land | the MCP server on both protocol versions, every tool, resources, prompts |
| 16 | `mcp-oauth` [security] | Security engineer | 4, 15 | resource metadata, challenges, Keycloak realm, the ChatGPT and Claude spike |
| 17 | `packaging` [devex] | DevEx engineer | 14, 15 | plugins, marketplaces, skill, ChatGPT app definition, SDK helpers |
| 18 | `console` [frontend] | Frontend engineer | 4, then the read APIs | board, claims map, trace explorer, project and note, items and plans, inbox actions, administration |
| 19 | `mcp-app` [frontend] | Frontend engineer | 15, 18's `baton-ui` | the live board app |
| 20 | `devkit-import` [migration] | Migration engineer | 6, 10, 11, 12 | importer, import API appliers, devkit contract tests |
| 21 | `e2e` [qa] | QA engineer | starts with 1 (harness), grows with each slice | every `[e2e]` criterion, on three client platforms |
| 22 | `threat-model` [security] | Security engineer | the design; refreshed after 16 | STRIDE model, abuse cases for the suite |
| 23 | `docs` [docs] | Technical writer | grows with each slice | MkDocs site, README, deployment guide (public endpoint, allowlists, plans per surface) |
| 24 | `review` [review] | Code reviewer and the architect | each slice | contract conformance of each merged slice |

| 25 | `time-travel` [database] | Database engineer | 3, 5 | `journal_transactions`, `baton_commit_position()`, the history helper and triggers on every tracked table, `AsOfReader`, the as_of contract tests on two replicas |
| 26 | `registry` [backend] | Senior engineer | 3, 6 | the registry context, the built-in documents loaded at start, payload schemas built from the contracts, item types and templates, validation on every write that names a reference |
| 27 | `multipurpose-claims` [backend] | Backend engineer | 7, 26 | `doc_part` and `dataset` claims, aliases, scopes, the connector lease class, D93 in P10 and P16, the new properties of claims.md |
| 28 | `playbook-runs` [backend] | Backend engineer | 8, 26 | `startPlaybookRun`, routing by capability, the entry and exit gates, outcomes and transitions, checkpoints, resume and reassign |
| 29 | `findings` [backend] | Backend engineer | 12, 26 | results by registry kind, findings and citations, fact checks, marks, the PROV relations |
| 30 | `state-verification` [backend] | Backend engineer | 5, 25 | `after` on the four families' entries, `verifyState`, `baton verify state` |
| 31 | `watch` [devex] | DevEx engineer | 14, 27 | `baton watch` on three platforms with the File Provider and Windows spike first |
| 32 | `resilience-and-budgets` [performance] | Performance analyst with the Release engineer | 13, 25 | the nightly load scenarios, plan-shape capture, the restore test, the budget table as release evidence |

Steps 2 and 3, steps 6 and 14, and steps 10 and 12 run in parallel; their files do not overlap. Steps 26 and 25 run in
parallel; 27 to 30 follow them and run in parallel with each other (separate contexts and files).

## Commands

The Release engineer's scaffold makes these work (AGENTS.md repeats them):

```bash
uv sync                                   # every Python package and tool
uv run ruff check . && uv run ruff format --check .
uv run pyright                            # strict for protocol, sdk, cli and every domain package
uv run lint-imports                       # the dependency rules above
uv run pytest packages/protocol packages/sdk packages/cli packages/devkit-import   # client suites
uv run pytest packages/server/tests/unit packages/server/tests/property
uv run pytest packages/server/tests/integration packages/server/tests/mcp          # Testcontainers PostgreSQL 17 (dev docker up)
uv run pytest e2e                         # the end-to-end suite against a real server and PostgreSQL
uv run baton-server                       # the server from source (development and the macOS and Windows CI harness)
(cd contracts && npx --yes @redocly/cli@2.97.0 lint openapi.yaml)
uv run python tools/check_mcp_tools.py
uv run python tools/check_contract_documents.py   # the built-in registry documents against their meta-schemas
cd console && npm ci && npx ng test && npx ng build
```

## Changelog

### 2026-12-21: who does what, the board, projects and teams

- **Changed:** which context owns what (ADR 0044, ADR 0045): portfolio holds projects, their settings and time zone,
  and milestones; work holds plans with their work, owners and settings, items' RACI roles, distribution and the work
  board; execution holds steps' RACI roles and a session's place; inbox holds take requests and their deciders;
  identity holds teams and leads, capacity, people's capabilities and away periods. The one assignment rule lives in
  `shared.kernel.assignment`, so work and execution apply the same rule without depending on each other.

### 2026-12-21: multipurpose work, the registry, time travel

- **Added:** the `registry` context (Senior engineer), `baton_cli.watch` behind the CLI's `watch` extra (DevEx
  engineer), `contracts/schemas/` and `contracts/playbooks/` with their check, the new ports (registry, positions,
  the state fold, `AsOfReader`), and plan steps 25 to 32.

### 2026-12-21: pyfly natively

- **Changed:** dependency rule 2 lets the domain import `pyfly.domain` and `pyfly.kernel` (rule 4 the same for the
  shared kernel), and the layer table names the pyfly stereotypes of each layer (D85,
  [ADR 0028](../adr/0028-pyfly-native-implementation.md)).
