# AGENTS.md

Instructions for every agent (and person) working on this repository. Read this first; it is short on purpose.

## What this is

firefly baton is a general-purpose platform where teams of people and their AI agents coordinate any kind of shared
work: market and desk research, writing and reviewing documents, analyzing data, building software, and any other
work an organization defines. It keeps the live ledger of that work: plans that decide who does what, work items
and boards, claims on any part of the work (a document's sections, a dataset's tables, a folder, a repository's
paths) before anyone collides, sessions and presence, results with their evidence, handoffs, and a hash-chained
journal of every change. Server on pyfly (Python 3.13, PostgreSQL 17); clients (CLI, hooks, SDK) on Python 3.11+
for macOS, Windows and Linux; console and MCP App in Angular 22.

## General purpose, never code first

Code is one kind of work among many, and devkit is one integration among many. In everything you write (domain
names, contract fields, defaults, examples, demo and fixture data, copy, CLI help, MCP tool descriptions, docs):

- Name the work, not the code: a source and a part of it, not a repository and a path; a result, not a commit.
  Git, branches, paths and commits appear only where the work really is code.
- Show a non-code example first, and a mixed team (research, writing, data and code) in demo data and screens.
- Never make a feature depend on git, a repository, devkit or a coding agent unless that feature is only about them.

## Read before you change anything

