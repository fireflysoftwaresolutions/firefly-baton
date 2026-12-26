# Contracts

The wire contracts of firefly baton v1. They are written before the implementation and changed only through the
Software architect (a contract change is a design decision: say why, update the ADR, keep v1 additive).

| Contract | What it covers |
| --- | --- |
| [openapi.yaml](openapi.yaml) | REST API v1: every resource and operation, schemas, cursor pages, RFC 9457 problems, idempotency keys, ETag and If-Match, security schemes, per-operation authorization (`x-baton-authorization`), the sort order of every list (`x-baton-sort`), `as_of` on every read (`x-baton-as-of` where it does not apply), idempotency without a key (`x-baton-idempotency`), operations not served in v1 (`x-baton-release: next` for the next release, `later` for what waits on a lifted requirement) |
| [mcp.md](mcp.md), [mcp-tools.json](mcp-tools.json) | MCP tools (input and output JSON Schemas, annotations), resources, prompts |
| [mcp-auth.md](mcp-auth.md) | OAuth 2.1 for MCP connectors with Keycloak; registration per host |
| [mcp-app.md](mcp-app.md) | The MCP App live board |
| [hooks.md](hooks.md) | The canonical hook event, host mappings, answers, timeouts, the outage buffer, fixtures |
| [events.md](events.md) | Journal entry catalog, hash chain, checkpoints, verification, export, live stream, webhooks |
| [packaging.md](packaging.md) | Host packages: plugins, skill, app definition, SDK helpers, `baton watch` |
| [schemas/](schemas/) | The built-in registry documents (ADR 0033): meta-schemas (`meta/*.schema.json`, JSON Schema 2020-12), eleven item types, fourteen result kinds, five check kinds, five evidence kinds and five capabilities, each `<name>.v<version>.json`, served as namespace `baton` at `/v1/schemas` |
| [playbooks/](playbooks/) | The six built-in playbooks (ADR 0034): market research, document generation, document analysis, data analysis, code change, and the single-step procedure |

## Lint and validate

```bash
# OpenAPI 3.1: Redocly's recommended rules; the two redirect operations of the console sign-in are recorded in .redocly.lint-ignore.yaml
(cd contracts && npx --yes @redocly/cli@2.97.0 lint openapi.yaml)

# MCP tool schemas: every input and output schema is valid JSON Schema 2020-12 and every $ref resolves
uv run python tools/check_mcp_tools.py

# Registry documents: each valid against its meta-schema, embedded schemas safe, references between them resolve,
# playbooks well formed (one transition per outcome, every step reachable and able to reach the end)
uv run python tools/check_contract_documents.py
```

CI runs both on every pull request that touches `contracts/` (Release engineer). The server's contract tests
validate real answers against `openapi.yaml`, and the MCP tests compare each tool's structured content with
the REST answer of its operation.

## Rules for changing a contract

1. Within v1, only additive changes: new operations, optional fields, enum values, problem types, event types.
2. Keep `mcp-tools.json` `$defs` equal to the OpenAPI components they mirror, and give every tool's `inputSchema`
   and `outputSchema` `type: "object"` at its top (MCP requires it, also around an `anyOf`).
3. A new journal entry type goes into [events.md](events.md) with its subject, payload and emitting operation.
4. Re-run the checks above and record the change in the ADR it touches.
5. A registry document is immutable once released: change it by adding `<name>.v<n+1>.json`, never by editing a
   released version.
6. Every new list operation declares `x-baton-sort` with the id last, and a key that can be null says where nulls go
   (`nulls: last`, as `listInbox`); every new read of state takes `AsOf` and
   `MinPosition` and answers `Baton-Journal-Position`; every new mutating operation takes `Idempotency-Key` or says
   why not in `x-baton-idempotency` (ADR 0035, ADR 0036).
