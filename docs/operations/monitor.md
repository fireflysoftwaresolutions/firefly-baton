# Monitor a deployment

This guide shows what to watch on a baton deployment: the health and readiness endpoints, the metrics, and the alert
rules, each with the runbook to follow when it fires.

## Health and readiness

### The management port

Each replica answers health on its management port, `9090` by default (`PYFLY_MANAGEMENT_SERVER_PORT`). The port
has no sign-in and listens where the server does, every interface by default, so keep it on the internal network: on
a host with an internal interface, bind it there with `pyfly.management.server.address`
(`PYFLY_MANAGEMENT_SERVER_ADDRESS`), and in every deployment let a network policy or firewall admit only your
Prometheus and your platform's health checks. In a container, keep the address unset: the image's health check calls
`127.0.0.1`, and Kubernetes probes and Prometheus reach the pod's own address, so the network policy does the work
there.

The port serves health, info and Prometheus metrics only, without health details, and pyfly's administration page
(`/admin`) is off. The prod profile refuses to start, naming the setting, when an environment variable or a profile
file would:

- put the actuator on the API's port: `PYFLY_MANAGEMENT_SERVER_PORT` equal to `PYFLY_SERVER_PORT` (`8080` by
  default), or a value that is not a whole number, such as an empty one, which pyfly reads as no port of its own.
  There `/actuator` passes baton's sign-in and rate limits, which leave it to its own port, so anyone who reaches the
  API reads health and every metric. `-1` switches the actuator off, the image's health check and metrics with it,
  and is allowed.
- add another endpoint with `PYFLY_MANAGEMENT_ENDPOINTS_WEB_EXPOSURE_INCLUDE`, such as `env` or `*`.
- show health details or components: `PYFLY_MANAGEMENT_ENDPOINT_HEALTH_SHOW_DETAILS` or
  `PYFLY_MANAGEMENT_ENDPOINT_HEALTH_SHOW_COMPONENTS` other than `never`, or not set at all, which pyfly reads as
  `when-authorized`.
- turn the administration page on with `PYFLY_ADMIN_ENABLED`.

Other endpoints and the administration page would show the configuration, which pyfly hides by key name only. The
dev and test profiles start with such a setting and log a warning.

### Endpoints

| Endpoint | Answers |
| --- | --- |
| `http://<replica>:9090/actuator/health` | `200` and `{"status":"UP"}` while the server and its database are up, `503` otherwise; the image's health check calls it |
| `http://<replica>:9090/actuator/health/liveness` | Whether the process runs |
| `http://<replica>:9090/actuator/health/readiness` | Whether the replica takes requests. It fails while PostgreSQL does not answer within 1 second, while the live connection to the database of any of the replica's workers has been down for more than 5 seconds, while the database's migrations are behind the code, and from the first second of shutdown |
| `http://<replica>:9090/actuator/prometheus` | Metrics in the Prometheus format for the whole replica, whichever worker answers: pyfly's HTTP and server metrics, and baton's own, below |
| `https://<your baton>/v1/meta` | On the public port, without a token: the service, its version, its limits, and the sign-in endpoints |

```bash
curl -s http://127.0.0.1:9090/actuator/health/readiness
```

It answers `{"status":"UP"}` on a ready replica. A replica that cannot reach PostgreSQL refuses every change with
`503`, and clients keep working: hooks fail open by default and replay their events when baton is back.

The checkpoint sink never fails readiness. Every replica writes to the same sink, so failing readiness for it would
take every replica out of the load balancer at once while nothing is lost: checkpoints wait and are retried, and
verification answers `sink_unreadable` until the sink is back. Its alerts are the signal.

### How the workers of a replica answer

A replica runs 4 workers (ADR 0057), and each probe reaches one of them, but every probe answers for the whole
replica. Each worker writes its health every second to a file of its own, owner-only, in the directory the workers
share for their metrics (below): when it wrote, and how long its live connection has been down. Readiness reads the
other workers' files too, so one worker whose live connection has been down for more than 5 seconds fails readiness
from every worker, not one probe in four. A worker that is stopping, or has not written for 5 seconds, no longer
counts.

The supervisor process that starts the workers replaces an unhealthy one after 30 seconds:

- a worker whose live connection has stayed down for 30 seconds while another worker listens is told to stop at once,
  its requests in flight finish, and a new worker takes its place. While no worker listens, as when PostgreSQL refuses
  every connection, none is replaced: each reconnects by itself once the database takes it, and readiness keeps the
  replica out of the load balancer meanwhile;
