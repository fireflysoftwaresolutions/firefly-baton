"""Every ``baton_*`` metric the server serves, and the bean the contexts record them through (ADR 0037, NFR-14).

:data:`METRICS` is the one list: the alert rules in ``deploy/observability/prometheus/baton-alerts.yaml`` may use only
these names, and a test checks it. Each metric is registered with pyfly's ``MetricsRegistry``, whose collectors are
process-global prometheus_client collectors, so they appear at ``/actuator/prometheus`` on the management port with
no configuration. Values are per replica, and the rules aggregate across replicas.

A replica runs several Uvicorn workers (ADR 0057), each a process with its own LISTEN connection, sweeper and
collectors, and each binds the management port, so any of them may answer a scrape. With more than one worker
``baton-server serve`` turns on prometheus_client's multiprocess mode (:func:`share_across_workers`): every worker
writes its values to files in one directory, and the scrape that any worker answers reads them all. Counters and
histograms add up; each gauge names how its workers' values make the replica's one value
(:attr:`MetricDefinition.across_workers`), so a gauge is one series per label set, never one per worker process. A
gauge that a worker computes when it is read (:meth:`BatonMetrics.bind`) cannot reach the other workers' scrapes that
way, so in multiprocess mode each worker writes its value to its file every :data:`REFRESH_SECONDS`.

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

import asyncio
import atexit
import contextlib
import fnmatch
import math
import os
import re
import shutil
import stat
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Final, Literal

from prometheus_client import REGISTRY, Gauge
from pyfly.container import component
from pyfly.container.types import NoAutowire
from pyfly.context import post_construct, pre_destroy
from pyfly.logging import get_logger
from pyfly.observability.metrics import MetricsRegistry
from pyfly.observability.multiprocess import is_multiprocess

from baton_protocol.ids import encode

Kind = Literal["counter", "gauge", "histogram"]
AcrossWorkers = Literal["livemax", "livemin", "livemostrecent", "max", "min"]
"""How a gauge's values in a replica's workers make the replica's value (prometheus_client's ``multiprocess_mode``):
the largest or the smallest, or the one written last; ``live`` leaves out the workers that have stopped."""


@dataclass(frozen=True, slots=True)
class MetricDefinition:
    """A metric as Prometheus scrapes it: ``name`` is the sample name (a counter's ends in ``_total``), a histogram's
    the name its ``_bucket``, ``_count`` and ``_sum`` samples extend, with ``buckets`` its upper bounds in seconds."""

    name: str
    kind: Kind
    description: str
    labels: tuple[str, ...] = ()
    buckets: tuple[float, ...] = ()
    across_workers: AcrossWorkers | None = None
    """A gauge's rule for the replica's value over its workers; counters and histograms add up, so they have none."""

    def __post_init__(self) -> None:
        if (self.kind == "gauge") != (self.across_workers is not None):
            raise ValueError(f"{self.name}: a gauge, and only a gauge, names how its workers' values combine")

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
    across_workers="livemax",
)
EXPIRY_LAG: Final = MetricDefinition(
    "baton_claim_expiry_lag_seconds",
    "gauge",
    "Seconds the oldest granted claim past its end has waited for this replica's sweeper, growing while the sweeper "
    "does not run; NaN until its first pass, and with several workers, 0 for a worker until its sweeper's first pass, "
    "so it never hides another worker's lag",
    across_workers="livemax",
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
    across_workers="livemin",
)
CHECKPOINT_STALE_CHAINS: Final = MetricDefinition(
    "baton_checkpoint_stale_chains",
    "gauge",
    "Chains with an entry that has waited more than 2 hours for a checkpoint written to the sink",
    across_workers="livemostrecent",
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
    across_workers="livemax",
)
JOB_LAST_SUCCESS: Final = MetricDefinition(
    "baton_job_last_success_timestamp_seconds",
    "gauge",
    "Unix time the last run of a scheduled job on this replica ended without raising or logging an error, by the "
    "job's name as baton-server job ls lists it; absent until one does",
    ("scheduled_job",),
    across_workers="max",
)
JOB_LAST_FAILURE: Final = MetricDefinition(
    "baton_job_last_failure_timestamp_seconds",
    "gauge",
    "Unix time the last run of a scheduled job on this replica raised, logged an error or was cancelled, by the "
    "job's name; absent until one does",
    ("scheduled_job",),
    across_workers="max",
)
JOB_INTERVAL: Final = MetricDefinition(
    "baton_job_interval_seconds",
    "gauge",
    "The longest time a scheduled job's schedule leaves between two runs (its fixed delay or rate, or the longest "
    "gap of its cron), by the job's name",
    ("scheduled_job",),
    across_workers="max",
)
JOB_SCHEDULED_SINCE: Final = MetricDefinition(
    "baton_job_scheduled_since_timestamp_seconds",
    "gauge",
    "Unix time this replica took up a scheduled job, when its first worker did, by the job's name: the age of a job "
    "with no success yet counts from it",
    ("scheduled_job",),
    across_workers="min",
)
SIGN_IN_STARTS_RATE_LIMITED: Final = MetricDefinition(
    "baton_sign_in_starts_rate_limited_total",
    "counter",
    "Sign-in starts this replica refused with 429 because their client address had spent its bucket on the worker "
    "that took them (that worker's share of the replica's 20 at once, then one every 600 seconds over the share; the "
    "replica as a whole stays within 20 at once, then one every 30 seconds), by route: /auth/login or "
    "/auth/broker/authorize",
    ("route",),
)
SIGN_IN_ATTEMPTS_HELD: Final = MetricDefinition(
    "baton_sign_in_attempts_held",
    "gauge",
    "Login attempts the deployment holds against its cap of 1,000 (console_login_attempts_cap): those created in the "
    "last 10 minutes and not yet taken by a callback, as this replica last counted them; NaN until a count succeeds "
    "and after one fails",
    across_workers="livemostrecent",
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

REFRESH_SECONDS: Final = 1.0
"""How often a worker writes the gauges it computes when read to its file, in multiprocess mode: a scrape reads them
at most a second old, well inside the alerts' 5-second bounds."""

MULTIPROCESS_DIRECTORY: Final = "PROMETHEUS_MULTIPROC_DIR"
"""Where prometheus_client's multiprocess mode keeps the workers' files; set, it turns the mode on."""
HEALTH_FILE_PREFIX: Final = "worker-health-"
"""The start of the name of each worker's health file in the directory, followed by its pid
(:mod:`~baton_server.shared.observability.worker_health`)."""
_DIRECTORY_PREFIX: Final = "baton-metrics-"
"""The start of the name of a server's workers' directory, followed by its launcher's pid and a random end."""
_LEFT_BY_A_STOPPED_SERVER: Final = ("*.db", f"{HEALTH_FILE_PREFIX}*", f".{HEALTH_FILE_PREFIX}*")
"""The files a stopped server's workers leave in an operator-chosen directory: their metric files, and their health
files with those a worker was writing when it stopped."""
_LINKS_FOLLOWED: Final = 40
"""The most symbolic links an operator-chosen path may pass through, as Linux resolves at most."""

_GAUGES: dict[str, Gauge] = {}
"""Every baton gauge, created once per process: prometheus_client registers a name once in its process-global
registry, as pyfly's ``MetricsRegistry`` caches do, whose ``gauge`` takes no multiprocess mode."""

_log = get_logger(__name__)


def share_across_workers(workers: int) -> str | None:
    """Turn on prometheus_client's multiprocess mode for a server of ``workers`` workers, before it starts them, so
    one scrape of any worker answers for the replica; returns the directory, or ``None`` for a single worker.

    As ``pyfly run`` does, it sets ``PROMETHEUS_MULTIPROC_DIR``, which the workers inherit, to a fresh directory in
    the system's temporary directory, and the server's launcher removes the directory as it exits. Unlike pyfly's
    ``init_multiprocess_dir``, which removes every directory of its prefix, so that each server started on a host
    took the running ones' files away, a start removes only the directories of launchers that are gone (a crash, or
    an earlier start of a container's process): each directory's name carries its launcher's pid, and the name's
    random end and its owner-only mode keep another user of the host from making or reading it.

    When the operator sets ``PROMETHEUS_MULTIPROC_DIR``, that directory serves, made owner-only when it does not exist,
    and the files a stopped server left in it are removed first: their counts would add to the new workers', and their
    workers' health would count for the new replica. A directory another user owns or can write is refused, and so is
    a path that is a symbolic link or that another user could replace on the way (:func:`_empty_chosen`)."""
    chosen = os.environ.get(MULTIPROCESS_DIRECTORY)
    if chosen:
        directory = Path(chosen)
        _empty_chosen(directory)
        return str(directory)
    if workers <= 1:
        return None
    _remove_directories_of_gone_launchers(Path(tempfile.gettempdir()))
    launcher = os.getpid()
    made = tempfile.mkdtemp(prefix=f"{_DIRECTORY_PREFIX}{launcher}-")
    os.environ[MULTIPROCESS_DIRECTORY] = made
    atexit.register(_remove_own_directory, made, launcher)
    return made


def _empty_chosen(directory: Path) -> None:
    """Make the operator-chosen ``directory`` owner-only when it does not exist, check it, and remove the files a
    stopped server left in it.

    The path is checked before anything is made and again after (:func:`_refuse_replaceable`), then the directory is
    opened without following a link, checked on that descriptor (:func:`_open_own`), and emptied through it, so the
    directory checked is the one emptied, never one a link leads to. On Windows file modes say nothing of another
    user's reach, nothing is checked, and the files are removed by name."""
    if os.name == "nt":
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        for pattern in _LEFT_BY_A_STOPPED_SERVER:
            for stale in directory.glob(pattern):
                stale.unlink(missing_ok=True)
        return
    _refuse_replaceable(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = _open_own(directory, _refuse_replaceable(directory))
    try:
        for name in os.listdir(descriptor):
            if any(fnmatch.fnmatchcase(name, pattern) for pattern in _LEFT_BY_A_STOPPED_SERVER):
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(name, dir_fd=descriptor)
    finally:
        os.close(descriptor)


def _refuse_replaceable(directory: Path) -> Path:
    """Walk the chosen path from the root as the system resolves it, link by link, and refuse it when its last
    component is a symbolic link, or when another user could replace a folder or a link on the way: one that belongs
    to a user other than root or this one, or a folder that others can write without the sticky bit. A link another
    user planted in a shared folder such as ``/tmp`` would lead the start to empty a directory never meant for
    metrics, and could lead the workers elsewhere after the check.

    Returns the directory's path without links; when a folder on the way does not exist yet, the rest of the path
    follows the last folder that does."""
    names = list(reversed(Path.cwd().joinpath(directory).parts))
    walked = Path(names.pop())
    _refuse_writable_by_others(directory, walked, os.stat(walked))
    links = 0
    while names:
        name = names.pop()
        if name == "..":
            walked = walked.parent
            continue
        here = walked / name
        try:
            status = os.lstat(here)
        except FileNotFoundError:
            return here.joinpath(*reversed(names))
        if stat.S_ISLNK(status.st_mode):
            if not names:
                raise ValueError(
                    f"{MULTIPROCESS_DIRECTORY} {directory} is a symbolic link: choose the directory itself, or leave "
                    "it unset"
                )
            links += 1
            if links > _LINKS_FOLLOWED:
                raise ValueError(
                    f"{MULTIPROCESS_DIRECTORY} {directory} passes through more than {_LINKS_FOLLOWED} symbolic links"
                )
            _refuse_another_owner(directory, here, status)
            target = Path(os.readlink(here)).parts
            if target and target[0] == os.sep:  # an absolute link starts again from the root
                walked, target = Path(os.sep), target[1:]
            names.extend(reversed(target))
            continue
        if not names:
            return here
        _refuse_another_owner(directory, here, status)
        _refuse_writable_by_others(directory, here, status)
        walked = here
    return walked


def _refuse_another_owner(directory: Path, here: Path, status: os.stat_result) -> None:
    if status.st_uid not in (0, os.getuid()):
        raise ValueError(
            f"{MULTIPROCESS_DIRECTORY} {directory}: {here} belongs to another user, who could replace it: choose a "
            "path whose folders and links are this user's or root's, or leave it unset"
        )


def _refuse_writable_by_others(directory: Path, here: Path, status: os.stat_result) -> None:
    if status.st_mode & (stat.S_IWGRP | stat.S_IWOTH) and not status.st_mode & stat.S_ISVTX:
        raise ValueError(
            f"{MULTIPROCESS_DIRECTORY} {directory}: {here} is writable by other users without the sticky bit (mode "
            f"{stat.S_IMODE(status.st_mode):o}), so they could replace what it holds: choose another, or leave it unset"
        )


def _open_own(directory: Path, path: Path) -> int:
    """Open the chosen directory at ``path``, its path without links, without following a link, and refuse it when
    another user owns it or can write it: another user could read its metric files, or add files whose counts the
    scrape sums. Returns the open descriptor."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as error:
        raise ValueError(
            f"{MULTIPROCESS_DIRECTORY} {directory} cannot be opened as a directory without following a link: "
            f"{error.strerror}"
        ) from error
    status = os.fstat(descriptor)
    if status.st_uid != os.getuid():
        os.close(descriptor)
        raise ValueError(
            f"{MULTIPROCESS_DIRECTORY} {directory} belongs to another user: choose a directory of this user's, or "
            "leave it unset"
        )
    if status.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        os.close(descriptor)
        raise ValueError(
            f"{MULTIPROCESS_DIRECTORY} {directory} is writable by other users (mode {stat.S_IMODE(status.st_mode):o}): "
            "make it 0700, or leave it unset"
        )
    return descriptor


def _remove_directories_of_gone_launchers(temporary: Path) -> None:
    """Remove this user's workers' directories whose launcher no longer runs, or whose pid is this process's own: a
    container's process starts again with the pid of the one before. On Windows none is removed, since asking whether
    a process runs there would end it."""
    if os.name == "nt":
        return
    for directory in temporary.glob(f"{_DIRECTORY_PREFIX}*-*"):
        pid = directory.name.removeprefix(_DIRECTORY_PREFIX).split("-", 1)[0]
        if not pid.isdigit() or directory.is_symlink() or not directory.is_dir():
            continue
        if directory.stat().st_uid != os.getuid():
            continue
        if int(pid) == os.getpid() or not _runs(int(pid)):
            shutil.rmtree(directory, ignore_errors=True)


def _runs(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # another user's process
    return True


def _remove_own_directory(directory: str, launcher: int) -> None:
    if os.getpid() == launcher:
        shutil.rmtree(directory, ignore_errors=True)


def _gauge(definition: MetricDefinition) -> Gauge:
    gauge = _GAUGES.get(definition.name)
    if gauge is None:
        assert definition.across_workers is not None  # noqa: S101 - MetricDefinition checks every gauge names one
        gauge = Gauge(
            definition.name,
            definition.description,
            list(definition.labels),
            multiprocess_mode=definition.across_workers,
        )
        _GAUGES[definition.name] = gauge
    return gauge


@component
class BatonMetrics:
    """The server's metrics, injected by type; every method records one signal."""

    def __init__(self, registry: MetricsRegistry) -> None:
        self._registry = registry
        self._bound: list[tuple[MetricDefinition, Gauge, Callable[[], float]]] = []
        self._refreshing: asyncio.Task[None] | None = None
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
        return _gauge(definition)

    def claim_checked(self, operation: Literal["check", "claim"], paths: int, seconds: float) -> None:
        """One claim check or claim request of ``paths`` paths (or resources) that took ``seconds``."""
        size = next((label for most, label in CHECK_SIZES if paths <= most), CHECK_SIZES[-1][1])
        self._check_duration().labels(operation=operation, paths=size).observe(seconds)

    def _check_duration(self) -> Any:
        definition = CHECK_DURATION
        return self._registry.histogram(definition.name, definition.description, list(definition.labels))

    def bind(self, definition: MetricDefinition, read: Callable[[], float]) -> None:
        """Compute an unlabelled gauge from ``read``: at each scrape of this process, and in multiprocess mode every
        :data:`REFRESH_SECONDS` into this worker's file, where a scrape of any worker reads it."""
        if definition.kind != "gauge" or definition.labels or definition not in METRICS:
            raise ValueError(f"{definition.name} is not an unlabelled baton gauge")
        gauge = _gauge(definition)
        gauge.set_function(read)
        self._bound.append((definition, gauge, read))

    def refresh(self) -> None:
        """Write each bound gauge's value now to this worker's file. A ``read`` that raises leaves its gauge as it
        was, with a warning: one failing gauge never stops the others. Nor is a NaN written for a gauge the replica
        combines by its largest value: prometheus_client's largest keeps a NaN it reads first, so a worker with no
        value yet, such as a sweeper before its first pass, would hide every other worker's. Its file keeps its last
        value, 0 before the first."""
        for definition, gauge, read in self._bound:
            try:
                value = read()
            except Exception:  # a gauge's read is the bean's own code; the others still refresh
                _log.warning("a computed gauge could not be read", gauge=definition.name)
                continue
            if math.isnan(value) and definition.across_workers in ("max", "livemax"):
                continue
            gauge.set(value)

    @post_construct
    async def start_refreshing(self) -> None:
        """In multiprocess mode, refresh the bound gauges every :data:`REFRESH_SECONDS` while the server runs."""
        if is_multiprocess():
            self._refreshing = asyncio.create_task(self._refresh_every(REFRESH_SECONDS), name="baton-metrics-refresh")

    @pre_destroy
    async def stop_refreshing(self) -> None:
        if self._refreshing is not None:
            self._refreshing.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._refreshing
            self._refreshing = None

    async def _refresh_every(self, seconds: float) -> None:
        while True:
            self.refresh()
            await asyncio.sleep(seconds)

    def checkpoint_write_failed(self) -> None:
        self._registry.counter(CHECKPOINT_WRITE_FAILURES.name, CHECKPOINT_WRITE_FAILURES.description).inc()

    def checkpoint_sink_healthy(self, healthy: bool) -> None:
        _gauge(CHECKPOINT_SINK_HEALTHY).set(1 if healthy else 0)

    def checkpoint_stale_chains(self, count: int) -> None:
        if count < 0:
            raise ValueError("a count of chains is at least 0")
        _gauge(CHECKPOINT_STALE_CHAINS).set(count)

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
        _gauge(BREAKER_OPEN).labels(dependency=dependency).set(1 if open else 0)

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

    def sign_in_attempts_held(self, held: float) -> None:
        """The login attempts held against the cap as this worker last counted them, or NaN when its count failed."""
        if not math.isnan(held) and held < 0:
            raise ValueError("a count of login attempts is at least 0, or NaN when unknown")
        _gauge(SIGN_IN_ATTEMPTS_HELD).set(held)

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
        return _gauge(definition).labels(scheduled_job=job)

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
