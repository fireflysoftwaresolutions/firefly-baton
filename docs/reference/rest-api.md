# REST API

This page is an overview of baton's REST API: where it lives, how requests authenticate, and the rules every
operation follows (pages, retries, versions, and past moments), for when you call it from a program. The contract,
with every operation and field, is [`contracts/openapi.yaml`](../../contracts/openapi.yaml).

## Where it is

| Address | What it serves |
| --- | --- |
| `https://<your baton>/v1/…` | The REST API, version 1 |
| `https://<your baton>/v1/meta` | Without a token: the service, its version, its limits, and the sign-in endpoints |
| `https://<your baton>/v1/stream` | Live updates as server-sent events |
| `https://<your baton>/auth/…` | The console's sign-in |
| `https://<your baton>/mcp`, `/mcp/all` | The MCP server; see [MCP tools](mcp-tools.md) |
| `https://<your baton>/.well-known/oauth-protected-resource/mcp` | The protected resource metadata of the MCP server |

The Python SDK (`firefly-baton-sdk`) is a typed client of every operation; the `baton` command is built on it.

## Authentication

| Credential | How it is sent | Who uses it |
| --- | --- | --- |
| A baton token | `Authorization: Bearer btn_<kind>_…`, where the kind is a device, a session, a delegation, a service account, a connector, or an admin token | The `baton` command, hooks, the SDK, chat connectors with a token |
| The console session | The `__Host-baton_session` cookie, with the `X-Baton-CSRF` header on every change | The console |
| An OAuth access token | `Authorization: Bearer …` at `/mcp` only, from the organization's Keycloak realm | Claude and ChatGPT connectors that signed in |

Every credential belongs to one organization, so no path names one. A record of another organization answers
`404`. Rights are the organization role, the project role, and the token's scopes together; an agent never has more
than its person. Admin operations need a console session signed in within 15 minutes, or an admin token.

## Rules every operation follows

| Rule | What it means for you |
| --- | --- |
| **Versions** | `/v1` changes only by adding fields and values. Ignore fields you do not know, and treat an unknown value as other. A breaking change ships as `/v2`, and `/v1` stays at least 6 months with `Deprecation` and `Sunset` headers |
| **Pages** | Lists take `limit` (50 by default, 500 at most) and an opaque `cursor`, and answer `{"items": […], "next_cursor": …}`. Each list declares its sort keys, with the id last, so pages never repeat or skip a row |
| **Retries** | Every change accepts an `Idempotency-Key`. The same key within 24 hours answers the first answer again, with `Idempotency-Replayed: true`; the same key with another body answers `idempotency-key-reuse`. Operations that are idempotent by nature say why they take no key |
| **Concurrency** | A versioned record answers `ETag: "<version>"`. Its change needs `If-Match` or `base_version` (`428` without one); an old version answers `412 stale-version` with the current record |
| **Errors** | RFC 9457 problem details; see [Problem types](problem-types.md) |
| **Time** | The server's clock only. A claim's end comes with `seconds_remaining`, so clients never compare clocks |
| **Text** | Text people write comes as `AuthoredText`: the text and its author. Text meant for agents is framed as quoted data |
| **Ids** | TypeIDs such as `ses_01jf…` for platform records; work items carry their type's prefix (`RS-…`, `DOC-…`); a project key such as `acme/payments` resolves with `GET /v1/projects:resolve` |
| **Past moments** | Every read of state takes `as_of`, a journal position or an RFC 3339 time, and answers `Baton-Journal-Position`; `Baton-Min-Position` reads at least your own last write. A read that cannot answer a past moment yet refuses `as_of` with 422 `validation` at `/query/as_of` before it reads anything, never with the present state. See [Time travel](../concepts/time-travel.md) |
| **Definitions** | A write names the exact version of the type, kind, or playbook it follows, and is validated against it |

## Example

```bash
curl -s https://baton.example.org/v1/meta
curl -s -H "Authorization: Bearer $BATON_TOKEN" "https://baton.example.org/v1/projects:resolve?key=acme/eu-fee-launch"
```

The first answer is the service's information. The second answer is the project, with the id the other operations
take:

```text
{"project":{"id":"prj_…","key":"acme/eu-fee-launch","name":"EU fee launch",…
```

## See also

[REST contract](../../contracts/openapi.yaml) · [Events and hooks](events-and-hooks.md) · [MCP tools](mcp-tools.md) ·
[ADR 0014: versioning, concurrency, idempotency](../adr/0014-api-versioning-concurrency-idempotency.md)
