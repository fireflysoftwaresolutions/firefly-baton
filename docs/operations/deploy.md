# Deploy baton

This guide sets up a baton deployment for an organization: the database, the identity provider, the server
replicas, and the first admin. To try baton on one computer instead, follow [Getting started](../getting-started.md),
which runs PostgreSQL and Keycloak with Docker Compose.

## What a deployment is

| Part | What it does | Guide |
| --- | --- | --- |
| One or more server replicas | The image `ghcr.io/fireflysoftwaresolutions/firefly-baton-server`, stateless, behind a load balancer that terminates HTTPS | [Install and verify the server image](install-the-server-image.md) |
| PostgreSQL 17 | Every piece of state and the journal, with row-level security per organization | [The PostgreSQL guide](../../deploy/postgres/README.md) |
| A Keycloak realm | Signs Claude and ChatGPT connectors in, through baton's broker; the console signs people in at the deployment's provider | [The Keycloak realm](../../deploy/keycloak/README.md) |
| A checkpoint sink | A folder on storage outside the database host, where journal checkpoints are kept | [The journal](../concepts/journal.md) |
| Monitoring | Prometheus scraping each replica's management port, with baton's alert rules | [Monitor a deployment](monitor.md) |

Replicas keep nothing of their own: each one reads and writes PostgreSQL, and live updates reach every replica
through the database. Add replicas for capacity and availability.

## 1. Install PostgreSQL

