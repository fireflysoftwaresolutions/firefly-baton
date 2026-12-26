"""Each scheduled job's last success and last failure (ADR 0037, NFR-14), recorded on every run of the job, the
scheduler's and ``baton-server job run``'s alike.

:class:`ScheduledJobRuns` is a pyfly ``BeanPostProcessor``. After a bean's ``@post_construct`` it wraps each of the
bean's ``@scheduled`` methods on the bean, and pyfly's scheduler, which discovers its jobs only once every bean is
processed, calls the wrapper; so does ``baton-server job run``, which starts the same context with the scheduler off
and calls the job on its bean. The wrapper keeps the method's pyfly attributes (``functools.wraps``), so the scheduler
reads the same schedule, lock and ttl, and stays a coroutine function for an async job, so the lock's ttl still
time-boxes the run.

A run fails when it raises, when it logs an error while it runs (a job that fails in one organization logs it and goes
on to the next), or when it is cancelled (it ran past its lock's ttl, or a stop was cut short); otherwise it succeeds.
That is the rule of ``job run``'s exit code 1. The errors are the log records of level ERROR emitted in the run's own
context: its task, the tasks it starts and the threads ``asyncio.to_thread`` runs, so a run beside it or a request
never counts against it.

The label is the job's name as the scheduler logs it and ``job ls`` lists it (``Class.method``). When a bean is
processed, each of its jobs is recorded with its interval (:func:`interval_seconds`) and the time, so a job that never
succeeds still shows its age, counted from the replica's start; the rule ``BatonScheduledJobStale`` in
``deploy/observability/prometheus/baton-alerts.yaml`` reads both.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import datetime as dt
import functools
import inspect
import itertools
import logging
import time
from collections.abc import Callable, Iterator
from typing import Annotated, Any, Final
from zoneinfo import ZoneInfo

from pyfly.container import component
from pyfly.container.types import NoAutowire
from pyfly.scheduling.cron import CronExpression

from baton_server.shared.observability.metrics import BatonMetrics

CRON_FIRES: Final = 64
"""How many fire times of a cron its interval is the longest gap of: a day's cron reads two months, a weekday cron
its weekends, a minute's cron an hour."""

RECORDED: Final = "__baton_job_recorded__"
"""Set on the wrapper, so a bean processed twice is wrapped once."""


def interval_seconds(function: object, *, after: dt.datetime | None = None) -> float | None:
    """The longest time the schedule of a ``@scheduled`` function leaves between two of its runs: its fixed rate or
    delay, or the longest gap between the next :data:`CRON_FIRES` fire times of its cron after ``after`` (now by
    default), in its zone; None for a function without a trigger, which the scheduler skips."""
    cron = getattr(function, "__pyfly_scheduled_cron__", None)
    if cron is not None:
        zone: str | None = getattr(function, "__pyfly_scheduled_zone__", None)
        start = after or dt.datetime.now(dt.UTC)
        fires = CronExpression(cron, zone=zone).next_n_fire_times(
            CRON_FIRES, after=start.astimezone(ZoneInfo(zone) if zone else dt.UTC)
        )
        # Aware datetimes of one zone subtract as wall times: compare them in UTC, so a change of daylight saving
        # time counts its hour.
        moments = [fire.astimezone(dt.UTC) for fire in fires]
        return max((later - earlier).total_seconds() for earlier, later in itertools.pairwise(moments))
    for trigger in ("__pyfly_scheduled_fixed_rate__", "__pyfly_scheduled_fixed_delay__"):
        every: dt.timedelta | None = getattr(function, trigger, None)
        if every is not None:
            return every.total_seconds()
    return None


class _Run:
    """The errors logged so far in one run's context."""

    __slots__ = ("errors",)

    def __init__(self) -> None:
        self.errors = 0


_RUNS: Final[contextvars.ContextVar[tuple[_Run, ...]]] = contextvars.ContextVar("baton_job_runs", default=())


class _RunErrors(logging.Handler):
    """Counts each error record against every run of the context that emits it (a job that calls another job counts
    the record for both); a record emitted outside every run counts for none."""

    def __init__(self) -> None:
        super().__init__(logging.ERROR)

    def emit(self, record: logging.LogRecord) -> None:
        for run in _RUNS.get():
            run.errors += 1


_ERRORS: Final = _RunErrors()


@contextlib.contextmanager
def watched_run() -> Iterator[_Run]:
    """Count the errors logged in this context until the block ends. The counter sits on the root logger, checked at
    each run: a logging configuration that replaced the root's handlers since gets it back."""
    root = logging.getLogger()
    if _ERRORS not in root.handlers:
        root.addHandler(_ERRORS)
    run = _Run()
    token = _RUNS.set((*_RUNS.get(), run))
    try:
        yield run
    finally:
        _RUNS.reset(token)


@component
class ScheduledJobRuns:
    """Wraps every ``@scheduled`` method of each bean so that each run records its outcome (see the module docs)."""

    singletons_only = True
    """The scheduler runs singletons' jobs only."""

    def __init__(self, metrics: BatonMetrics, clock: Annotated[Callable[[], float], NoAutowire] = time.time) -> None:
        self._metrics = metrics
        self._clock = clock

    def before_init(self, bean: Any, bean_name: str) -> Any:
        return bean

    def after_init(self, bean: Any, bean_name: str) -> Any:
        for method, function in inspect.getmembers_static(type(bean)):
            if method.startswith("_") or not getattr(function, "__pyfly_scheduled__", False):
                continue
            current = getattr(bean, method)
            if getattr(current, RECORDED, False):
                continue
            interval = interval_seconds(function)
            if interval is None:
                continue
            job = f"{type(bean).__name__}.{method}"
            self._metrics.job_scheduled(job, interval, self._clock())
            setattr(bean, method, self._recorded(job, current))
        return bean

    def _recorded(self, job: str, method: Callable[..., Any]) -> Callable[..., Any]:
        wrapper: Callable[..., Any]
        if inspect.iscoroutinefunction(method):

            @functools.wraps(method)
            async def run_async(*args: Any, **kwargs: Any) -> Any:
                with watched_run() as run:
                    try:
                        answer = await method(*args, **kwargs)
                    except (Exception, asyncio.CancelledError):
                        self._metrics.job_failed(job, self._clock())
                        raise
                self._ended(job, run)
                return answer

            wrapper = run_async
        else:

            @functools.wraps(method)
            def run_sync(*args: Any, **kwargs: Any) -> Any:
                with watched_run() as run:
                    try:
                        answer = method(*args, **kwargs)
                    except Exception:
                        self._metrics.job_failed(job, self._clock())
                        raise
                self._ended(job, run)
                return answer

            wrapper = run_sync
        setattr(wrapper, RECORDED, True)
        return wrapper

    def _ended(self, job: str, run: _Run) -> None:
        if run.errors:
            self._metrics.job_failed(job, self._clock())
        else:
            self._metrics.job_succeeded(job, self._clock())
