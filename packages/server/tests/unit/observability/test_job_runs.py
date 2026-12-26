"""Each run of a scheduled job records its outcome (ADR 0037, NFR-14): a run that ends without an error sets the job's
last success, a run that raises, logs an error or is cancelled at its lock's ttl sets its last failure, and each job is
taken up with the longest gap its schedule leaves between runs. pyfly's own scheduler runs the processed bean's jobs
with their schedule, lock and ttl.

prometheus_client's collectors are process-global, so every test has jobs of its own (their names are the labels)
and a clock of its own."""

from __future__ import annotations

import asyncio
import datetime as dt
import inspect
import logging
from pathlib import Path

import pytest
import yaml
from pyfly.observability.metrics import MetricsRegistry
from pyfly.scheduling import scheduled
from pyfly.scheduling.task_scheduler import TaskScheduler

from baton_server.shared.jobs_command import discover
from baton_server.shared.observability.jobs import ScheduledJobRuns, interval_seconds
from baton_server.shared.observability.metrics import (
    JOB_INTERVAL,
    JOB_LAST_FAILURE,
    JOB_LAST_SUCCESS,
    JOB_SCHEDULED_SINCE,
    BatonMetrics,
    MetricDefinition,
)

FOREVER = 10
"""A bound on waiting for the scheduler's runs and on its stop, so a run the ttl no longer cancels fails the test
instead of hanging it: a stop cut short cancels the runs still going."""


class Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def recorder(clock: Clock) -> ScheduledJobRuns:
    return ScheduledJobRuns(BatonMetrics(MetricsRegistry()), clock)


def sample(definition: MetricDefinition, job: str) -> float | None:
    return BatonMetrics.sample(definition.name, scheduled_job=job)


def log_error(message: str) -> None:
    logging.getLogger("baton_server.test_job_runs").error(message)


class Retention:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    @scheduled(cron="20 2 * * *", lock="baton.test-retention", lock_ttl=dt.timedelta(minutes=40))
    async def nightly(self) -> int:
        self._clock.now += 5  # the run lasts 5 seconds
        return 12


class Checkpoints:
    @scheduled(cron="5 * * * *", lock="baton.test-checkpoints", lock_ttl=dt.timedelta(minutes=50))
    async def hourly(self) -> int:
        raise RuntimeError("the checkpoint sink is unreachable")


class Notices:
    @scheduled(cron="7 6 * * *", lock="baton.test-notices", lock_ttl=dt.timedelta(hours=1))
    async def daily(self) -> int:
        log_error("the notices of one organization failed")
        return 3


class Pair:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.go = asyncio.Event()

    @scheduled(fixed_delay=dt.timedelta(minutes=1))
    async def quiet(self) -> int:
        self.started.set()
        await self.go.wait()
        return 0

    @scheduled(fixed_delay=dt.timedelta(minutes=1))
    async def noisy(self) -> int:
        log_error("the pass of one organization failed")
        return 0


class Threaded:
    @scheduled(fixed_delay=dt.timedelta(minutes=5))
    def blocking(self) -> int:
        log_error("a blocking pass failed")
        return 1

    @scheduled(fixed_delay=dt.timedelta(minutes=5))
    def fine(self) -> int:
        return 2

    @scheduled(fixed_delay=dt.timedelta(minutes=5))
    async def offloaded(self) -> int:
        return await asyncio.to_thread(self.blocking_part)

    def blocking_part(self) -> int:
        log_error("the blocking part of an async job failed")
        return 4


class Sweeps:
    def __init__(self) -> None:
        self.ticked = asyncio.Event()
        self.cancelled = asyncio.Event()

    @scheduled(fixed_delay=dt.timedelta(hours=1), lock="baton.test-sweeps", lock_ttl=dt.timedelta(minutes=10))
    async def tick(self) -> int:
        self.ticked.set()
        return 0

    @scheduled(fixed_delay=dt.timedelta(hours=1), lock="baton.test-hang", lock_ttl=dt.timedelta(milliseconds=50))
    async def hang(self) -> int:
        try:
            await asyncio.Event().wait()
        finally:
            self.cancelled.set()
        return 0


