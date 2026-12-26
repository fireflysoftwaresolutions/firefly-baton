"""``baton-server job``: list the server's scheduled jobs, or run one of them once, on the server host, never over HTTP.

``baton-server job ls`` lists every ``@scheduled`` method of the server's beans by the name pyfly's scheduler logs it
with (``Class.method``: the bean's class and the method), with its schedule, its cluster lock and the lock's ttl, and a
note when a run from here repeats what the job announces or reaches nothing of the server's. It scans the application
as the server does and needs no database.

``baton-server job run <name>`` starts the server's application context in the server's configuration and profiles
(as ``serve`` and ``bootstrap`` do: ``PYFLY_PROFILES_ACTIVE``, ``prod`` by default) with the scheduler off, so no other
job starts, and runs that one job once as the scheduler runs a tick: it takes the job's cluster lock first and gives it
back after, and an async run past the lock's ttl is cancelled. The lock is the context's lock bean, the PostgreSQL
advisory lock every replica's scheduler takes (``pyfly.scheduling.lock`` in pyfly.yaml), so a run from here never
overlaps a replica's run of the job; with an in-process lock, which the prod profile refuses to start with, the run
says so on a ``note:`` line. It needs what the server needs, its configuration and database credentials, and adds no
HTTP route and no privilege. The context records the run's outcome as the scheduler's runs record theirs
(``shared.observability.jobs``), in this process.

Exit codes: 0 the job finished; 1 it raised, logged an error while it ran (a job that fails in one organization logs it
and goes on), ran past its lock's ttl, or the context did not start; 2 no job has that name (the names go to standard
error), or the command is incomplete; 3 the job's lock is held by a run elsewhere.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import functools
import inspect
import logging
import os
import reprlib
import sys
import time
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, TextIO

from pyfly.container.exceptions import NoSuchBeanError, NoUniqueBeanError
from pyfly.logging import get_logger
from pyfly.scheduling.lock import DistributedLock, LocalLock

from baton_server.shared.observability.cluster_lock import described, in_process
from baton_server.shared.persistence.retryable import sqlstate

if TYPE_CHECKING:
    from pyfly.core import PyFlyApplication

EXIT_DONE = 0
EXIT_FAILED = 1
EXIT_UNKNOWN = 2
EXIT_LOCKED = 3

SCHEDULER_SWITCH = "PYFLY_SCHEDULING_ENABLED"
"""``pyfly.scheduling.enabled`` as the environment sets it; pyfly reads every key from the environment first."""
DEFAULT_LOCK_TTL = 60.0
"""pyfly's ttl, in seconds, of a lock declared without ``lock_ttl``."""

NOTES: Mapping[str, str] = {
    "SignInHourly.run": "announces the hour that ended: a second run in the same hour sends its window notices and "
    "journals its suspensions again",
    "ConnectorTokenExpiryNotices.run": "announces the connector tokens ending in one hour 7 days ahead: a second run "
    "in the same hour announces them again",
    "SecretEndingNotices.run": "a second run on the same day journals identity_provider.secret_ending and tells "
    "every admin again",
    "StateVerificationJob.verify_state": "each run journals journal.state_verified for every family it verifies",
    "RegisteredClientCleanup.run": "near the client cap, a run from here tells every admin again: the once-a-day "
    "limit lives in the server process's memory",
    "JournalJobs.sink_health": "retries the checkpoints this process could not write: a run from here reaches none "
    "of the server's",
    "JournalJobs.stale_chains": "sets this process's gauge only; each server replica keeps its own",
    "SignInAttemptsGauge.count": "sets this process's gauge only; each server replica keeps its own",
    "LiveFanOut.poll": "serves the live readers of this process: a run from here reaches none of the server's",
    "PresenceDigests.publish": "publishes for the live streams open on this process: a run from here publishes none",
}
"""What a run from this command repeats or cannot reach, by job; every other job is safe to run again at once."""

_log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ScheduledJob:
    """One ``@scheduled`` method of a bean, by the name the scheduler logs it with."""

    name: str
    owner: type
    method: str
    schedule: str
    lock: str | None
    lock_ttl: float
    note: str | None