- a worker whose event loop has not written its health for 30 seconds is killed and replaced, since it cannot stop by
  itself. The supervisor already replaces a worker that dies or whose process stops answering it.

Liveness answers from every worker while the supervisor runs and keeps its workers serving, so your platform restarts
the replica only when its process stops answering, never for one worker.

To change how many workers a running replica has, send its supervisor process `SIGTTIN` for one more or `SIGTTOU` for
one fewer, then `SIGHUP`. The workers share the replica's rate limits for callers that are not signed in (C-BE-20 in
[the security controls](../security/controls.md)), each taking its share by the worker count it started with, so
until `SIGHUP` replaces each worker, the ones that were running keep their old share. `SIGTTIN` adds no worker past
the smallest shared limit, 5, and logs a warning instead, as `baton-server` refuses to start more workers than that.

## Metrics and alerts

Scrape `/actuator/prometheus` on every replica, and load the alert rules of
[`deploy/observability/prometheus/baton-alerts.yaml`](../../deploy/observability/prometheus/baton-alerts.yaml) with
`rule_files` in your Prometheus configuration. Each rule's `runbook_url` is the runbook's path in this repository:
replace the prefix with the address where you publish these docs. Values are per replica, and the rules aggregate
across replicas. No label carries personal data or free text.

A replica runs 4 workers (ADR 0057), each a process of its own with its own connection to the database, sweeper and
scheduled jobs, and each answers on the management port. One scrape answers for all of them: with more than one
worker, `baton-server` keeps every worker's values in a directory of its own, which it makes at each start and
removes as it stops, and the worker that answers the scrape reads them all. The directory is in the system's
temporary directory (`/tmp` in the image), so keep it writable; set `PROMETHEUS_MULTIPROC_DIR` to choose another, one
for each replica, which `baton-server` empties at each start. It makes that directory owner-only (`0700`) when it is
missing, and refuses to start when another user owns it or can write to it, when the path is a symbolic link, or when
another user could replace a folder or link on the way (one that belongs to a user other than root, or a folder others
can write without the sticky bit that `/tmp` has). Counters and histograms add up every
worker's counts,
those of workers that have stopped included, so `rate()` reads no reset when a worker is replaced. Each gauge is one
series, with the replica's value:

- `baton_live_listen_down_seconds`, `baton_claim_expiry_lag_seconds` and `baton_breaker_open`: the largest of the
  running workers', so one worker without its live connection, without its sweeper, or with an open breaker shows.
  Each worker writes the first two every second, so a scrape reads them up to a second old. A worker whose sweeper
  has not made its first pass counts `0`, so it never hides another worker's lag.
- `baton_checkpoint_sink_healthy`: the smallest of the running workers', `0` while a checkpoint of any of them waits.
- `baton_checkpoint_stale_chains` and `baton_sign_in_attempts_held`: the count that ended last on a running worker.
- `baton_job_last_success_timestamp_seconds`, `baton_job_last_failure_timestamp_seconds` and
  `baton_job_interval_seconds`: the newest of every worker since the replica started; and
  `baton_job_scheduled_since_timestamp_seconds`: when the first worker took the job up.

pyfly's process metrics (`process_*`, `python_*`) describe one process, so a replica of more than one worker does not
serve them: read the replica's CPU and memory from your container platform.