Follow [the PostgreSQL guide](../../deploy/postgres/README.md#install-a-database): baton's settings file, the client
authentication file, `install.sql` as the superuser, a password for each login role, and the deployment check
`verify.sql`. The roles keep duties apart: `baton_owner` runs the migrations only, `baton_app` is what the server
connects as, and `baton_backup` takes the backups.

## 2. Set up the Keycloak realm

Import the `baton` realm and fill in its placeholders, as [the Keycloak guide](../../deploy/keycloak/README.md)
says: baton's public URL, the broker's client secret, and baton's admin client of the realm. The realm holds no
people: it sends every Claude and ChatGPT connector sign-in to baton's broker, and Keycloak itself calls the broker's
token and key endpoints, `/auth/broker/token` and `/auth/broker/jwks`. It calls them at baton's public URL, or at
`BATON_BACK_CHANNEL_URL` when you set it to an internal address of the replicas, such as
`http://baton.internal:8000`. The console signs people in at the deployment's provider, never at this realm. An
organization that signs its people in through its own Microsoft Entra ID, Google Workspace, or other OpenID Connect
provider sets that up later, in the console.

## 3. Prepare the database

Run the release's migrations as `baton_owner`, from a checkout of the release's tag:

```bash
git clone --branch v26.12.0 https://github.com/fireflysoftwaresolutions/firefly-baton.git && cd firefly-baton
uv sync
cd packages/server
PYFLY_DATA_RELATIONAL_URL='postgresql+asyncpg://baton_owner:…@db.example.internal:5432/baton' uv run alembic upgrade head
```

Or run them from the release's server image, which carries the same migrations and runs alembic from `/app`:

```bash
export PYFLY_DATA_RELATIONAL_URL=<the same baton_owner URL as in the commands above>
docker run --rm --env PYFLY_DATA_RELATIONAL_URL --entrypoint alembic \
  ghcr.io/fireflysoftwaresolutions/firefly-baton-server:26.12.0 upgrade head
```

Migrations only move forward, and the server never changes the schema itself. A replica whose code is newer than the
database's revision fails readiness until the migrations ran.

## 4. Configure and start the replicas

Write the settings of [Configure the server](../operations.md#configure-the-server) into the replicas' environment,
from your secret manager: the public URL, the database as `baton_app`, the console's client, baton's admin client
of the realm, the secret store's key ring, the checkpoint sink, and the trusted proxies. Then start the image on
each replica, as [Install and verify the server image](install-the-server-image.md#4-start-the-server) shows.

Where Claude and ChatGPT connectors sign in (`PYFLY_BATON_MCP_OAUTH_ENABLED=true`), the replicas also need the
connectors' issuer, `PYFLY_BATON_MCP_OAUTH_ISSUER` (`https://<keycloak>/realms/baton`), and the broker:
`PYFLY_BATON_BROKER_CLIENT_SECRET` (the realm's `BATON_BROKER_CLIENT_SECRET`), `PYFLY_BATON_BROKER_REDIRECT_URI`
(`https://<keycloak>/realms/baton/broker/baton/endpoint`, exactly), and a P-256 key ring in
`PYFLY_BATON_BROKER_SIGNING_KEYS` with its `PYFLY_BATON_BROKER_ACTIVE_SIGNING_KEY`
([the broker's signing keys](rotate-keys-and-tokens.md#the-brokers-signing-keys)). Every replica holds the same
ring. The server refuses to start with connectors on and any of these missing.

Set `PYFLY_BATON_TRUSTED_PROXIES` to the IP addresses that the load balancer or reverse proxy connects to the
replicas from, comma-separated. It is the only setting that decides whose `X-Forwarded-For` header counts:

- baton reads the header only when the direct peer is a listed proxy, and takes the first address from the right
  that is not a listed proxy as the caller's.
- The server starts Uvicorn with Uvicorn's own forwarded header handling off, so `FORWARDED_ALLOW_IPS` changes
  nothing. A proxy on the replica's own host, such as `127.0.0.1`, counts only when you list it.
- A caller that connects directly, from any address, keeps its own address whatever header it sends. The sign-in
  limit (20 starts at once, then one every 30 seconds per address) and the device-code limit apply to that address.
- A proxy you do not list puts everyone behind it in one bucket of those limits, so list every proxy that connects
  to the replicas.

baton does not read `X-Forwarded-Proto` either; it takes its addresses from `PYFLY_BATON_PUBLIC_URL`.

Point the load balancer's health check at `/actuator/health/readiness` on the management port, `9090`, and keep that
port on the internal network ([Monitor a deployment](monitor.md#the-management-port) says how).

Keycloak must reach the replicas' `/auth/broker/token` and `/auth/broker/jwks` at the address its realm names, the
public URL or `BATON_BACK_CHANNEL_URL`: allow that path from Keycloak through your network rules.

## 5. Let Claude, ChatGPT, and cloud sessions reach baton

Claude's and ChatGPT's connectors call baton from the vendors' own servers, never from the person's computer, and
cloud sessions call it from the vendors' cloud. Skip this step when your people use only the console and agents on
their own devices, such as Claude Code and Codex.

### Publish two hosts over HTTPS on port 443

The vendors reach baton from the public internet over HTTPS on port 443, so publish both hosts there, on the default
port, with no port in their addresses, and with a certificate from a public certificate authority:

| Host | What the vendors call there |
| --- | --- |
| baton's public URL, `PYFLY_BATON_PUBLIC_URL`, such as `https://baton.example.org` | The tools at `/mcp` and `/mcp/all`, and the protected resource metadata under `/.well-known/oauth-protected-resource`, which names the realm |
| Keycloak's public host, the one `PYFLY_BATON_MCP_OAUTH_ISSUER` names | The realm under `/realms/baton`, where a connector registers its client and gets its tokens. Publish only `/realms/` and `/resources/` there ([the Keycloak guide](../../deploy/keycloak/README.md)) |

People's browsers reach the same two hosts when they connect a chat: Keycloak's sign-in page, then baton's broker
and console. An address on a private network, or on another port, works only for agents on people's own devices.

### Allow the vendors through your firewall

Skip this when nothing limits who connects to the two hosts. When a firewall or an IP allowlist does, allow each
vendor's published ranges on both hosts:

| Vendor | Its servers call baton for | Allowlist entry |
| --- | --- | --- |
| Anthropic | Claude connectors: claude.ai, Claude Desktop, Cowork, and the mobile apps | The ranges that [Anthropic's IP addresses page](https://platform.claude.com/docs/en/api/ip-addresses) lists for connectors, among its outbound addresses |
| OpenAI | The ChatGPT app | The ranges in [`chatgpt-connectors.json`](https://openai.com/chatgpt-connectors.json), which [OpenAI's IP egress ranges page](https://developers.openai.com/api/docs/guides/ip-addresses) names for ChatGPT's plugins and connectors |

OpenAI's ranges change as its infrastructure changes, so fetch the file regularly and update your allowlist from it.
This prints one range a line:

```bash
curl -fsSL https://openai.com/chatgpt-connectors.json | jq -r '.prefixes[] | .ipv4Prefix // .ipv6Prefix'
```

Every customer of a vendor shares its ranges: a call from them shows that it came through the vendor, not who sent
it. baton still checks every call's token and its scopes.

### Tell people the entry for their cloud sessions

A cloud session reaches baton only through its environment's network allowlist, which each person sets for their
own environment:

| Cloud platform | Allowlist entry |
| --- | --- |
| Claude Code on the web and cloud sessions, on Anthropic's cloud | baton's host, such as `baton.example.org`, under the environment's **Network access**, **Limited**, **Allowed domains** ([Claude Code cloud sessions](../../integrations/claude-code-cloud/README.md#set-up-the-cloud-environment)) |
| Codex cloud, on OpenAI's cloud | baton's host, such as `baton.example.org`, in the environment's **Internet access** allowlist ([Codex cloud](../../integrations/codex-cloud/README.md#set-up-the-environment)) |

Both also allow the hosts their setup script downloads baton from, which their pages list. Neither needs Keycloak's
host: a cloud session signs in with the person's connector token.

What each individual plan allowed on each surface at the last release check is on that surface's page, under
**Release check**, such as [Connect Claude](../connect-claude.md#release-check).

## 6. Create the organization and its first admin

Create the admin's account in the realm, then the organization, as
[Operations: create the organization](../operations.md#create-the-organization) shows. The admin's first sign-in
makes them the organization's admin; they invite everyone else from **Organization**, then **People**.

## 7. Watch it and back it up

Scrape the metrics, load the alert rules, and set up daily base backups and continuous WAL archiving:
[Monitor a deployment](monitor.md) and [Back up and restore](back-up-and-restore.md).

## Run the local stack with Docker Compose

`deploy/compose/compose.yaml` runs PostgreSQL 17 and Keycloak on your computer, for development and trials; the
server runs beside it, and Keycloak calls its broker back as `host.docker.internal`.
[Getting started](../getting-started.md) walks through it with a demo team, and
[the Compose guide](../../deploy/compose/README.md) lists its commands, its secrets, chat connectors, and WAL
archiving.

## See also

[Operations](../operations.md) · [Configuration reference](../reference/configuration.md) ·
[Upgrade a deployment](upgrade.md) · [Architecture overview](../architecture/overview.md)
