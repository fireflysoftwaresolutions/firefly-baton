# `firefly-baton-sdk`

`firefly-baton-sdk` is the typed Python client of the firefly baton REST API. It is what the `baton` command uses,
and you can call it from your own tools: every operation takes and returns typed dictionaries generated from the API
contract, and the client handles idempotency keys, retries, timeouts, and error details for you.

## Requirements

- Python 3.11 or later, on macOS, Windows, and Linux.
- `httpx` and `firefly-baton-protocol`. The host SDK helpers need an extra, and import the host SDK only when you
  call them:

| Extra | Installs | For |
| --- | --- | --- |
| `claude-agent-sdk` | `claude-agent-sdk` | Hook callbacks for agents built on the Claude Agent SDK |
| `openai-agents` | `openai-agents` | A tool guardrail for agents built on the OpenAI Agents SDK |

## Use the client

```python
from baton_sdk import BatonClient, BatonProblemError

with BatonClient("https://baton.example.org", token) as baton:
    me = baton.get_me()
    print(me["member"]["display_name"])
    try:
        outcome = baton.create_claim(
            {"resource": {"kind": "path", "project": project_id, "patterns": ["src/api/**"]}, "mode": "exclusive"}
        )
    except BatonProblemError as problem:
        if problem.slug == "claim-conflict":
            print(problem.problem.get("conflicts"))
        raise
    for claim in baton.iterate(baton.list_claims, holder="me", live=True):
        print(claim["id"], claim["resource_key"])
```

| Behavior | What the client does |
| --- | --- |
| Types | Each operation's request and answer are `TypedDict`s from `baton_sdk.models`, generated from `contracts/openapi.yaml`. |
| Idempotency | Every POST, PUT, PATCH and DELETE sends an `Idempotency-Key`: yours, or one generated per call and reused by its retries, so a retry never applies twice. |
| Retries | Network errors, 429 (honoring `Retry-After`), 502, 503 and 504, three attempts with exponential backoff (`RetryPolicy`). |
| Timeouts | 3 seconds to connect and 10 to read (`timeout=httpx.Timeout(...)`). |
| Errors | An error answer raises `BatonProblemError` with the RFC 9457 body in `.problem`, its `.slug`, `.status`, `.title` and `.detail`; a server that cannot be reached raises `BatonUnavailableError`. |
| Pages | `iterate(list_operation, **filters)` follows `next_cursor` through every page. |
| Safety | Redirects are never followed, so a token never reaches another server; TLS is always verified (set `SSL_CERT_FILE` or `SSL_CERT_DIR` for a private CA); the token is never sent to the public sign-in endpoints. |

## Regenerate the models

After a change of `contracts/openapi.yaml`, regenerate the models; a test fails while they differ from the contract:

```bash
uv run python packages/sdk/tools/generate_models.py
```

## See also

[REST contract](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/contracts/openapi.yaml) ·
[Packaging for agent hosts](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/contracts/packaging.md) ·
[The baton command](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/packages/cli/README.md)