| Metric | Type | What it measures | Alert | Runbook |
| --- | --- | --- | --- | --- |
| `baton_live_listen_down_seconds` | gauge | Seconds the replica's live connection to the database has been down; 0 while it listens | `BatonListenConnectionDown`: more than 5 | [The live connection is lost](runbooks/listen-connection-lost.md) |
| `baton_claim_check_duration_seconds{operation,paths}` | histogram | Seconds the claim service took for each claim check (`operation="check"`) and claim request (`claim`), from the REST API, hook events and MCP, by number of paths: `1`, at most `1000`, at most `10000`. Its buckets hold NFR-1's budgets (0.05, 0.2, 1 and 3 seconds) and the git hook's 1.5 seconds a batch | `BatonClaimChecksSlow`: the p99 of one-path checks over 200 ms for 5 minutes | [Claim checks are slow](runbooks/claim-checks-slow.md) |
| `baton_claim_expiry_lag_seconds` | gauge | Seconds the oldest ended claim has waited for the replica's sweeper; `NaN` until its first pass on a replica of one worker, else `0` until any worker's first pass | `BatonClaimExpiryLag`: more than 5 for 1 minute | [The sweeper stopped](runbooks/sweeper-stopped.md) |
| `baton_checkpoint_write_failures_total` | counter | Checkpoint writes to the sink that failed | `BatonCheckpointWriteFailures`: any in the last 2 hours | [The checkpoint sink is unreachable](runbooks/checkpoint-sink-unreachable.md) |
| `baton_checkpoint_stale_chains` | gauge | Chains with an entry that has waited more than 2 hours for a checkpoint | `BatonCheckpointsStale`: more than 0 for 10 minutes | [The checkpoint sink is unreachable](runbooks/checkpoint-sink-unreachable.md) |
| `baton_checkpoint_sink_healthy` | gauge | 1 while the sink is writable and nothing of the replica waits for it | — | — |
| `baton_journal_verification_failures_total{project}` | counter | Journal verifications that did not verify, and nightly state verifications that disagreed, by project TypeID (empty for the organization's and initiatives' chains); `sink_unreadable` is not counted | `BatonJournalVerificationFailed`: any | [Journal verification failed](runbooks/journal-verification-failed.md), [State verification disagrees](runbooks/state-verification-disagrees.md) |
| `baton_breaker_open{dependency}` | gauge | 1 while the circuit breaker of an outbound dependency (`identity-provider`, `keycloak-admin`, `mcp-authorization-server`) is open | `BatonBreakerOpen`: 1 for 1 minute | [The identity provider is down](runbooks/identity-provider-down.md) |
| `baton_sign_in_attempts_held` | gauge | Login attempts the deployment holds against its cap of 1,000, counted on every replica every 30 seconds; `NaN` while the count fails | `BatonSignInAttemptsNearCap`: more than 800 for 5 minutes | [Sign-in starts fill the login attempts](runbooks/sign-in-attempts-fill-up.md) |
| `baton_sign_in_starts_rate_limited_total{route}` | counter | Sign-in starts refused with `429` for their client address's limit, by route (`/auth/login`, `/auth/broker/authorize`) | `BatonSignInStartsRateLimited`: more than 30 a minute for 5 minutes | [Sign-in starts fill the login attempts](runbooks/sign-in-attempts-fill-up.md) |
| `baton_csp_reports_total{directive,disposition}` | counter | Reports of the console's Content-Security-Policy that the replica took at `POST /v1/csp-reports`, by the directive a browser names (`other` for an unknown one) and the disposition (`enforce`, `report`, or `other`). During the report-only trial of the nonce style policy, a count of `style-src` reports names styles that the policy would block; each report also logs one `csp_violation` line of reduced fields, and none is stored or journaled | — | — |
| `baton_csp_reports_dropped_total` | counter | Reports the replica dropped with `429`: a client address past 30 at once, then one every 2 seconds, or the replica past 600 a minute | — | — |
| `baton_job_last_success_timestamp_seconds{scheduled_job}` | gauge | When the last run of a scheduled job on the replica ended without an error, by the job's name as `baton-server job ls` lists it; absent until one does | `BatonScheduledJobStale`: no replica's success for more than twice the longest gap of the job's schedule, and at least 10 minutes. `BatonScheduledJobStaleOnReplica`: the same on one replica, for a job that runs on every replica, while another replica still succeeds | [A scheduled job stopped](runbooks/scheduled-job-stopped.md) |
| `baton_job_last_failure_timestamp_seconds{scheduled_job}` | gauge | When the last run on the replica raised, logged an error, or ran past its lock's time limit; absent until one does | — | [A scheduled job stopped](runbooks/scheduled-job-stopped.md) |
| `baton_job_interval_seconds{scheduled_job}` | gauge | The longest gap the job's schedule leaves between two runs | The threshold of both job alerts | — |
| `baton_job_scheduled_since_timestamp_seconds{scheduled_job}` | gauge | When the replica's process took up the job; a job with no success yet counts its age from it, because each replica keeps these values in memory | Both job alerts, until a first success | — |

## Logs and traces

Each replica writes JSON log lines to its standard output at `info`, as the prod profile sets it, with one access log
line per request (`http_request`, with `method`, `path`, `status_code` and `duration_ms`). Every line written while a
request runs also carries:

| Field | What it holds |
| --- | --- |
| `trace_id`, `span_id` | The request's server span: in the caller's trace when the request carries a W3C `traceparent`, in a new trace otherwise |
| `correlation_id` | The `X-Correlation-Id` the answer carries: the caller's own, or a new UUID when it sends none. A caller's value other than 1 to 64 letters, digits, dots, underscores and hyphens, such as an email, is left out of the line and the span; the answer still echoes it |
| `member_id`, `service_account_id` | The `mbr_…` ID of the member the caller acts for and the `sva_…` ID of a service account, once the caller's credentials are checked; never a name, an email, or a token |

