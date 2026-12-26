# `firefly-baton-server`

`firefly-baton-server` is the firefly baton service: one pyfly application of bounded contexts (identity,
portfolio, work, execution, coordination, ledger, handoffs, inbox, knowledge and journal) on PostgreSQL 17. It
serves the REST API under `/v1`, MCP under `/mcp`, the live stream and the console's sign-in, and runs the
scheduler that expires leases and applies retention.

## Requirements

- Python 3.13.
- pyfly 26.11.8 from the git tag `v26.11.08` of
  [fireflyframework-pyfly](https://github.com/fireflyframework/fireflyframework-pyfly). The `pyfly` project on
  PyPI is unrelated; CI fails if the lockfile resolves it from there.
- PostgreSQL 17.

## Run

The server runs in Linux containers; the image is built from `deploy/docker/Dockerfile`. From a checkout, `uv run
baton-server` starts it from source for development and for the CI harness on macOS and Windows.

## See also

[Architecture overview](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/docs/architecture/overview.md) ·
[Repository layout and dependency rules](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/docs/architecture/layout.md) ·
[Data model](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/docs/architecture/data-model.md) ·
[REST contract](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/contracts/openapi.yaml)
