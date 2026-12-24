"""Every ``baton_*`` metric the server serves, and the bean the contexts record them through (ADR 0037, NFR-14).

:data:`METRICS` is the one list: the alert rules in ``deploy/observability/prometheus/baton-alerts.yaml`` may use only
these names, and a test checks it. Each metric is registered with pyfly's ``MetricsRegistry``, whose collectors are
process-global prometheus_client collectors, so they appear at ``/actuator/prometheus`` on the management port with
no configuration. A replica runs one server process (one LISTEN connection, one sweeper), so values are per replica;
the rules aggregate across replicas.

Labels never carry personal data or free text: ``project`` is a project's TypeID (``prj_…``) built here from its id,
or empty for the organization's and initiatives' chains, ``dependency`` is a fixed name of an outbound dependency
(``identity-provider``, ``keycloak-admin``, ``mcp-authorization-server``) checked against :data:`DEPENDENCY`, and
``scheduled_job`` is a scheduled job's name as ``baton-server job ls`` lists it (``SignInHourly.run``), checked against
:data:`JOB_NAME`. The label is not ``job``: Prometheus gives that name to the scrape job of every target. ``route`` is
one of the two sign-in starts in :data:`SIGN_IN_ROUTES`, never the client address the rate limit is keyed on.

Gauges that a scrape computes (the LISTEN connection's downtime, the expiry lag) are bound with
``Gauge.set_function``; :class:`ExpiryLag` keeps the sweeper's last pass so the lag keeps growing while the sweeper
does not run, which is the failure its alert detects.
"""

from __future__ import annotations

import math
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, Final, Literal

from prometheus_client import REGISTRY
from pyfly.container import component
from pyfly.container.types import NoAutowire
from pyfly.observability.metrics import MetricsRegistry

from baton_protocol.ids import encode

Kind = Literal["counter", "gauge", "histogram"]


@dataclass(frozen=True, slots=True)
class MetricDefinition:
    """A metric as Prometheus scrapes it: ``name`` is the sample name (a counter's ends in ``_total``), a histogram's
    the name its ``_bucket``, ``_count`` and ``_sum`` samples extend, with ``buckets`` its upper bounds in seconds."""

    name: str
    kind: Kind
    description: str
    labels: tuple[str, ...] = ()
    buckets: tuple[float, ...] = ()

    @property
    def samples(self) -> tuple[str, ...]:
        """The sample names a scrape and an alert rule read."""
        if self.kind == "histogram":
            return (f"{self.name}_bucket", f"{self.name}_count", f"{self.name}_sum")
        return (self.name,)