The server span carries the correlation ID as `baton.correlation_id`. The OpenTelemetry SDK hands each span to the
exporter that `PYFLY_OBSERVABILITY_TRACING_EXPORTER` names: `console` writes it to the standard output as JSON,
where a log shipper or an OpenTelemetry Collector's file log receiver can pick it up, and `none`, the default, drops
it. The image does not include the OTLP exporter, so leave `OTEL_EXPORTER_OTLP_ENDPOINT` unset: with it the server
stops at start with `OTLP metrics requires opentelemetry-exporter-otlp-proto-http`.

The server traces every request, whatever its caller sends: it gives its tracer provider the always-on sampler at
start, in the image or run any other way, so a caller that sends the sampled flag off (`-00`) in its `traceparent`
cannot keep its requests out of the traces. It is a security default, so the server does not apply a sampler that
`OTEL_TRACES_SAMPLER` names: the start logs one warning that names the setting and its value. The image sets
`always_on`, which the server applies as it is. To keep fewer traces, sample in an OpenTelemetry Collector.

## Scheduled jobs

`baton-server job ls` lists every scheduled job with its schedule and its lock. A job with a lock runs on one worker
of one replica at a time, under a database lock, so adding replicas or workers never runs it twice. A job with `-` in
the `LOCK` column, such as the claim sweeper or the live poll, runs on every worker of every replica. The lock is a
PostgreSQL advisory lock (`pyfly.scheduling.lock.provider` `postgres` with `pyfly.scheduling.lock.postgres.advisory`
`true`, as the image's `pyfly.yaml` sets it). The prod profile refuses to start with a lock that stays in one
process: provider `none` or `memory`, or `redis` without its library. It accepts any other provider without checking
that every replica uses the same one, so keep the image's setting. When a job stops succeeding,
`BatonScheduledJobStale` or `BatonScheduledJobStaleOnReplica` fires; follow
[A scheduled job stopped](runbooks/scheduled-job-stopped.md). The jobs that run at set times:

| When, on the server's clock | Job |
| --- | --- |
| On the hour | The notice 7 days before a connector token ends |
| Five past every hour | Journal checkpoints for each chain that changed |
| Five past every hour | Refused sign-ins past the 60 an organization's journal keeps in an hour: one `sign_in.refusals_counted` entry per organization and hour, with the counts by reason |
| Ten past every hour | The suspension window: the notice 2 days before a member's window ends, and `member.sign_in_suspended` when it ends; identity links past their 7 days expire |
| 41 minutes past every hour | Verified domains not looked up for 24 hours are looked up again; a missing record is told to the admins the first day, and the domain lapses after 7 days |
| 02:20 daily | Journal retention |
| 03:40 daily | The state verification of every organization |
| 06:07 daily | Client secrets of organizations' providers: every admin told 30 days before the end date and on it |

Each sign-in job works through one organization at a time; when one organization fails, the job logs it, with the
organization's ID, and goes on with the next.

## Sign-in

Refused sign-ins have no metric, by design: refusals are about people, so they stay in each organization's journal,
which its admins and auditors read
([Find out why a sign-in was refused](../how-to/find-out-why-a-sign-in-was-refused.md)). The deployment's sign-in
starts have two metrics, which name no person, address or organization: the login attempts held against the cap,
and the starts refused for their address's rate limit. What the operator sees:

| Signal | Where | What it tells you |
| --- | --- | --- |
| `sign-in refused` | The server's log, at `info`, with `attempt`, `reason`, and `purpose`; never an email, a token, or the provider's text | Every refused sign-in, including those bound to no organization. The `attempt` ID joins a log line to the journal entry an admin sees |
| `baton_breaker_open{dependency="identity-provider"}` | Metrics | The deployment's provider fails; see [The identity provider is down](runbooks/identity-provider-down.md) |
| An organization's own provider failing | Not in metrics | Each organization's provider has a circuit breaker of its own, so one failing provider never stops another organization's sign-ins; its admins see its failed tests and refusals |
| `baton_sign_in_attempts_held` and `baton_sign_in_starts_rate_limited_total` | Metrics | Sign-in starts filling the 1,000 login attempts, or addresses past their 20 starts; see [Sign-in starts fill the login attempts](runbooks/sign-in-attempts-fill-up.md) |
| `429 rate-limited` on `/auth/login`, a test, or a domain lookup | The access log | A sign-in flood, or an admin testing too often (10 tests per organization per hour, one provider fetch per minute) |

## See also

[Runbooks](runbooks/README.md) · [Resilience](../concepts/resilience.md) · [Back up and restore](back-up-and-restore.md) ·
[Limits and budgets](../reference/limits.md)
