# Contracts

The wire contracts of firefly baton v1. They are written before the implementation and changed only through the
Software architect (a contract change is a design decision: say why, update the ADR, keep v1 additive).

| Contract | What it covers |
| --- | --- |
| [openapi.yaml](openapi.yaml) | REST API v1: every resource and operation, schemas, cursor pages, RFC 9457 problems, idempotency keys, ETag and If-Match, security schemes, per-operation authorization (`x-baton-authorization`) |
| [mcp.md](mcp.md), [mcp-tools.json](mcp-tools.json) | MCP tools (input and output JSON Schemas, annotations), resources, prompts |
| [mcp-auth.md](mcp-auth.md) | OAuth 2.1 for MCP connectors with Keycloak; registration per host |
| [mcp-app.md](mcp-app.md) | The MCP App live board |
| [hooks.md](hooks.md) | The canonical hook event, host mappings, answers, timeouts, the outage buffer, fixtures |
| [events.md](events.md) | Journal entry catalog, hash chain, checkpoints, verification, export, live stream, webhooks |
| [packaging.md](packaging.md) | Host packages: plugins, skill, app definition, SDK helpers |

## Lint and validate

```bash
# OpenAPI 3.1: Redocly's recommended rules; the two redirect operations of the console sign-in are recorded in .redocly.lint-ignore.yaml
(cd contracts && npx --yes @redocly/cli@2.97.0 lint openapi.yaml)

# MCP tool schemas: every input and output schema is valid JSON Schema 2020-12 and every $ref resolves
uv run --with jsonschema python -c "import json; from jsonschema import Draft202012Validator as V; d=json.load(open('contracts/mcp-tools.json')); [V.check_schema({**t[k], '\$defs': d['\$defs']}) for t in d['tools'] for k in ('inputSchema', 'outputSchema')]; print(len(d['tools']), 'tools valid')"
```

CI runs both on every pull request that touches `contracts/` (Release engineer). The server's contract tests
validate real answers against `openapi.yaml` (R15.1), and the MCP tests compare each tool's structured content with
the REST answer of its operation (R11.3).

## Rules for changing a contract

1. Within v1, only additive changes: new operations, optional fields, enum values, problem types, event types.
2. Keep `mcp-tools.json` `$defs` equal to the OpenAPI components they mirror.
3. A new journal entry type goes into [events.md](events.md) with its subject, payload and emitting operation.
4. Re-run the two checks above and record the change in the ADR it touches.