LISTEN_DOWN: Final = MetricDefinition(
    "baton_live_listen_down_seconds",
    "gauge",
    "Seconds this replica's LISTEN connection has been down; 0 while it listens",
)
EXPIRY_LAG: Final = MetricDefinition(
    "baton_claim_expiry_lag_seconds",
    "gauge",
    "Seconds the oldest granted claim past its end has waited for this replica's sweeper, growing while the sweeper "
    "does not run; NaN until its first pass",
)
CHECKPOINT_WRITE_FAILURES: Final = MetricDefinition(
    "baton_checkpoint_write_failures_total",
    "counter",
    "Checkpoint writes to the external sink that failed on this replica (each is queued and retried)",
)
CHECKPOINT_SINK_HEALTHY: Final = MetricDefinition(
    "baton_checkpoint_sink_healthy",
    "gauge",
    "1 while the checkpoint sink is writable and no checkpoint of this replica waits for it, else 0",
)
CHECKPOINT_STALE_CHAINS: Final = MetricDefinition(
    "baton_checkpoint_stale_chains",
    "gauge",
    "Chains with an entry that has waited more than 2 hours for a checkpoint written to the sink",
)
VERIFICATION_FAILURES: Final = MetricDefinition(
    "baton_journal_verification_failures_total",
    "counter",
    "Journal verifications that did not verify, other than an unreadable sink, by project TypeID (empty for the "
    "organization's and initiatives' chains)",
    ("project",),
)
BREAKER_OPEN: Final = MetricDefinition(
    "baton_breaker_open",
    "gauge",
    "1 while the circuit breaker of an outbound dependency is open, else 0",
    ("dependency",),
)
JOB_LAST_SUCCESS: Final = MetricDefinition(
    "baton_job_last_success_timestamp_seconds",
    "gauge",
    "Unix time the last run of a scheduled job on this replica ended without raising or logging an error, by the "
    "job's name as baton-server job ls lists it; absent until one does",
    ("scheduled_job",),
)
JOB_LAST_FAILURE: Final = MetricDefinition(
    "baton_job_last_failure_timestamp_seconds",
    "gauge",
    "Unix time the last run of a scheduled job on this replica raised, logged an error or was cancelled, by the "
    "job's name; absent until one does",
    ("scheduled_job",),
)
JOB_INTERVAL: Final = MetricDefinition(
    "baton_job_interval_seconds",
    "gauge",
    "The longest time a scheduled job's schedule leaves between two runs (its fixed delay or rate, or the longest "
    "gap of its cron), by the job's name",
    ("scheduled_job",),
)
JOB_SCHEDULED_SINCE: Final = MetricDefinition(
    "baton_job_scheduled_since_timestamp_seconds",
    "gauge",
    "Unix time this replica's process took up a scheduled job, by the job's name: the age of a job with no success "
    "yet counts from it",
    ("scheduled_job",),
)
SIGN_IN_STARTS_RATE_LIMITED: Final = MetricDefinition(
    "baton_sign_in_starts_rate_limited_total",
    "counter",
    "Sign-in starts this replica refused with 429 because their client address had spent its bucket (20 at once, "
    "then one every 30 seconds), by route: /auth/login or /auth/broker/authorize",
    ("route",),
)
SIGN_IN_ATTEMPTS_HELD: Final = MetricDefinition(
    "baton_sign_in_attempts_held",
    "gauge",
    "Login attempts the deployment holds against its cap of 1,000 (console_login_attempts_cap): those created in the "
    "last 10 minutes and not yet taken by a callback, as this replica last counted them; NaN until a count succeeds "
    "and after one fails",
)
CSP_REPORTS: Final = MetricDefinition(
    "baton_csp_reports_total",
    "counter",
    "Console Content-Security-Policy violation reports this replica took (reportCspViolation), by effective "
    "directive (a CSP directive name, else other) and disposition (enforce, report, else other)",
    ("directive", "disposition"),
)
CSP_REPORTS_DROPPED: Final = MetricDefinition(
    "baton_csp_reports_dropped_total",
    "counter",
    "Console Content-Security-Policy violation reports this replica dropped with 429: their client address or the "
    "replica had spent its bucket (30 at once then one every 2 seconds per address, 600 a minute per replica)",
)

CHECK_DURATION: Final = MetricDefinition(
    "baton_claim_check_duration_seconds",
    "histogram",
    "Seconds the claim service took for a claim check or a claim request on this replica, from every surface (the "
    "REST API, hook events, MCP), by operation (check, claim) and number of paths (1, at most 1000, at most 10000)",
    ("operation", "paths"),
    (0.01, 0.025, 0.05, 0.1, 0.2, 0.5, 1.0, 1.5, 3.0, 10.0),
)
"""NFR-1's budgets are bounds: 0.05 and 0.2 for one path's p50 and p99, 1.0 for 1,000 paths, 3.0 for 10,000, and 1.5
is what the git hook waits for a batch."""

METRICS: Final[tuple[MetricDefinition, ...]] = (
    LISTEN_DOWN,
    EXPIRY_LAG,
    CHECKPOINT_WRITE_FAILURES,
    CHECKPOINT_SINK_HEALTHY,
    CHECKPOINT_STALE_CHAINS,
    VERIFICATION_FAILURES,
    BREAKER_OPEN,
    JOB_LAST_SUCCESS,
    JOB_LAST_FAILURE,
    JOB_INTERVAL,
    JOB_SCHEDULED_SINCE,
    SIGN_IN_STARTS_RATE_LIMITED,
    SIGN_IN_ATTEMPTS_HELD,
    CSP_REPORTS,
    CSP_REPORTS_DROPPED,
    CHECK_DURATION,
)

CHECK_OPERATIONS: Final = ("check", "claim")
"""The values of ``operation`` on :data:`CHECK_DURATION`: a check of paths or resources (P2), a claim request (P1)."""
CHECK_SIZES: Final = ((1, "1"), (1_000, "1000"), (10_000, "10000"))
"""The values of ``paths`` on :data:`CHECK_DURATION`: the most paths a check of that size names."""