class Schedules:
    @scheduled(cron="41 * * * *", lock="baton.test-schedules", lock_ttl=dt.timedelta(minutes=50))
    async def hourly(self) -> int:
        return 0

    @scheduled(fixed_rate=dt.timedelta(days=1), lock="baton.test-daily", lock_ttl=dt.timedelta(hours=1))
    async def daily(self) -> int:
        return 0

    @scheduled(fixed_delay=dt.timedelta(seconds=30))
    async def sweep(self) -> int:
        return 0

    async def helper(self) -> int:
        """Not scheduled: never a job."""
        return 0


class RecordingLock:
    """pyfly's lock port, recording what the scheduler takes and gives back."""

    def __init__(self) -> None:
        self.taken: list[tuple[str, float]] = []
        self.released: list[str] = []

    async def try_acquire(self, name: str, ttl: float) -> bool:
        self.taken.append((name, ttl))
        return True

    async def release(self, name: str) -> None:
        self.released.append(name)


async def test_a_run_that_ends_without_an_error_sets_the_jobs_last_success_to_when_it_ended() -> None:
    clock = Clock(1_800_000_000.0)
    bean = recorder(clock).after_init(Retention(clock), "retention")

    assert await bean.nightly() == 12

    assert sample(JOB_LAST_SUCCESS, "Retention.nightly") == 1_800_000_005.0
    assert sample(JOB_LAST_FAILURE, "Retention.nightly") is None


async def test_a_run_that_raises_sets_the_jobs_last_failure_and_raises_on() -> None:
    clock = Clock(1_800_000_100.0)
    bean = recorder(clock).after_init(Checkpoints(), "checkpoints")

    with pytest.raises(RuntimeError, match="unreachable"):
        await bean.hourly()

    assert sample(JOB_LAST_FAILURE, "Checkpoints.hourly") == 1_800_000_100.0
    assert sample(JOB_LAST_SUCCESS, "Checkpoints.hourly") is None


async def test_a_run_that_logs_an_error_and_goes_on_fails_and_still_answers() -> None:
    clock = Clock(1_800_000_200.0)
    bean = recorder(clock).after_init(Notices(), "notices")

    assert await bean.daily() == 3

    assert sample(JOB_LAST_FAILURE, "Notices.daily") == 1_800_000_200.0
    assert sample(JOB_LAST_SUCCESS, "Notices.daily") is None


async def test_an_error_logged_beside_a_run_does_not_count_against_it() -> None:
    clock = Clock(1_800_000_300.0)
    bean = recorder(clock).after_init(Pair(), "pair")

    quiet = asyncio.create_task(bean.quiet())
    await bean.started.wait()
    log_error("a request failed while the job ran")
    await bean.noisy()
    bean.go.set()
    await quiet

    assert sample(JOB_LAST_SUCCESS, "Pair.quiet") == 1_800_000_300.0
    assert sample(JOB_LAST_FAILURE, "Pair.quiet") is None
    assert sample(JOB_LAST_FAILURE, "Pair.noisy") == 1_800_000_300.0


async def test_a_synchronous_job_stays_synchronous_and_errors_logged_in_its_thread_count() -> None:
    clock = Clock(1_800_000_400.0)
    bean = recorder(clock).after_init(Threaded(), "threaded")

    assert not inspect.iscoroutinefunction(bean.blocking)
    assert await asyncio.to_thread(bean.blocking) == 1
    assert await asyncio.to_thread(bean.fine) == 2
    assert await bean.offloaded() == 4

    assert sample(JOB_LAST_FAILURE, "Threaded.blocking") == 1_800_000_400.0
    assert sample(JOB_LAST_SUCCESS, "Threaded.blocking") is None
    assert sample(JOB_LAST_SUCCESS, "Threaded.fine") == 1_800_000_400.0
    assert sample(JOB_LAST_FAILURE, "Threaded.offloaded") == 1_800_000_400.0
    assert sample(JOB_LAST_SUCCESS, "Threaded.offloaded") is None


