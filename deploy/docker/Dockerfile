# syntax=docker/dockerfile:1@sha256:572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183
#
# The firefly baton server image. Build from the repository root:
#   docker build --file deploy/docker/Dockerfile --tag firefly-baton-server .
# The build installs the server from uv.lock (pyfly from its git tag) into a virtual environment and builds the
# console and the MCP App live board from console/package-lock.json; the runtime stage copies only that environment,
# the built console and board, the database migrations, baton's LICENSE and NOTICE, and runs as an unprivileged user.
# Base images are pinned by digest.

ARG PYTHON_IMAGE=python:3.13.18-slim-trixie@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534
ARG NODE_IMAGE=node:26.13.0-trixie-slim@sha256:5adad64f9a1fca2d51972caa65983634c8a774eb300d72b20f7f2a0f60368072

FROM ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d3904aad8d0bd010539001d36c8e2188b981e1334471a90c4a1d93bb490 AS uv

# The console the server serves under / (ADR 0018) and the live board it serves as the MCP App ui://baton/board: their
# packages from the lockfile with install scripts off, the brand copies synced from brand/, then the production
# builds. The console's license list gets the Lucide license, whose icons brand/icons compiles into the console's
# scripts; the board is one file that carries its licenses itself (projects/live-board/build/inline.mjs). Node and
# the packages stay in this stage.
FROM ${NODE_IMAGE} AS console
ENV NG_CLI_ANALYTICS=false \
    NPM_CONFIG_UPDATE_NOTIFIER=false
WORKDIR /src/console
COPY console/package.json console/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm \
    npm ci --ignore-scripts --no-audit --no-fund
COPY brand /src/brand
COPY console ./
RUN node scripts/sync-brand.mjs \
    && npx --no ng build console \
    && { cat dist/console/3rdpartylicenses.txt \
         && printf 'Package: lucide (the icons of brand/icons, compiled into the console)\nLicense: "ISC"\n\n' \
         && cat /src/brand/icons/LICENSE \
         && printf '\n%s\n' '--------------------------------------------------------------------------------'; } \
       > dist/console/browser/3rdpartylicenses.txt \
    && npm run build:board

FROM ${PYTHON_IMAGE} AS build
# git fetches pyfly from its tag; it stays in this stage.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.13 \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src

# The dependencies first, from the lockfile alone, so that a source change reuses this layer.
COPY pyproject.toml uv.lock ./
COPY packages/protocol/pyproject.toml packages/protocol/
COPY packages/server/pyproject.toml packages/server/
COPY packages/sdk/pyproject.toml packages/sdk/
COPY packages/cli/pyproject.toml packages/cli/
COPY packages/devkit-import/pyproject.toml packages/devkit-import/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --no-install-workspace --package firefly-baton-server

# Then the server and the protocol package it imports, installed as wheels.
COPY packages/protocol packages/protocol
COPY packages/server packages/server
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --package firefly-baton-server

FROM ${PYTHON_IMAGE} AS runtime
LABEL org.opencontainers.image.title="firefly-baton-server" \
      org.opencontainers.image.description="The firefly baton server" \
      org.opencontainers.image.source="https://github.com/fireflysoftwaresolutions/firefly-baton" \
      org.opencontainers.image.licenses="Apache-2.0"
# The server runs from its virtual environment and installs nothing at run time: the base image's pip, with the
# packages it vendors, and ensurepip's bundled pip wheel leave the runtime stage, so they are not shipped or scanned.
# CPython's dbm modules link libraries baton never needs, since it never imports dbm: _dbm links Berkeley DB (libdb5.3,
# Sleepycat license), which only Debian's PAM still uses after the module goes; _gdbm links GNU dbm (libgdbm6t64,
# GPL-3.0-or-later), which nothing else uses, so its package goes too (dpkg refuses if something still depends on it).
RUN python -m pip uninstall --yes --no-input --root-user-action=ignore pip \
    && rm -rf /usr/local/lib/python3.13/ensurepip/_bundled \
    && rm -f /usr/local/lib/python3.13/lib-dynload/_dbm*.so /usr/local/lib/python3.13/lib-dynload/_gdbm*.so \
    && dpkg --purge libgdbm6t64 \
    && groupadd --system --gid 10001 baton \
    && useradd --system --uid 10001 --gid baton --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin baton
COPY --from=build --chown=root:root /app/.venv /app/.venv
# The contract documents the server reads at run time: MCP tool definitions, the OpenAPI contract, the catalog of
# journal entry types (events.md), the built-in registry schemas and playbooks. Owned by root, so the server can read
# them and never change them.
COPY --chown=root:root contracts /app/contracts
# The built console, served under / with the licenses of the packages its bundles hold; owned by root like the
# contracts, so the server reads it and never changes it.
COPY --from=console --chown=root:root /src/console/dist/console/browser /app/console
# The live board, where the server reads it by default (baton.mcp.board-html changes it).
COPY --from=console --chown=root:root /src/console/dist/live-board/mcp-app/index.html /app/mcp-app/index.html
# baton's license and its notice, with the attributions its Apache-2.0 dependencies ask for.
COPY --chown=root:root LICENSE NOTICE /app/
# The migrations a deployment runs as baton_owner before it replaces the replicas (docs/operations/upgrade.md): alembic,
# installed with the server, finds them from /app, the working directory, as it does from packages/server:
#   docker run --rm --env PYFLY_DATA_RELATIONAL_URL --entrypoint alembic <image> upgrade head
COPY --chown=root:root packages/server/alembic.ini /app/alembic.ini
COPY --chown=root:root packages/server/migrations /app/migrations
# A replica runs 4 Uvicorn workers on 4 vCPUs (ADR 0057); PYFLY_SERVER_WORKERS changes it, and with it the
# connections the replica takes from PostgreSQL's max_connections (deploy/postgres/postgresql.baton.conf). With more
# than one worker, baton-server keeps the workers' metrics in a directory of its own that it makes at each start,
# under /tmp unless PROMETHEUS_MULTIPROC_DIR names another, so one scrape of the management port answers for every
# worker. OTEL_TRACES_SAMPLER=always_on traces every request: the OpenTelemetry SDK's default sampler follows the
# caller's traceparent, so a request sent with its sampled flag off would not be traced. Sample in a collector instead.
ENV PATH=/app/.venv/bin:$PATH \
    BATON_CONTRACTS_DIR=/app/contracts \
    OTEL_TRACES_SAMPLER=always_on \
    PYFLY_BATON_CONSOLE_DIR=/app/console \
    PYFLY_SERVER_WORKERS=4 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
USER 10001:10001
# pyfly's default server port (PYFLY_SERVER_PORT changes it).
EXPOSE 8080
# The actuator's health on the internal management port (PYFLY_MANAGEMENT_SERVER_PORT changes it): 200 while the
# server and its database are up, 503 otherwise. The image has no curl, so the standard library asks.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --start-interval=2s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PYFLY_MANAGEMENT_SERVER_PORT', '9090') + '/actuator/health', timeout=4)"]
ENTRYPOINT ["baton-server"]
