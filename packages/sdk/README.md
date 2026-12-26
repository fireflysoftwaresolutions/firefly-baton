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

For the steps per SDK and API, and the baton commands that make the program's token, see
[Connect programs built on an agent SDK or API](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/docs/connect-sdk-and-api.md).

## Install

The SDK is on no package index: a program depends on the SDK's wheel on baton's GitHub release, by its address and
its SHA-256. Find both wheels' hashes in the release's `SHA256SUMS` (replace `v26.12.0` with the release you use):

```bash
gh release download v26.12.0 --repo fireflysoftwaresolutions/firefly-baton --pattern SHA256SUMS --output - | grep -E 'firefly_baton_(sdk|protocol)-.*\.whl'
```

Name the SDK's wheel in your `pyproject.toml`, with its hash after `#sha256=`, and an extra for a host SDK helper
before the `@`:

```toml
[project]
dependencies = [
    "firefly-baton-sdk[claude-agent-sdk] @ https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/v26.12.0/firefly_baton_sdk-26.12.0-py3-none-any.whl#sha256=<64 hex>",
]
```

The SDK's wheel names `firefly-baton-protocol` the same way, by its wheel on the same release and its SHA-256, so no
installer asks an index for either name. `uv lock` records the SHA-256 of both wheels, and `uv sync --locked` stops
at a file whose hash differs.

With pip, list both wheels in your requirements file, each by its address with its hash:

```text
firefly-baton-sdk @ https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/v26.12.0/firefly_baton_sdk-26.12.0-py3-none-any.whl --hash=sha256:<64 hex>
firefly-baton-protocol @ https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/v26.12.0/firefly_baton_protocol-26.12.0-py3-none-any.whl --hash=sha256:<64 hex>
```

Then install with `pip install --require-hashes -r requirements.txt`. In that mode, pip needs every other package of
the file pinned with its hash too.

To upgrade, change the version in both places of each address, the tag and the filename, and the hash, then lock
again. Never add the SDK by name (`uv add firefly-baton-sdk`, `pip install firefly-baton-sdk`): whoever registers
baton's names on an index would get their package installed in its place. A git address of the repository with
`#subdirectory=packages/sdk` is no supported source either: it builds from source and asks an index for the
protocol.

The SDK and the `baton` command come from the same release; the command's own install is in
[its README](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/packages/cli/README.md#install).

## Use the client

```python
from baton_sdk import BatonClient, BatonProblemError

with BatonClient("https://baton.example.org", token) as baton:
    me = baton.get_me()
    if me["member"] is not None:  # None for a service account acting for nobody
        print(me["member"]["display_name"])
    try:
        outcome = baton.create_claim(
            {"resource": {"kind": "path", "project": project_id, "patterns": ["chapters/2/**"]}, "mode": "exclusive"}
        )
    except BatonProblemError as problem:
        if problem.slug == "claim-conflict":
            print(problem.problem.get("conflicts"))
        raise
    for claim in baton.iterate(baton.list_claims, holder="me", live=True):
        print(claim["id"], claim["resource_key"])
    print(baton.get_plan_work_markdown("P-ii8hy6i0cnzb"))
```

| Behavior | What the client does |
| --- | --- |
| Operations | One method per operation of `contracts/openapi.yaml`, named after its `operationId` in snake case (`getPlanWork` is `get_plan_work`), generated in `baton_sdk.operations`: path parameters first, then the body, then keyword-only query parameters, `version` for `If-Match`, `min_position`, `access_reason` and `idempotency_key`. A read that also answers Markdown has a second method ending in `_markdown` that returns the text. |
| Types | Each operation's request and answer are `TypedDict`s from `baton_sdk.models`, generated from the same contract. |
| Streams | `export_journal(chain=…)` yields a journal export's lines as they arrive; `stream_events(member="me")` yields the live events (`LiveEvent`). |
| Idempotency | Every POST, PUT, PATCH and DELETE sends an `Idempotency-Key`: yours, or one generated per call and reused by its retries, so a retry never applies twice. |
| Retries | Network errors, 429 (honoring `Retry-After`), 502, 503 and 504, three attempts with exponential backoff (`RetryPolicy`). |
| Timeouts | 3 seconds to connect and 10 to read (`timeout=httpx.Timeout(...)`). |
| Errors | An error answer raises `BatonProblemError` with the RFC 9457 body in `.problem`, its `.slug`, `.status`, `.title` and `.detail`; a server that cannot be reached raises `BatonUnavailableError`. |
| Person confirmations | Pass `confirm=` a callable to wait for a person-only write the device token makes (ADR 0047): it gets the 403 `person-confirmation-required` problem, returns the `pcf_` id its person approved in the console, and the client sends the same request again with the same idempotency key and `X-Baton-Confirmation`. |
| Pages | `iterate(list_operation, **filters)` follows `next_cursor` through every page, and stops with `BatonError` if the server repeats a cursor. |
| Journal positions | Every read answers its position in the journal; `position` holds the latest one for the calling thread, and `on_position=` a callable hears each one (see [Read at least a state you saw](#read-at-least-a-state-you-saw)). |
| Safety | Redirects are never followed, so a token never reaches another server; TLS is always verified (set `SSL_CERT_FILE` or `SSL_CERT_DIR` for a private CA); the token is never sent to the public sign-in endpoints. |

## Read at least a state you saw

Every read answers the journal position of the state it read (`Baton-Journal-Position`). The client keeps the latest
one in `position`, an `AnswerPosition`: `position` is the number, and `as_of` is the commit time a read of a past
moment resolved to (`Baton-As-Of`), or `None` for a current read. A write answers no position and leaves `position`
as it was. Each thread sees its own latest answer.

Pass the number to a later read as `min_position`, and baton answers from state at or after it, on any replica; past
the organization's head it answers 422 `as-of-in-future`:

```python
with BatonClient("https://baton.example.org", token) as baton:
    baton.get_plan_work("P-ii8hy6i0cnzb")
    seen = baton.position  # AnswerPosition(position=1204330, as_of=None)
    if seen is not None:
        baton.list_claims(holder="me", min_position=seen.position)
    baton.get_plan_work("P-ii8hy6i0cnzb", as_of="2026-12-20T17:00:00Z")
    print(baton.position)  # AnswerPosition(position=1198207, as_of='2026-12-20T16:59:58Z')
```

To keep every position, for example the highest one across threads, pass `on_position=` a callable: the client calls
it with each answer's `AnswerPosition`, in the thread that made the call.

## Regenerate the models and operations

After a change of `contracts/openapi.yaml`, regenerate `baton_sdk/models.py` and `baton_sdk/operations.py`; a test
fails while either differs from the contract:

```bash
uv run python packages/sdk/tools/generate_models.py
```

## See also

[REST contract](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/contracts/openapi.yaml) ·
[Packaging for agent hosts](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/contracts/packaging.md) ·
[The baton command](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/packages/cli/README.md)
