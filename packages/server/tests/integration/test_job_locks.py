"""Scheduled jobs run once across replicas, on PostgreSQL 17: two server contexts in the test profile (two replicas) on
one database of their own, each with the scheduler and the cluster lock its configuration gives it.

The contexts start with the scheduler off, so none of the server's own jobs runs beside the test's; the test hands
each context's scheduler bean one locked job and starts it, as the context does with the jobs it scans.

- a locked job that fires on both replicas at the same time runs on one of them, and the other skips the tick;
- the lock is held only while the job runs: no lock before, one PostgreSQL advisory lock during the run, on a
  connection that is idle and outside any transaction (so the role's transaction and idle-in-transaction timeouts
  never end it), and none after;
- a job that fails gives its lock back: the other replica cannot take it while the job runs, and takes it once the
  job has failed;
- ``baton-server job run <name>`` takes the same lock: while a replica holds the job's lock, the command exits 3
  without running the job;
- a server context takes up every job of the server with its interval, and the scheduler's run of one of the server's
  own jobs, under its ``baton.`` lock on PostgreSQL, records its last success;
- a replica says at start when its cluster lock is in-process (``pyfly.scheduling.lock.provider: none``), and says
  nothing with the lock pyfly.yaml configures.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import logging
import os
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from pyfly.core import PyFlyApplication
from pyfly.scheduling import scheduled
from pyfly.scheduling.lock import DistributedLock, LocalLock
from pyfly.scheduling.task_scheduler import TaskScheduler

from baton_server.app import BatonApplication, configuration_path
from baton_server.identity.application.sign_in_jobs import SignInRefusalsCounted
from baton_server.shared.jobs_command import EXIT_LOCKED, discover, scanned_jobs
from baton_server.shared.observability import cluster_lock
from baton_server.shared.observability.metrics import (
    JOB_INTERVAL,
    JOB_LAST_SUCCESS,
    JOB_SCHEDULED_SINCE,
    BatonMetrics,
)
from baton_server.shared.persistence.maintenance import MaintenanceJobs

LOCK = "baton.test-job-locks"
WAIT_SECONDS = 30
COMMAND_SECONDS = 180

SESSION_LOCKS = (
    "SELECT a.state, a.xact_start IS NULL AS outside_transaction FROM pg_locks l "
    "JOIN pg_stat_activity a ON a.pid = l.pid "
    "WHERE l.locktype = 'advisory' AND l.granted AND l.objsubid = 1 "
    "AND l.database = (SELECT oid FROM pg_database WHERE datname = current_database())"
)
"""The single-key advisory locks held on the test's database: only the scheduler's cluster locks, since nothing else
runs on it while a test waits."""


@contextlib.contextmanager
def environment(values: dict[str, str]) -> Iterator[None]:
    saved = {key: os.environ.get(key) for key in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def server_environment(database: Any) -> dict[str, str]:
    """A replica's configuration as a deployment sets it, with the scheduler off: the test profile and the runtime
    role's database URL."""
    return {
        "PYFLY_PROFILES_ACTIVE": "test",
        "PYFLY_DATA_RELATIONAL_URL": database.url("baton_app", driver="asyncpg"),
        "PYFLY_SCHEDULING_ENABLED": "false",
    }


@dataclass
class Replica:
    name: str
    scheduler: TaskScheduler
    lock: DistributedLock
    application: PyFlyApplication


@dataclass
class Runs:
    """What the test's job saw: which replica ran it, and the gate that lets a run end."""

    replicas: list[str] = field(default_factory=list)
    entered: asyncio.Event = field(default_factory=asyncio.Event)
    decided: asyncio.Event = field(default_factory=asyncio.Event)
    gate: asyncio.Event = field(default_factory=asyncio.Event)