SIGN_IN_ROUTES: Final = frozenset({"/auth/login", "/auth/broker/authorize"})
"""The routes that start a sign-in, each writing a login attempt: the console's and the broker's. They are the only
values of ``route`` on :data:`SIGN_IN_STARTS_RATE_LIMITED`, and the rate limiter's sign-in paths are this set."""

DEPENDENCY: Final = re.compile(r"^[a-z][a-z0-9-]{0,40}$")
"""An outbound dependency's name: a fixed lowercase word, never a URL, a host or anything a caller typed."""

JOB_NAME: Final = re.compile(r"^[A-Z][A-Za-z0-9]{0,79}\.[a-z][a-z0-9_]{0,79}$")
"""A scheduled job's name, ``Class.method``: a class (CapWords) and a public method (snake_case) of the server's code,
as the scheduler logs it and ``baton-server job ls`` lists it; never anything a caller typed."""

SWEEP_INTERVAL_SECONDS: Final = 1.0
"""The sweeper's delay between passes (coordination's ``ClaimSweeper.sweep``)."""


@component
class BatonMetrics:
    """The server's metrics, injected by type; every method records one signal."""

    def __init__(self, registry: MetricsRegistry) -> None:
        self._registry = registry
        for definition in METRICS:
            self._collector(definition)
        # Both routes are served from the start at 0, so rate() and increase() count a replica's first refusal.
        for route in sorted(SIGN_IN_ROUTES):
            self._sign_in_refusals().labels(route=route)
        # So is every check series, so the first check after a replica starts counts in rate().
        for operation in CHECK_OPERATIONS:
            for _, size in CHECK_SIZES:
                self._check_duration().labels(operation=operation, paths=size)

    def _collector(self, definition: MetricDefinition) -> object:
        labels = list(definition.labels)
        if definition.kind == "counter":
            return self._registry.counter(definition.name, definition.description, labels)
        if definition.kind == "histogram":
            return self._registry.histogram(definition.name, definition.description, labels, definition.buckets)
        return self._registry.gauge(definition.name, definition.description, labels)

    def claim_checked(self, operation: Literal["check", "claim"], paths: int, seconds: float) -> None:
        """One claim check or claim request of ``paths`` paths (or resources) that took ``seconds``."""
        size = next((label for most, label in CHECK_SIZES if paths <= most), CHECK_SIZES[-1][1])
        self._check_duration().labels(operation=operation, paths=size).observe(seconds)

    def _check_duration(self) -> Any:
        definition = CHECK_DURATION
        return self._registry.histogram(definition.name, definition.description, list(definition.labels))

    def bind(self, definition: MetricDefinition, read: Callable[[], float]) -> None:
        """Compute an unlabelled gauge at each scrape from ``read``."""
        if definition.kind != "gauge" or definition.labels or definition not in METRICS:
            raise ValueError(f"{definition.name} is not an unlabelled baton gauge")
        self._registry.gauge(definition.name, definition.description).set_function(read)

    def checkpoint_write_failed(self) -> None:
        self._registry.counter(CHECKPOINT_WRITE_FAILURES.name, CHECKPOINT_WRITE_FAILURES.description).inc()

    def checkpoint_sink_healthy(self, healthy: bool) -> None:
        gauge = self._registry.gauge(CHECKPOINT_SINK_HEALTHY.name, CHECKPOINT_SINK_HEALTHY.description)
        gauge.set(1 if healthy else 0)

    def checkpoint_stale_chains(self, count: int) -> None:
        if count < 0:
            raise ValueError("a count of chains is at least 0")
        self._registry.gauge(CHECKPOINT_STALE_CHAINS.name, CHECKPOINT_STALE_CHAINS.description).set(count)

    def verification_failed(self, project_id: uuid.UUID | None) -> None:
        """A journal verification that did not verify, on a project's chain or (``None``) another chain."""
        project = encode("prj", project_id) if project_id is not None else ""
        counter = self._registry.counter(
            VERIFICATION_FAILURES.name, VERIFICATION_FAILURES.description, list(VERIFICATION_FAILURES.labels)
        )
        counter.labels(project=project).inc()

    def breaker_open(self, dependency: str, open: bool) -> None:
        """The circuit breaker of ``dependency`` opened (``open``) or closed; call it on each state change."""
        if not DEPENDENCY.fullmatch(dependency):
            raise ValueError("a dependency is a lowercase name of letters, digits and '-', at most 41 characters")
        gauge = self._registry.gauge(BREAKER_OPEN.name, BREAKER_OPEN.description, list(BREAKER_OPEN.labels))
        gauge.labels(dependency=dependency).set(1 if open else 0)

    def sign_in_start_rate_limited(self, route: str) -> None:
        """A sign-in start on ``route`` (one of :data:`SIGN_IN_ROUTES`) was refused with 429 for its client address's
        rate limit. The label is the route only: never the address, an email or an organization."""
        if route not in SIGN_IN_ROUTES:
            raise ValueError("a sign-in route is /auth/login or /auth/broker/authorize")
        self._sign_in_refusals().labels(route=route).inc()

    def csp_report(self, directive: str, disposition: str) -> None:
        """A console violation report taken, by its reduced directive and disposition (never free text)."""
        definition = CSP_REPORTS
        counter = self._registry.counter(definition.name, definition.description, list(definition.labels))
        counter.labels(directive=directive, disposition=disposition).inc()

    def csp_report_dropped(self) -> None:
        """A console violation report dropped with 429 by the address's or the replica's bucket."""
        definition = CSP_REPORTS_DROPPED
        self._registry.counter(definition.name, definition.description, list(definition.labels)).inc()

    def _sign_in_refusals(self) -> Any:
        definition = SIGN_IN_STARTS_RATE_LIMITED
        return self._registry.counter(definition.name, definition.description, list(definition.labels))

    def job_scheduled(self, job: str, interval: float, at: float) -> None:
        """``job`` is taken up at Unix time ``at``, with at most ``interval`` seconds between two of its runs."""
        if not math.isfinite(interval) or interval <= 0:
            raise ValueError("a job's interval is a finite number of seconds, more than 0")
        self._job_gauge(JOB_INTERVAL, job).set(interval)
        self._job_gauge(JOB_SCHEDULED_SINCE, job).set(at)

    def job_succeeded(self, job: str, at: float) -> None:
        """A run of ``job`` ended at Unix time ``at`` without raising or logging an error."""
        self._job_gauge(JOB_LAST_SUCCESS, job).set(at)

    def job_failed(self, job: str, at: float) -> None:
        """A run of ``job`` raised, logged an error or was cancelled; it ended at Unix time ``at``."""
        self._job_gauge(JOB_LAST_FAILURE, job).set(at)

    def _job_gauge(self, definition: MetricDefinition, job: str) -> Any:
        if not JOB_NAME.fullmatch(job):
            raise ValueError("a scheduled job's name is Class.method, as baton-server job ls lists it")
        gauge = self._registry.gauge(definition.name, definition.description, list(definition.labels))
        return gauge.labels(scheduled_job=job)

    @staticmethod
    def sample(name: str, **labels: str) -> float | None:
        """The value a scrape would read now (a counter by its ``_total`` name), or None when the series does not
        exist yet. Collectors are process-global: compare a value before and after a change, not with a constant."""
        return REGISTRY.get_sample_value(name, labels)