async def test_the_scheduler_runs_a_recorded_job_under_its_lock_and_ttl_and_records_each_outcome() -> None:
    clock = Clock(1_800_000_500.0)
    bean = recorder(clock).after_init(Sweeps(), "sweeps")
    lock = RecordingLock()
    scheduler = TaskScheduler(lock=lock)

    assert scheduler.discover([bean]) == 2
    await scheduler.start()
    try:
        async with asyncio.timeout(FOREVER):
            await bean.ticked.wait()
            await bean.cancelled.wait()
    finally:
        async with asyncio.timeout(FOREVER):
            await scheduler.stop()

    assert sorted(lock.taken) == [("baton.test-hang", 0.05), ("baton.test-sweeps", 600.0)]
    assert sorted(lock.released) == ["baton.test-hang", "baton.test-sweeps"]
    assert sample(JOB_LAST_SUCCESS, "Sweeps.tick") == 1_800_000_500.0
    assert sample(JOB_LAST_FAILURE, "Sweeps.hang") == 1_800_000_500.0
    assert sample(JOB_LAST_SUCCESS, "Sweeps.hang") is None


def test_each_job_is_taken_up_under_its_job_ls_name_with_its_interval_when_its_bean_is_processed() -> None:
    clock = Clock(1_800_000_600.0)
    recorder(clock).after_init(Schedules(), "schedules")

    names = [job.name for job in discover([Schedules])]
    assert names == ["Schedules.daily", "Schedules.hourly", "Schedules.sweep"]
    assert [sample(JOB_INTERVAL, name) for name in names] == [86_400.0, 3_600.0, 30.0]
    assert [sample(JOB_SCHEDULED_SINCE, name) for name in names] == [1_800_000_600.0] * 3
    assert sample(JOB_INTERVAL, "Schedules.helper") is None


@pytest.mark.parametrize(
    ("trigger", "seconds"),
    [
        ({"cron": "5 * * * *"}, 3_600.0),
        ({"cron": "*/15 * * * *"}, 900.0),
        ({"cron": "17 3 * * *"}, 86_400.0),
        ({"cron": "0 9 * * 1-5"}, 259_200.0),  # Friday 09:00 to Monday 09:00
        ({"cron": "0 3 * * *", "zone": "Europe/Madrid"}, 90_000.0),  # the night of October 25 lasts 25 hours
        ({"fixed_rate": dt.timedelta(days=1)}, 86_400.0),
        ({"fixed_delay": dt.timedelta(minutes=10)}, 600.0),
    ],
)
def test_the_interval_is_the_longest_gap_the_schedule_leaves_between_two_runs(
    trigger: dict[str, object], seconds: float
) -> None:
    @scheduled(**trigger)  # type: ignore[arg-type]
    async def job() -> None:
        return None

    assert interval_seconds(job, after=dt.datetime(2026, 10, 1, tzinfo=dt.UTC)) == seconds


RESOURCES = Path(__file__).resolve().parents[3] / "src" / "baton_server" / "resources"


@pytest.mark.parametrize("profile", sorted(path.name for path in RESOURCES.glob("pyfly*.yaml")))
def test_no_profile_raises_a_server_logger_above_error_so_job_errors_reach_the_count(profile: str) -> None:
    """A job's failure counts through the ERROR records that reach the root logger's handler; a profile that set the
    root, or a logger above a job's, to CRITICAL would drop them, and a failing job would count as a success."""
    document = yaml.safe_load((RESOURCES / profile).read_text(encoding="utf-8")) or {}
    levels = ((document.get("pyfly") or {}).get("logging") or {}).get("level") or {}
    covering = {name: level for name, level in levels.items() if name == "root" or name.startswith("baton_server")}
    raised = {
        name: level for name, level in covering.items() if logging.getLevelName(str(level).upper()) > logging.ERROR
    }
    assert raised == {}