class Job:
    """One locked job: every hour, the first tick at once, so both replicas fire it as they start."""

    def __init__(self, replica: str, runs: Runs, *, fails: bool = False) -> None:
        self._replica = replica
        self._runs = runs
        self._fails = fails

    @scheduled(fixed_rate=dt.timedelta(hours=1), lock=LOCK, lock_ttl=dt.timedelta(minutes=5))
    async def tick(self) -> None:
        self._runs.replicas.append(self._replica)
        self._runs.entered.set()
        if len(self._runs.replicas) > 1:
            self._runs.decided.set()
        await self._runs.gate.wait()
        if self._fails:
            raise RuntimeError("the job failed")


class Skips(logging.Handler):
    """Sets ``decided`` when a replica's scheduler skips a tick of the test's job because its lock is held."""

    def __init__(self, runs: Runs) -> None:
        super().__init__(logging.DEBUG)
        self.count = 0
        self._runs = runs

    def emit(self, record: logging.LogRecord) -> None:
        if "held elsewhere" in str(record.msg) and LOCK in (record.args or ()):
            self.count += 1
            self._runs.decided.set()


@contextlib.contextmanager
def skips_logged(runs: Runs) -> Iterator[Skips]:
    logger = logging.getLogger("pyfly.scheduling.task_scheduler")
    handler, level = Skips(runs), logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        yield handler
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)


@pytest.fixture(scope="module")
def database(database_factory: Callable[..., Any]) -> Any:
    return database_factory("baton_job_locks")


@contextlib.asynccontextmanager
async def replicas(database: Any) -> AsyncIterator[tuple[Replica, Replica]]:
    """Two server contexts on ``database``, started and stopped together."""
    started: list[PyFlyApplication] = []
    try:
        with environment(server_environment(database)):
            for _ in range(2):
                application = PyFlyApplication(BatonApplication, config_path=configuration_path())
                await application.startup()
                started.append(application)
        yield tuple(  # type: ignore[misc]
            Replica(
                name,
                application.context.get_bean(TaskScheduler),
                application.context.get_bean(DistributedLock),
                application,
            )
            for name, application in zip(("a", "b"), started, strict=True)
        )
    finally:
        for application in reversed(started):
            await application.shutdown()


class Released:
    """A replica's cluster lock, telling the test when the scheduler gives ``name`` back: the run has ended."""

    def __init__(self, lock: DistributedLock, name: str) -> None:
        self._lock = lock
        self._name = name
        self.taken: list[str] = []
        self.given_back = asyncio.Event()

    async def try_acquire(self, name: str, ttl: float) -> bool:
        acquired = await self._lock.try_acquire(name, ttl)
        if acquired:
            self.taken.append(name)
        return acquired

    async def release(self, name: str) -> None:
        await self._lock.release(name)
        if name == self._name:
            self.given_back.set()


async def session_locks(database: Any) -> list[tuple[str, bool]]:
    async with database.connect() as connection:
        return [(row["state"], row["outside_transaction"]) for row in await connection.fetch(SESSION_LOCKS)]


async def until(event: asyncio.Event) -> None:
    await asyncio.wait_for(event.wait(), WAIT_SECONDS)


async def test_a_locked_job_that_fires_on_two_replicas_at_once_runs_on_one_and_the_other_skips_it(
    database: Any,
) -> None:
    runs = Runs()
    async with replicas(database) as (a, b):
        a.scheduler.discover([Job(a.name, runs)])
        b.scheduler.discover([Job(b.name, runs)])
        with skips_logged(runs) as skipped:
            await asyncio.gather(a.scheduler.start(), b.scheduler.start())
            await until(runs.entered)
            await until(runs.decided)
            ran = list(runs.replicas)
            runs.gate.set()
            await asyncio.gather(a.scheduler.stop(), b.scheduler.stop())
    assert len(ran) == 1, f"the job ran on {ran}"
    assert skipped.count == 1


async def test_the_lock_is_held_while_the_job_runs_and_only_then(database: Any) -> None:
    runs = Runs()
    async with replicas(database) as (a, b):
        a.scheduler.discover([Job(a.name, runs)])
        before = await session_locks(database)
        await a.scheduler.start()
        await until(runs.entered)
        during = await session_locks(database)
        runs.gate.set()
        await a.scheduler.stop()
        after = await session_locks(database)
        taken = await b.lock.try_acquire(LOCK, 60)
        if taken:
            await b.lock.release(LOCK)
    assert before == []
    assert during == [("idle", True)]
    assert after == []
    assert taken