def expiry_lag(lag_at_pass: float, since_pass: float, interval: float = SWEEP_INTERVAL_SECONDS) -> float:
    """The expiry lag a scrape reports ``since_pass`` seconds after the sweeper's last pass, which saw its oldest due
    claim ``lag_at_pass`` seconds past its end: that claim kept waiting since, and a pass that saw nothing due leaves
    a claim due right after it waiting for the next pass, one ``interval`` later."""
    if lag_at_pass > 0:
        return lag_at_pass + since_pass
    return max(0.0, since_pass - interval)


@component
class ExpiryLag:
    """The sweeper's expiry lag, served as ``baton_claim_expiry_lag_seconds``.

    The sweeper calls :meth:`observe` once per pass with how long its oldest due claim has been past its end (``0.0``
    when nothing is due), so every pass is also the heartbeat. A scrape computes :func:`expiry_lag` from the last pass,
    so a sweeper that stopped shows a lag that grows by a second each second."""

    def __init__(
        self, metrics: BatonMetrics, clock: Annotated[Callable[[], float], NoAutowire] = time.monotonic
    ) -> None:
        self._clock = clock
        self._last: tuple[float, float] | None = None
        metrics.bind(EXPIRY_LAG, self.value)

    def observe(self, seconds: float) -> None:
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("an expiry lag is a finite number of seconds, at least 0")
        self._last = (self._clock(), seconds)

    def value(self) -> float:
        if self._last is None:
            return math.nan
        at, lag = self._last
        return expiry_lag(lag, self._clock() - at)