class Beans(Protocol):
    """The started application context, as far as a run uses it."""

    def get_bean(self, bean_type: type[Any]) -> Any: ...


type Start = Callable[[], AbstractAsyncContextManager[Beans]]


# -- the registry ------------------------------------------------------------------------------------------------------


def discover(classes: Iterable[object], *, notes: Mapping[str, str] = NOTES) -> list[ScheduledJob]:
    """The ``@scheduled`` methods of ``classes`` by name, as pyfly's scheduler discovers them on their beans: public
    methods marked by ``@scheduled``, named ``Class.method``, with the lock named as the scheduler names it."""
    jobs: dict[str, ScheduledJob] = {}
    for owner in classes:
        if not isinstance(owner, type):
            continue
        for method, function in inspect.getmembers_static(owner):
            if method.startswith("_") or not getattr(function, "__pyfly_scheduled__", False):
                continue
            name = f"{owner.__name__}.{method}"
            lock = getattr(function, "__pyfly_scheduled_lock__", None)
            ttl = getattr(function, "__pyfly_scheduled_lock_ttl__", None)
            jobs[name] = ScheduledJob(
                name,
                owner,
                method,
                _schedule(function),
                name if lock is True else lock if isinstance(lock, str) else None,
                float(ttl) if ttl is not None else DEFAULT_LOCK_TTL,
                notes.get(name),
            )
    return sorted(jobs.values(), key=lambda job: job.name)


def _schedule(function: object) -> str:
    cron = getattr(function, "__pyfly_scheduled_cron__", None)
    if cron is not None:
        return f"cron {cron} ({getattr(function, '__pyfly_scheduled_zone__', None) or 'UTC'})"
    rate = getattr(function, "__pyfly_scheduled_fixed_rate__", None)
    if rate is not None:
        return f"every {_span(rate.total_seconds())}"
    delay = getattr(function, "__pyfly_scheduled_fixed_delay__", None)
    return f"{_span(delay.total_seconds())} after each run ends" if delay is not None else "-"


def _span(seconds: float) -> str:
    """``1d``, ``50m``, ``1h30m`` or ``0.02s``: an interval or a ttl as an operator reads it."""
    if seconds < 1 or seconds != int(seconds):
        return f"{seconds:g}s"
    left, parts = int(seconds), []
    for unit, size in (("d", 86_400), ("h", 3_600), ("m", 60), ("s", 1)):
        count, left = divmod(left, size)
        if count:
            parts.append(f"{count}{unit}")
    return "".join(parts)


def _listing(jobs: list[ScheduledJob]) -> str:
    rows = [("NAME", "SCHEDULE", "LOCK")]
    rows += [(job.name, job.schedule, f"{job.lock}, {_span(job.lock_ttl)}" if job.lock else "-") for job in jobs]
    name_width = max(len(row[0]) for row in rows)
    schedule_width = max(len(row[1]) for row in rows)
    lines = [f"{name:<{name_width}}  {schedule:<{schedule_width}}  {lock}" for name, schedule, lock in rows]
    for index in range(len(jobs) - 1, -1, -1):
        if jobs[index].note:
            lines.insert(index + 2, f"{'':<{name_width}}  note: {jobs[index].note}")
    return "".join(f"{line}\n" for line in lines)


# -- the server's application ------------------------------------------------------------------------------------------


def failure_of(error: BaseException) -> str:
    """An error as a command prints it: the class of every exception in its chain, as a traceback follows it, and the
    SQLSTATE; never a message, which can quote column values (D816). A context that fails to start names its cause
    at once: ``BeanCreationException caused by ContractDocumentsError``."""
    named, seen = type(error).__name__, {id(error)}
    current: BaseException | None = error
    while current is not None:
        link, current = _next_link(current)
        if current is None or id(current) in seen:
            break
        seen.add(id(current))
        named += f" {link} {type(current).__name__}"
    code = sqlstate(error)
    return f"{named} (SQLSTATE {code})" if code is not None else named


def _next_link(error: BaseException) -> tuple[str, BaseException | None]:
    """The exception a traceback prints before ``error``, and how they are linked."""
    if error.__cause__ is not None:
        return "caused by", error.__cause__
    if error.__context__ is not None and not error.__suppress_context__:
        return "while handling", error.__context__
    return "", None


