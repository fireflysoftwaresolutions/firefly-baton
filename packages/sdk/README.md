# `firefly-baton-sdk`

`firefly-baton-sdk` is the typed Python client of the firefly baton API: every REST operation as a typed call,
plus helpers that connect agents built with the Claude Agent SDK or the OpenAI Agents SDK to baton's claims,
sessions, and journal.

## Requirements

- Python 3.11 or later, on macOS, Windows, and Linux.
- `httpx` and `firefly-baton-protocol`. The host SDK helpers need an extra, and import the host SDK only when you
  call them:

| Extra | Installs | For |
| --- | --- | --- |
| `claude-agent-sdk` | `claude-agent-sdk` | Hook callbacks for agents built on the Claude Agent SDK |
| `openai-agents` | `openai-agents` | A tool guardrail for agents built on the OpenAI Agents SDK |

## See also

[REST contract](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/contracts/openapi.yaml) ·
[Packaging for agent hosts](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/contracts/packaging.md) ·
[Repository layout](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/docs/architecture/layout.md)