async def test_a_job_that_fails_gives_its_lock_back(database: Any) -> None:
    runs = Runs()
    async with replicas(database) as (a, b):
        a.scheduler.discover([Job(a.name, runs, fails=True)])
        await a.scheduler.start()
        await until(runs.entered)
        taken_while_it_runs = await b.lock.try_acquire(LOCK, 60)
        runs.gate.set()
        await a.scheduler.stop()
        taken_after_it_failed = await b.lock.try_acquire(LOCK, 60)
        if taken_after_it_failed:
            await b.lock.release(LOCK)
    assert not taken_while_it_runs
    assert taken_after_it_failed
    assert await session_locks(database) == []


async def test_job_run_exits_3_without_running_while_a_replica_holds_the_jobs_lock(database: Any) -> None:
    (job,) = discover([SignInRefusalsCounted])
    assert job.lock is not None
    async with replicas(database) as (a, _):
        assert await a.lock.try_acquire(job.lock, job.lock_ttl)
        try:
            completed = await asyncio.to_thread(
                subprocess.run,
                [sys.executable, "-m", "baton_server.main", "job", "run", job.name],
                env={
                    **{key: value for key, value in os.environ.items() if not key.startswith(("PYFLY_", "BATON_"))},
                    **server_environment(database),
                },
                capture_output=True,
                text=True,
                timeout=COMMAND_SECONDS,
                check=False,
            )
        finally:
            await a.lock.release(job.lock)
    assert completed.returncode == EXIT_LOCKED, completed.stdout[-3000:] + completed.stderr[-3000:]
    assert f"{job.name} did not run: its lock {job.lock} is held by a run elsewhere" in completed.stderr
    assert "finished in" not in completed.stdout


async def test_a_server_context_takes_up_its_jobs_and_records_the_schedulers_run_of_one(database: Any) -> None:
    job = "MaintenanceJobs.remove_expired_live_events"
    names = [scheduled_job.name for scheduled_job in scanned_jobs()]
    async with replicas(database) as (a, _):
        context_started = time.time()
        lock = Released(a.lock, "baton.remove-expired-live-events")
        scheduler = TaskScheduler(lock=lock)
        scheduler.discover([a.application.context.get_bean(MaintenanceJobs)])
        await scheduler.start()
        try:
            await until(lock.given_back)
        finally:
            await scheduler.stop()
    taken_up = {name: BatonMetrics.sample(JOB_INTERVAL.name, scheduled_job=name) for name in names}
    assert [name for name, interval in taken_up.items() if not interval] == []
    assert all(BatonMetrics.sample(JOB_SCHEDULED_SINCE.name, scheduled_job=name) for name in names)
    assert "baton.remove-expired-live-events" in lock.taken
    succeeded = BatonMetrics.sample(JOB_LAST_SUCCESS.name, scheduled_job=job)
    assert succeeded is not None
    assert succeeded >= context_started


class Warnings:
    """The cluster lock check's logger, recording its warnings."""

    def __init__(self) -> None:
        self.locks: list[str] = []

    def warning(self, event: str, **fields: Any) -> None:
        self.locks.append(str(fields["lock"]))


async def test_a_replica_says_at_start_when_its_cluster_lock_is_in_process(
    database: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    warnings = Warnings()
    monkeypatch.setattr(cluster_lock, "_log", warnings)
    locks: list[DistributedLock] = []
    for provider in ({}, {"PYFLY_SCHEDULING_LOCK_PROVIDER": "none"}):
        with environment({**server_environment(database), **provider}):
            application = PyFlyApplication(BatonApplication, config_path=configuration_path())
            await application.startup()
        try:
            locks.append(application.context.get_bean(DistributedLock))
        finally:
            await application.shutdown()
    assert not isinstance(locks[0], LocalLock)
    assert isinstance(locks[1], LocalLock)
    assert warnings.locks == ["LocalLock"]