def server_application() -> PyFlyApplication:
    """The server's application, scanned as ``serve`` scans it and not started: no database yet."""
    from pyfly.core import PyFlyApplication

    from baton_server.app import BatonApplication, configuration_path

    return PyFlyApplication(BatonApplication, config_path=configuration_path())


def scanned_jobs(application: PyFlyApplication | None = None) -> list[ScheduledJob]:
    """Every scheduled job of the server: the ``@scheduled`` methods of the classes its scan registered."""
    return discover((application or server_application()).context.container.registered_types())


@contextlib.contextmanager
def scheduler_off() -> Iterator[None]:
    """``pyfly.scheduling.enabled`` is false for the context this process starts, so it runs one job and starts no
    job's loop; the environment is put back as it was."""
    before = os.environ.get(SCHEDULER_SWITCH)
    os.environ[SCHEDULER_SWITCH] = "false"
    try:
        yield
    finally:
        if before is None:
            os.environ.pop(SCHEDULER_SWITCH, None)
        else:
            os.environ[SCHEDULER_SWITCH] = before


@asynccontextmanager
async def server_context(application: PyFlyApplication | None = None) -> AsyncIterator[Beans]:
    """The server's application context, started with the scheduler off and stopped after."""
    started = application or server_application()
    with scheduler_off():
        await started.startup()
        try:
            yield started.context
        finally:
            await started.shutdown()


# -- one run -----------------------------------------------------------------------------------------------------------


class _ErrorRecords(logging.Handler):
    """The errors logged while a job runs: a job that fails in one organization logs it and goes on to the next."""

    def __init__(self) -> None:
        super().__init__(logging.ERROR)
        self.count = 0

    def emit(self, record: logging.LogRecord) -> None:
        self.count += 1

    @contextlib.contextmanager
    def attached(self) -> Iterator[None]:
        root = logging.getLogger()
        root.addHandler(self)
        try:
            yield
        finally:
            root.removeHandler(self)


def _lock_of(beans: Beans) -> DistributedLock:
    """The context's lock bean, the one the scheduler takes; pyfly's local lock when the context has none."""
    try:
        return beans.get_bean(DistributedLock)
    except (NoSuchBeanError, NoUniqueBeanError):
        return LocalLock()


async def run(job: ScheduledJob, beans: Beans, *, out: TextIO, err: TextIO) -> int:
    """One run of ``job`` on its bean in ``beans``, under its lock as the scheduler takes it; the exit code."""
    bean = beans.get_bean(job.owner)
    lock = _lock_of(beans)
    if job.lock is not None and in_process(lock):
        err.write(
            f"note: {job.name} runs under an in-process lock ({described(lock)}): a replica's run of the job is not "
            "kept out\n"
        )
    if job.lock is not None and not await lock.try_acquire(job.lock, job.lock_ttl):
        err.write(
            f"{job.name} did not run: its lock {job.lock} is held by a run elsewhere; run it again once that run ends "
            f"(the lock lasts at most {_span(job.lock_ttl)})\n"
        )
        return EXIT_LOCKED
    try:
        return await _tick(job, getattr(bean, job.method), out=out, err=err)
    finally:
        if job.lock is not None:
            await _give_back(lock, job, job.lock, err=err)


async def _give_back(lock: DistributedLock, job: ScheduledJob, name: str, *, err: TextIO) -> None:
    """Release ``job``'s lock ``name``; a failure is told, never raised, so the job's own exit code stands: a job that
    ran and is reported as not run would be run again. The lock ends at its ttl at the latest (PostgreSQL's advisory
    lock discards the connection that failed, which ends the lock at once), as the scheduler leaves it."""
    try:
        await lock.release(name)
    except Exception as error:
        _log.warning("scheduled job lock release failed", job=job.name, lock=name, error=type(error).__name__)
        err.write(
            f"{job.name} ran, but giving its lock {name} back failed: {type(error).__name__}: {error}; the lock ends "
            f"at its ttl ({_span(job.lock_ttl)}) at the latest\n"
        )


