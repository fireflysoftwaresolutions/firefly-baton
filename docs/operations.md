# Operations

This guide is for the person who runs a baton deployment: it configures the server, creates the organization, and
sets retention and legal hold, and it leads to the guide of every other operator's task.

A deployment is one or more stateless server replicas, one PostgreSQL 17 database, and the deployment's identity
provider, such as a Keycloak realm, serving one organization or more. Each organization may sign its people in
through its own Microsoft Entra ID, Google Workspace, or other OpenID Connect provider, which its admins set up
without you. Keycloak is needed where chat connectors sign in. The server keeps no state of its own: every replica
reads and writes PostgreSQL.

## Operator's tasks

| Task | Guide |
| --- | --- |
| Set up a deployment: PostgreSQL, Keycloak, the replicas, the first admin | [Deploy baton](operations/deploy.md) |
| Get the server image and prove the release workflow built it | [Install and verify the server image](operations/install-the-server-image.md) |
| Configure the server | [Configure the server](#configure-the-server), below, and the [configuration reference](reference/configuration.md) |
| Create the organization and its first admin | [Create the organization](#create-the-organization), below |
| Run a scheduled job now, such as the hourly sign-in notices, or list them | [Run a scheduled job now](#run-a-scheduled-job-now), below |
| Keep its data safe, and prove a restore before each release | [Back up and restore](operations/back-up-and-restore.md) |
| After a restore, apply again the erasures and revocations it lost (`baton-server erasures reapply`, `baton-server revocations reapply`), create again the open data requests it lost (`baton-server data-requests reapply`), and replace an erased only admin (`baton-server admins add`) | [Restore runbook](operations/runbooks/restore.md) |
| Move to a newer release | [Upgrade a deployment](operations/upgrade.md) |
| Watch its health, metrics, and alerts | [Monitor a deployment](operations/monitor.md) |
| Replace tokens, keys, and passwords | [Rotate keys and tokens](operations/rotate-keys-and-tokens.md) |
| Let organizations sign in through their own provider: the key ring, the second factor of break-glass admins, providers on a private network | [Identity and sign-in](concepts/identity-and-sign-in.md), and the admins' guides from [Set up Microsoft Entra ID](how-to/set-up-microsoft-entra-id-sign-in.md) |
| Set how long the journal keeps entries, or hold everything | [Set retention and legal hold](#set-retention-and-legal-hold), below |
| Recover from a failure | [Recover from failures](#recover-from-failures), below |
| Publish a version (maintainers) | [Release a version](operations/release.md) |

## Configure the server

Every setting comes from the environment: a key `baton.public-url` is read from `PYFLY_BATON_PUBLIC_URL`, and
`pyfly.data.relational.url` from `PYFLY_DATA_RELATIONAL_URL`. A value the server cannot run with stops it at
startup, naming the key.

| Variable | What it sets |
| --- | --- |
| `PYFLY_PROFILES_ACTIVE` | `prod` (the default) requires an HTTPS public URL, the identity provider, and the secret store's key ring; `dev` allows a plain-HTTP loopback address such as `http://127.0.0.1:8000` |
| `PYFLY_BATON_PUBLIC_URL` | The origin people and agents reach, such as `https://baton.example.org`; the MCP resource is its `/mcp` |
| `PYFLY_DATA_RELATIONAL_URL` | The database, as `baton_app`: `postgresql+asyncpg://baton_app:…@db.example.internal:5432/baton` |
| `PYFLY_SERVER_HOST`, `PYFLY_SERVER_PORT` | Where the server listens; `0.0.0.0` and `8080` by default |
| `PYFLY_BATON_SHUTDOWN_DRAIN_DELAY` | Seconds a replica keeps serving after `SIGTERM` while readiness fails, so the load balancer moves away first; `5` by default, `0` stops at once |
| `PYFLY_BATON_OIDC_ISSUER`, `PYFLY_BATON_OIDC_CLIENT_ID`, `PYFLY_BATON_OIDC_CLIENT_SECRET` | The deployment's provider: the console's sign-in client, such as `https://id.example.org/realms/baton` and `baton-console`; all three or none |
| `PYFLY_BATON_OIDC_PROVIDER_NAME` | What the console's sign-in button names, such as `Acme sign-in` |
| `PYFLY_BATON_MCP_OAUTH_ENABLED` | `true` turns on sign-in through Claude and ChatGPT connectors; off, `/mcp` accepts baton tokens only |
| `PYFLY_BATON_KEYCLOAK_BASE_URL`, `PYFLY_BATON_KEYCLOAK_REALM`, `PYFLY_BATON_KEYCLOAK_CLIENT_ID`, `PYFLY_BATON_KEYCLOAK_CLIENT_SECRET` | baton's own admin client of the realm (`baton-resource`), which connector sign-in needs |
| `PYFLY_BATON_TRUSTED_PROXIES` | The IP addresses of the proxies whose forwarded headers baton trusts, comma-separated. It is the only setting that decides whose `X-Forwarded-For` counts: Uvicorn's own forwarded header handling is off, so `FORWARDED_ALLOW_IPS` changes nothing ([Deploy baton](operations/deploy.md#4-configure-and-start-the-replicas)) |
| `PYFLY_BATON_CHECKPOINT_SINK_KIND`, `PYFLY_BATON_CHECKPOINT_SINK_DIRECTORY` | `directory` and a path: where journal checkpoints are kept outside the database |
| `PYFLY_BATON_IDENTITY_PRIVATE_ISSUERS` | Hosts of organizations' providers that may resolve to private, unique local, or loopback addresses, comma-separated, for a provider on your own network; baton refuses such addresses otherwise, and cloud metadata addresses always |
| `PYFLY_BATON_IDENTITY_DNS_NAMESERVERS` | The resolvers baton asks for the TXT records of verified domains, as `host` or `host:port`, comma-separated; empty, the system's |
| `PYFLY_BATON_SECRETS_KEYS`, `PYFLY_BATON_SECRETS_ACTIVE_KEY` | The secret store's key ring, `k2026=<32 random bytes in base64url>`, and the id of the active key; the `prod` profile refuses to start without them. See [Rotate keys and tokens](operations/rotate-keys-and-tokens.md#the-secret-stores-key-ring) |
| `BATON_CONTRACTS_DIR` | The folder of the contract documents the server reads; the image sets `/app/contracts` |

The [configuration reference](reference/configuration.md) lists every key, with its type, default, and variable.

The Keycloak realm and the settings it needs from baton are in [the realm's guide](../deploy/keycloak/README.md);
the database installation is in [the PostgreSQL guide](../deploy/postgres/README.md). With connector sign-in on, the
protected resource metadata names your realm:

```bash
curl -s https://baton.example.org/.well-known/oauth-protected-resource/mcp
```

The answer starts with `{"resource":"https://baton.example.org/mcp","authorization_servers":["https://id.example.org/realms/baton"]`.

## Create the organization

A new deployment has no organization until you create it with its first admin. The admin needs an account in the
realm first; its user ID is the subject baton binds.

1. Create the admin's account in Keycloak, and read its ID. With Keycloak's admin CLI, inside the Keycloak
   container (it asks for Keycloak's admin password):

   ```bash
   /opt/keycloak/bin/kcadm.sh config credentials --server http://localhost:8080 --realm master --user admin
   /opt/keycloak/bin/kcadm.sh create users -r baton -s username=sam -s email=sam@example.org -s emailVerified=true -s enabled=true
   /opt/keycloak/bin/kcadm.sh get users -r baton -q username=sam -q exact=true --fields id --format csv --noquotes
   ```

   Set a password for the account, or let the person set one, as your realm does it.

2. With the server's settings in the environment, create the organization:

   ```bash
   baton-server bootstrap --slug example --name "Example" \
     --admin-issuer https://id.example.org/realms/baton --admin-subject <the ID from step 1>
   ```

   It prints `organization example created (…); sign in to the console as <subject> at <issuer> to become its admin`,
   and refuses when an organization exists already, unless `--allow-additional` adds another one.

3. The admin signs in to the console. The first sign-in redeems the binding and makes them the organization's admin;
   they invite everyone else from **Members**.

## Run a scheduled job now

The server runs its jobs on schedules: the claim and session sweeps every second, the sign-in notices and link expiry
at ten past each hour, the domain checks at 41 past, and the retention and verification jobs each night from 02:20
UTC. To run one now, use `baton-server job` on a host that has the server's configuration and database credentials,
as for `bootstrap`. It adds no HTTP route and needs no other right.

A job with a lock runs once across the replicas. Before each run, a replica's scheduler takes the job's lock, a
PostgreSQL advisory lock named in the `LOCK` column of `baton-server job ls`. A replica that finds the lock taken skips
that run. The lock is given back when the run ends or fails, at the latest at the lock's ttl, and at once when the
replica's database connection drops. Jobs with `-` in that column, such as the claim sweep and the live fan-out, run
on every replica by design: each replica sweeps or serves its own part. `baton-server job run` takes the same lock, so
it never runs beside a replica's run of the job. When a replica runs the job now, the command runs nothing, exits 3,
and prints `SignInHourly.run did not run: its lock baton.sign-in-hourly is held by a run elsewhere; run it again once
that run ends (the lock lasts at most 50m)`. If giving the lock back fails after the job ran, the command says so on a
line of its own and keeps the job's exit code: the job ran, so don't run it again. The lock works only when every
replica shares it: with `pyfly.scheduling.lock.provider` set to `none` or `memory`, each replica would lock in its
own process and run every locked job. The prod profile refuses to start a replica, or `baton-server job run`, with
such a lock; the dev and test profiles start and log a warning, and `job run` prints a `note:` line before the run.

1. List the jobs with their schedules and locks:

   ```bash
   baton-server job ls
   ```

   Each job has the name the server's log gives it, such as `SignInHourly.run`. A `note:` line under a job says what
   a run from here repeats or cannot reach: a second run of `SignInHourly.run` in the same hour sends that hour's
   notices again, and `LiveFanOut.poll` serves only the readers of its own process. The list needs no database.

2. With the server's settings in the environment, as for `serve` (`PYFLY_PROFILES_ACTIVE`, `prod` by default, and
   `PYFLY_DATA_RELATIONAL_URL`), run the job:

   ```bash
   baton-server job run SignInHourly.run
   ```

   The command starts the server's services with no HTTP port and the scheduler off, so no other job starts. It
   takes the job's lock as the scheduler does, runs the job once, and prints
   `SignInHourly.run finished in 0.42 s; it answered 3`, where the answer is what the job returns, such as the
   number of entries it wrote.

| Exit code | Meaning | What to do |
| --- | --- | --- |
| 0 | The job finished. | Nothing. |
| 1 | The job raised an error, logged one while it ran (a job that fails in one organization logs it and goes on to the next), ran past its lock's ttl, or the server's services did not start. | Read the error line and the log before it, fix the cause, and run the job again. |
| 2 | No job has that name, or a part of the command is missing. | Pick a name from the list the command prints, or from `baton-server job ls`. |
| 3 | The job's lock is held: a replica runs the job now. | Run it again once that run ends; the lock lasts at most the ttl that `job ls` shows. |

### When a scheduled job stops succeeding

`BatonScheduledJobStale` fires when no replica has succeeded at a job for more than twice the longest gap of its
schedule, and at least 10 minutes. `BatonScheduledJobStaleOnReplica` fires when a job that runs on every replica
stops on one of them while another still succeeds. Follow
[A scheduled job stopped](operations/runbooks/scheduled-job-stopped.md): it tells a stopped job from a lock held
elsewhere, runs the job once with `baton-server job run`, and says what to read in the job metrics, which
[Monitor a deployment](operations/monitor.md#metrics-and-alerts) lists.

## Set retention and legal hold

The journal keeps 13 months by default; an admin sets 3 to 120 months. Every day at 02:20 one replica removes the
entries older than that, each chain after a retention checkpoint. The same setting ages out the sessions that ended
before it, every day at 03:05 (`SessionRetention.remove_past_retention`), the identity links whose 7 days ended
before it, with the reasons the admins wrote, every day at 03:25 (`IdentityLinkRetention.remove_past_retention`), the
earlier versions of every record and their journal positions, every day at 03:47, and the members' inbox items and
activity intervals, every hour. A
session a run names stays with the run, and an open standing ask in the inbox stays until it closes. While a legal
hold is on, none of them ages out, and the oldest moment you can read stays where it is; a hold set while a job runs
waits for the job's current batch, and the next batch keeps everything.
Read the current values:

```bash
baton org show --json
```

The answer holds `retention_months` and `legal_hold`. v1 has no console page or `baton` command to change them: an
admin changes them through the REST operation `updateOrganization`, `PATCH /v1/organization`, with the organization's
current version in `If-Match` and a reason of at least 10 characters:

```json
{"legal_hold": true, "legal_hold_reason": "Audit of the EU fee launch", "reason": "Keep every record during the audit."}
```

The operation needs an admin: a console session of an admin, or an admin token. The
[REST contract](../contracts/openapi.yaml) has its fields.

## Recover from failures

Every failure of the [failure catalog](architecture/overview.md#failure-catalog) has a runbook in
[`operations/runbooks/`](operations/runbooks/README.md): how you notice it, what it affects, the steps, and how you
know it is over. Start from the catalog entry that matches what you see. `uv run python tools/check_runbooks.py`
checks that no entry lacks its runbook.

## See also

[Deploy baton](operations/deploy.md) · [Configuration reference](reference/configuration.md) ·
[The PostgreSQL guide](../deploy/postgres/README.md) · [The Keycloak realm](../deploy/keycloak/README.md) ·
[Architecture overview: failure catalog](architecture/overview.md#failure-catalog) · [Resilience](concepts/resilience.md)