| If you touch | Read first |
| --- | --- |
| anything | [docs/architecture/overview.md](docs/architecture/overview.md), [docs/architecture/layout.md](docs/architecture/layout.md) (your file scope) |
| claims, leases, patterns | [docs/architecture/claims.md](docs/architecture/claims.md) |
| tables, migrations, queries | [docs/architecture/data-model.md](docs/architecture/data-model.md) |
| an endpoint | [contracts/openapi.yaml](contracts/openapi.yaml) |
| hooks, the CLI | [contracts/hooks.md](contracts/hooks.md) |
| MCP | [contracts/mcp.md](contracts/mcp.md), [contracts/mcp-tools.json](contracts/mcp-tools.json), [contracts/mcp-auth.md](contracts/mcp-auth.md), [contracts/mcp-app.md](contracts/mcp-app.md) |
| journal entries, live events | [contracts/events.md](contracts/events.md) |
| item types, playbooks, result, check and evidence kinds | [contracts/schemas/](contracts/schemas/), [contracts/playbooks/](contracts/playbooks/), ADR 0033 and 0034 |
| past moments (`as_of`), positions, history tables | ADR 0036, [data-model.md](docs/architecture/data-model.md#journal-positions-and-history-tables) |
| who does what (assignments, RACI roles, distribution, take requests), the work board, projects and teams | ADR 0044, ADR 0045, [data-model.md](docs/architecture/data-model.md#plans-assignment-the-board-projects-and-teams) |
| a session's place, person confirmations of the device CLI | ADR 0047, [hooks.md](contracts/hooks.md#cli-commands-of-plans-the-board-projects-and-teams) |
| a decision | [docs/adr/](docs/adr/) |
| words | [docs/architecture/glossary.md](docs/architecture/glossary.md) |

Contracts come first. If the code needs a contract change, ask the Software architect; do not change
`contracts/**`, `docs/architecture/**` or `docs/adr/**` yourself.

## Layout

```text
packages/protocol       baton_protocol: paths and patterns, canonical hook event, ids, canonical JSON (stdlib only, 3.11+)
packages/server         baton_server: one pyfly app of bounded contexts; migrations/; tests/
packages/sdk            baton_sdk: typed client; Claude Agent SDK and OpenAI Agents SDK helpers
packages/cli            baton_cli: the `baton` command, hook adapters, git hooks, heartbeat, outage buffer
packages/devkit-import  baton_import: devkit handoff repository importer
console/                Angular workspace: console, live-board (MCP App), baton-ui
integrations/           Claude Code and Codex plugins, skill, ChatGPT app
e2e/                    end-to-end suite against a real server and PostgreSQL
contracts/              REST, MCP, hooks, events contracts; schemas/ and playbooks/: the built-in registry documents
```

Each server context (`identity`, `portfolio`, `registry`, `work`, `execution`, `coordination`, `ledger`, `handoffs`,
`inbox`, `knowledge`, `journal`, `privacy`) has `domain/`, `application/` and `adapters/{persistence,web}/`.

## Rules that are checked

- **pyfly natively in every layer** ([the pyfly design](docs/architecture/pyfly-native.md), ADR 0028):
  `@service`, CQRS handlers and `@transactional` in `application/`, `@repository` with `Repository` and `Mapper` in
  persistence, `@rest_controller` in web. When pyfly has an API for it, use it; baton's own code is only what that
  page lists as extensions.
- **The domain imports only `pyfly.domain` and `pyfly.kernel`** of pyfly, plus the standard library,
  `baton_server.shared.kernel` and `baton_protocol`. Contexts talk through `<context>/application/api.py` and domain
  events only. `uv run lint-imports` fails otherwise.
- **SQL lives in `adapters/persistence/`, `shared/persistence/` and `migrations/` only.**
- **Every state change appends its journal entry in the same transaction** through `JournalPort.append`. No
  `UPDATE` or `DELETE` of journal rows, ever.
- **Claims change only inside an open claim scope** (`ClaimScopes.open`), which takes the advisory lock first.
- **Database time only** for leases and expiry (`now()`); never the client's clock, never `datetime.now()` for a
  lease decision.
- **Text reaches agents only through `shared.kernel.text`**: free text through `frame()`, names, titles, labels,
  branches and paths through `sanitize_inline()`, into fixed template slots
  ([overview](docs/architecture/overview.md#text-that-reaches-agents)).
- **No contents in the journal**: paths, hashes, ids, tool names, outcomes; never file contents, diffs, prompts,
  transcripts or command lines.
- **Personal data stays out of hashed content**: ids in entries, text through `TextStore` commitments; no email,
  hash of an email or `user@machine` string in any payload.
- **One rule for who does what** (ADR 0044): every path that changes a responsible, an accountable, the consulted
  or the informed (the API, a board move, a take, a distribution, the deprecated assignee fields) calls
  `shared.kernel.assignment`; an agent changing another person's work gets 403 `person-required`.
- **The device token is the person only with a person confirmation** (ADR 0047): a write a token an agent holds
  could not make answers 403 `person-confirmation-required` until the person approves that exact request in the
  console; at `/mcp` a device token never counts as the person.
- **No token an agent holds carries `admin`**: privileged operations need the console's fresh sign-in or an admin
  token ([ADR 0024](docs/adr/0024-agent-held-tokens-and-step-up.md)).
- **Every mutating endpoint is idempotent by key; every versioned write checks its version.**
- **Deterministic** (ADR 0035): database time only; randomness only for ids, secrets and retry timing; every list in
  the order its `x-baton-sort` declares, the id last; RFC 8785 wherever something is hashed or compared; no language
  model in any decision baton makes.
- **Every read answers its journal position, and reads of state take `as_of`** through `shared.persistence`'s
  `AsOfReader` in one `REPEATABLE READ READ ONLY` unit; every writing unit ends with `baton_commit_position()` (ADR 0036).
- **A write that names a registry reference is validated against exactly that version** (ADR 0033); a released
  document under `contracts/schemas/` or `contracts/playbooks/` is never edited, only followed by a new version.
- **The hook start path stays light**: `baton_cli.hook` imports only the standard library and `baton_protocol` at
  module level; a test measures start time.
- **Wire paths are POSIX, source-relative (a folder's or a repository's), NFC**; Windows conversion happens in the
  client.
- **pyfly comes from the git tag `v26.11.08`**, never from PyPI (an unrelated package has that name).

## Commands

```bash
uv sync
uv run ruff check . && uv run ruff format --check .
uv run pyright
uv run lint-imports
uv run pytest packages/protocol packages/sdk packages/cli packages/devkit-import
uv run pytest packages/server/tests/unit packages/server/tests/property
dev docker up && uv run pytest packages/server/tests/integration packages/server/tests/mcp   # Testcontainers PostgreSQL 17
uv run pytest e2e
(cd contracts && npx --yes @redocly/cli@2.97.0 lint openapi.yaml)
uv run python tools/check_mcp_tools.py
uv run python tools/check_contract_documents.py
uv run python tools/check_runbooks.py
uv run python tools/check_integrations.py
cd console && npm ci && npx ng test && npx ng build
uv run python tools/restore_drill.py   # a release check (restore-drill.yml on main): Docker, about 3 GB at scale 0.1
```

Run the narrowest tests for what you changed first; the full suite once before a push.

## Tests

- Unit tests for domain rules (no database, no framework); property-based tests (Hypothesis) for the pattern
  language and the claim state machine (claims.md, "Properties to test").
- Integration tests against PostgreSQL 17 in Testcontainers, with RLS on; never SQLite or an in-memory stand-in.
- Contract tests: server answers validate against `contracts/openapi.yaml`; MCP structured content equals the REST
  answer; hook parsers match the recorded fixtures in `packages/cli/tests/fixtures/hosts/`.
- Deterministic: fixed clocks in unit tests (the database clock port), no sleeps, no order dependence.
- Every test must be able to fail for a real bug. Write it first: run it and read the failure for the right reason,
  then write the code.
- Prove it without git: `uv run python tools/prove_in_copy.py --test <test> --mutant|--without|--baseline …` runs
  the tests in a copy, unchanged and once per change ([how](docs/development.md#prove-that-a-test-can-fail)). A
  reviewer proving committed code adds `--from-head`, so other people's uncommitted edits cannot move a mutant's line.

## Conventions

- American English in code, comments, docs, commits. Conventional Commits.
- Ids: TypeID-style `prefix_…` for platform records; devkit ids for items (`T-…`), plans (`P-…`), lessons (`L-…`).
- Errors: RFC 9457 problem details with a `type` slug from `contracts/openapi.yaml` (`ProblemType`).
- No plan or step labels in code, comments, commits or docs.
- Stay inside your file scope ([layout.md](docs/architecture/layout.md#file-scope-of-each-implementer)).