async def _tick(job: ScheduledJob, method: Callable[[], Any], *, out: TextIO, err: TextIO) -> int:
    # As pyfly's scheduler runs a tick: an async job is time-boxed to its lock's ttl, a synchronous one runs in a
    # thread to its end (a thread cannot be cancelled).
    cancellable = inspect.iscoroutinefunction(method)
    deadline = asyncio.timeout(job.lock_ttl if job.lock is not None and cancellable else None)
    errors = _ErrorRecords()
    started = time.perf_counter()
    try:
        with errors.attached():
            async with deadline:
                answer = await method() if cancellable else await asyncio.to_thread(method)
    except Exception as error:
        if deadline.expired():
            err.write(
                f"{job.name} was cancelled: it ran past the {_span(job.lock_ttl)} ttl of its lock {job.lock}, as the "
                "scheduler cancels it\n"
            )
        else:
            _log.exception("scheduled job run failed", job=job.name)
            err.write(
                f"{job.name} failed after {time.perf_counter() - started:.2f} s: {type(error).__name__}: {error}\n"
            )
        return EXIT_FAILED
    if errors.count:
        plural = "" if errors.count == 1 else "s"
        err.write(
            f"{job.name} logged {errors.count} error{plural} while it ran (see the log); it answered "
            f"{reprlib.repr(answer)}\n"
        )
        return EXIT_FAILED
    out.write(f"{job.name} finished in {time.perf_counter() - started:.2f} s; it answered {reprlib.repr(answer)}\n")
    return EXIT_DONE


async def _run_in(start: Start, job: ScheduledJob, *, out: TextIO, err: TextIO) -> int:
    code: int | None = None
    try:
        async with start() as beans:
            code = await run(job, beans, out=out, err=err)
    except Exception as error:
        what = "did not run" if code is None else "ran, but stopping the server's context failed"
        err.write(f"{job.name} {what}: {type(error).__name__}: {error}\n")
        return EXIT_FAILED
    return code


# -- the command -------------------------------------------------------------------------------------------------------


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """``job ls`` and ``job run <name>`` under ``parser``."""
    actions = parser.add_subparsers(dest="job", required=True, metavar="{ls,run}")
    actions.add_parser(
        "ls",
        help="list the scheduled jobs with their schedules and locks",
        description="List the server's scheduled jobs by name, with their schedules, their cluster locks and what a "
        "run from here repeats. Needs no database.",
    )
    one = actions.add_parser(
        "run",
        help="run one job once, as the scheduler runs it",
        description="Run one scheduled job once in this server's configuration (PYFLY_PROFILES_ACTIVE, prod by "
        "default), with the scheduler off and under the job's own lock.",
        epilog="exit codes: 0 finished; 1 failed, logged an error, or ran past its lock's ttl; 2 no job has that "
        "name; 3 its lock is held by a run elsewhere",
    )
    one.add_argument("name", help="the job's name as job ls lists it, such as SignInHourly.run")


def command(
    arguments: argparse.Namespace,
    *,
    jobs: Callable[[], list[ScheduledJob]] | None = None,
    start: Start | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """``baton-server job ls`` or ``baton-server job run <name>``; the exit code. ``jobs`` and ``start`` default to the
    server's own application, scanned once for both."""
    stdout, stderr = out or sys.stdout, err or sys.stderr
    application = functools.cache(server_application)
    known = (jobs or (lambda: scanned_jobs(application())))()
    if arguments.job == "ls":
        stdout.write(_listing(known))
        return EXIT_DONE
    chosen = next((job for job in known if job.name == arguments.name), None)
    if chosen is None:
        names = "".join(f"  {job.name}\n" for job in known)
        stderr.write(
            f"baton-server job run: no scheduled job is named {arguments.name!r}. The jobs (baton-server job ls shows "
            f"their schedules):\n{names}"
        )
        return EXIT_UNKNOWN
    if chosen.note:
        stderr.write(f"note: {chosen.name}: {chosen.note}\n")
    return asyncio.run(_run_in(start or (lambda: server_context(application())), chosen, out=stdout, err=stderr))
