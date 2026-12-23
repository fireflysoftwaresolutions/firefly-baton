"""``baton-server job``: the parser, the registry of scheduled jobs by the name pyfly's scheduler logs them with, and
one run as the scheduler runs a tick (the job's lock first, the lock's ttl as a time box), with the exit codes the
operator and the end-to-end harness read. The beans here are small classes with ``@scheduled`` methods; the server's
own jobs are scanned once, to check that every note names one of them.
"""

import asyncio
import datetime as dt
import io
import logging
import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import pytest
from pyfly.container.exceptions import NoSuchBeanError
from pyfly.core import Config
from pyfly.observability.metrics import MetricsRegistry
from pyfly.scheduling import scheduled
from pyfly.scheduling.lock import DistributedLock

from baton_server.main import parser
from baton_server.shared.jobs_command import (
    EXIT_DONE,
    EXIT_FAILED,
    EXIT_LOCKED,
    EXIT_UNKNOWN,
    NOTES,
    ScheduledJob,
    command,
    discover,
    scanned_jobs,
    scheduler_off,
)
from baton_server.shared.observability.jobs import ScheduledJobRuns
from baton_server.shared.observability.metrics import JOB_LAST_FAILURE, JOB_LAST_SUCCESS, JOB_NAME, BatonMetrics

HOURLY_NOTE = "a second run in the same hour announces the hour again"
LOCK_NAME = re.compile(r"baton\.[a-z0-9]+(?:-[a-z0-9]+)*")
"""A cluster lock of the server's jobs: a kebab-case name under ``baton.``, the advisory locks' own namespace."""


class Ledger:
    """Jobs of each trigger kind, as a context's application jobs module declares them."""

    def __init__(self) -> None:
        self.runs: list[str] = []
        self.release = asyncio.Event()

    @scheduled(cron="10 * * * *", lock="baton.ledger-hourly", lock_ttl=dt.timedelta(minutes=50))
    async def hourly(self) -> int:
        self.runs.append("hourly")
        return 3

    @scheduled(fixed_delay=dt.timedelta(seconds=30))
    async def sweep(self) -> int:
        self.runs.append("sweep")
        return 0

    @scheduled(fixed_rate=dt.timedelta(days=1), lock=True)
    async def clean(self) -> int:
        self.runs.append("clean")
        return 0

    async def helper(self) -> int:
        """Not scheduled: never a job."""
        return 0


class Troubled:
    @scheduled(cron="0 3 * * *", lock="baton.troubled-broken", lock_ttl=dt.timedelta(minutes=5))
    async def broken(self) -> int:
        raise RuntimeError("the checkpoint sink is unreachable")

    @scheduled(fixed_delay=dt.timedelta(minutes=5))
    async def partial(self) -> int:
        logging.getLogger("baton_server.troubled").error("the pass of one organization failed")
        return 1

    @scheduled(cron="0 4 * * *", lock="baton.troubled-slow", lock_ttl=dt.timedelta(milliseconds=20))
    async def slow(self) -> int:
        # Never set: the run lasts until the lock's ttl cancels it; without that time box it fails on its own
        # timeout instead of waiting forever.
        async with asyncio.timeout(5):
            await asyncio.Event().wait()
        return 0

    @scheduled(fixed_delay=dt.timedelta(minutes=1))
    def synchronous(self) -> int:
        return 7


class RecordingLock:
    """pyfly's lock port, recording what the run takes and gives back; ``held`` refuses every acquisition."""

    def __init__(self, *, held: bool = False) -> None:
        self.held = held
        self.taken: list[tuple[str, float]] = []
        self.released: list[str] = []

    async def try_acquire(self, name: str, ttl: float) -> bool:
        if self.held:
            return False
        self.taken.append((name, ttl))
        return True

    async def release(self, name: str) -> None:
        self.released.append(name)


class UnreleasableLock(RecordingLock):
    """A lock whose release fails, as PostgreSQL's advisory lock does when the connection that holds it dropped."""

    async def release(self, name: str) -> None:
        raise ConnectionError("the connection was closed in the middle of the operation")


class Beans:
    """The started application context, as far as a run uses it: the job's bean and the lock bean."""

    def __init__(self, lock: RecordingLock | None, *instances: object) -> None:
        self.lock = lock
        self.instances = {type(instance): instance for instance in instances}
        self.started = 0

    def get_bean(self, bean_type: type) -> Any:
        if bean_type is DistributedLock:
            if self.lock is None:
                raise NoSuchBeanError(bean_type=bean_type)
            return self.lock
        return self.instances[bean_type]

    def starter(self) -> Callable[[], Any]:
        @asynccontextmanager
        async def start() -> AsyncIterator[Beans]:
            self.started += 1
            yield self

        return start


def ran(argv: list[str], beans: Beans, *classes: type) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = command(
        parser().parse_args(argv),
        jobs=lambda: discover(classes or (Ledger, Troubled), notes={"Ledger.hourly": HOURLY_NOTE}),
        start=beans.starter(),
        out=out,
        err=err,
    )
    return code, out.getvalue(), err.getvalue()


# -- the parser -------------------------------------------------------------------------------------------------------


def test_job_ls_and_job_run_with_a_name_parse_to_their_commands() -> None:
    listed = parser().parse_args(["job", "ls"])
    run = parser().parse_args(["job", "run", "SignInHourly.run"])

    assert (listed.command, listed.job) == ("job", "ls")
    assert (run.command, run.job, run.name) == ("job", "run", "SignInHourly.run")


@pytest.mark.parametrize("argv", [["job"], ["job", "run"], ["job", "start", "SignInHourly.run"]])
def test_a_job_command_without_its_parts_is_a_usage_error(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        parser().parse_args(argv)

    assert stopped.value.code == 2
    assert "usage: baton-server job" in capsys.readouterr().err


# -- the registry -----------------------------------------------------------------------------------------------------


def test_each_job_is_named_as_the_scheduler_logs_it_with_its_schedule_and_lock() -> None:
    jobs = discover([Ledger], notes={"Ledger.hourly": HOURLY_NOTE})

    assert jobs == [
        ScheduledJob("Ledger.clean", Ledger, "clean", "every 1d", "Ledger.clean", 60.0, None),
        ScheduledJob(
            "Ledger.hourly", Ledger, "hourly", "cron 10 * * * * (UTC)", "baton.ledger-hourly", 3000.0, HOURLY_NOTE
        ),
        ScheduledJob("Ledger.sweep", Ledger, "sweep", "30s after each run ends", None, 60.0, None),
    ]


def test_every_note_names_a_scheduled_job_of_the_server() -> None:
    names = {job.name for job in scanned_jobs()}

    assert set(NOTES) <= names
    assert {
        "SignInHourly.run",
        "SignInRefusalsCounted.run",
        "DomainChecks.run",
        "MaintenanceJobs.remove_expired_rows",
    } <= names


def test_every_job_of_the_server_has_a_lock_of_its_own_under_baton_and_a_name_its_metrics_take() -> None:
    jobs = scanned_jobs()
    locks = [job.lock for job in jobs if job.lock is not None]
    maintenance = {job.method: job.lock for job in jobs if job.owner.__name__ == "MaintenanceJobs"}

    assert [lock for lock in locks if not LOCK_NAME.fullmatch(lock)] == []
    assert len(set(locks)) == len(locks)
    assert len(maintenance) == 5
    assert maintenance == {method: f"baton.{method.replace('_', '-')}" for method in maintenance}
    assert [job.name for job in jobs if not JOB_NAME.fullmatch(job.name)] == []


def test_job_ls_lists_every_job_with_its_schedule_its_lock_and_what_a_run_from_here_repeats() -> None:
    beans = Beans(RecordingLock())

    code, out, err = ran(["job", "ls"], beans, Ledger)

    assert code == EXIT_DONE
    assert err == ""
    assert beans.started == 0
    assert out == (
        "NAME           SCHEDULE                 LOCK\n"
        "Ledger.clean   every 1d                 Ledger.clean, 1m\n"
        "Ledger.hourly  cron 10 * * * * (UTC)    baton.ledger-hourly, 50m\n"
        f"               note: {HOURLY_NOTE}\n"
        "Ledger.sweep   30s after each run ends  -\n"
    )


# -- one run ----------------------------------------------------------------------------------------------------------


def test_an_unknown_name_exits_2_with_the_list_and_starts_no_context() -> None:
    beans = Beans(RecordingLock(), Ledger())

    code, out, err = ran(["job", "run", "Ledger.weekly"], beans, Ledger)

    assert code == EXIT_UNKNOWN
    assert out == ""
    assert beans.started == 0
    assert err == (
        "baton-server job run: no scheduled job is named 'Ledger.weekly'. The jobs (baton-server job ls shows their "
        "schedules):\n  Ledger.clean\n  Ledger.hourly\n  Ledger.sweep\n"
    )


def test_a_run_takes_the_jobs_lock_with_its_ttl_runs_it_once_and_exits_0() -> None:
    ledger, lock = Ledger(), RecordingLock()

    code, out, _ = ran(["job", "run", "Ledger.hourly"], Beans(lock, ledger))

    assert code == EXIT_DONE
    assert ledger.runs == ["hourly"]
    assert lock.taken == [("baton.ledger-hourly", 3000.0)]
    assert lock.released == ["baton.ledger-hourly"]
    assert re.fullmatch(r"Ledger\.hourly finished in \d+\.\d\d s; it answered 3\n", out)


def test_a_job_with_a_note_says_it_before_it_runs() -> None:
    code, _, err = ran(["job", "run", "Ledger.hourly"], Beans(RecordingLock(), Ledger()))

    assert code == EXIT_DONE
    assert err == f"note: Ledger.hourly: {HOURLY_NOTE}\n"


def test_a_job_without_a_lock_runs_without_taking_one() -> None:
    ledger, lock = Ledger(), RecordingLock()

    code, _, _ = ran(["job", "run", "Ledger.sweep"], Beans(lock, ledger))

    assert code == EXIT_DONE
    assert ledger.runs == ["sweep"]
    assert lock.taken == []


def test_a_context_without_a_lock_bean_runs_the_job_as_the_scheduler_does_with_its_local_lock_and_says_so() -> None:
    ledger = Ledger()

    code, _, err = ran(["job", "run", "Ledger.hourly"], Beans(None, ledger))

    assert code == EXIT_DONE
    assert ledger.runs == ["hourly"]
    assert (
        "note: Ledger.hourly runs under an in-process lock (LocalLock): a replica's run of the job is not kept out\n"
    ) in err


def test_a_job_without_a_lock_runs_without_a_note_on_the_lock() -> None:
    code, _, err = ran(["job", "run", "Ledger.sweep"], Beans(None, Ledger()))

    assert code == EXIT_DONE
    assert "in-process lock" not in err


def test_a_job_whose_lock_is_held_elsewhere_exits_3_without_running() -> None:
    ledger = Ledger()

    code, out, err = ran(["job", "run", "Ledger.hourly"], Beans(RecordingLock(held=True), ledger))

    assert code == EXIT_LOCKED
    assert ledger.runs == []
    assert out == ""
    assert err.endswith(
        "Ledger.hourly did not run: its lock baton.ledger-hourly is held by a run elsewhere; run it again once that "
        "run ends (the lock lasts at most 50m)\n"
    )


def test_a_job_that_raises_exits_1_with_its_error_and_gives_its_lock_back() -> None:
    lock = RecordingLock()

    code, out, err = ran(["job", "run", "Troubled.broken"], Beans(lock, Troubled()))

    assert code == EXIT_FAILED
    assert out == ""
    assert re.search(
        r"^Troubled\.broken failed after \d+\.\d\d s: RuntimeError: the checkpoint sink is unreachable$", err, re.M
    )
    assert lock.released == ["baton.troubled-broken"]


def test_a_job_that_ran_keeps_its_exit_code_and_says_so_when_giving_its_lock_back_fails() -> None:
    # "did not run" would send the operator to run it again: a second hourly announcement.
    ledger = Ledger()

    code, out, err = ran(["job", "run", "Ledger.hourly"], Beans(UnreleasableLock(), ledger))

    assert code == EXIT_DONE
    assert ledger.runs == ["hourly"]
    assert re.search(r"^Ledger\.hourly finished in \d+\.\d\d s; it answered 3$", out, re.M)
    assert "did not run" not in err
    assert err.endswith(
        "Ledger.hourly ran, but giving its lock baton.ledger-hourly back failed: ConnectionError: the connection was "
        "closed in the middle of the operation; the lock ends at its ttl (50m) at the latest\n"
    )


def test_a_job_that_logs_an_error_and_goes_on_exits_1() -> None:
    code, out, err = ran(["job", "run", "Troubled.partial"], Beans(RecordingLock(), Troubled()))

    assert code == EXIT_FAILED
    assert out == ""
    assert re.search(r"^Troubled\.partial logged 1 error while it ran \(see the log\); it answered 1$", err, re.M)


def test_a_locked_run_past_its_locks_ttl_is_cancelled_and_exits_1() -> None:
    lock = RecordingLock()

    code, _, err = ran(["job", "run", "Troubled.slow"], Beans(lock, Troubled()))

    assert code == EXIT_FAILED
    assert re.search(
        r"^Troubled\.slow was cancelled: it ran past the 0\.02s ttl of its lock baton\.troubled-slow, as the "
        r"scheduler cancels it$",
        err,
        re.M,
    )
    assert lock.released == ["baton.troubled-slow"]


def test_a_context_that_does_not_start_exits_1_with_its_error_and_runs_nothing() -> None:
    ledger, err = Ledger(), io.StringIO()

    @asynccontextmanager
    async def unreachable() -> AsyncIterator[Beans]:
        raise ConnectionRefusedError("connect call failed ('127.0.0.1', 5432)")
        yield Beans(RecordingLock(), ledger)

    code = command(
        parser().parse_args(["job", "run", "Ledger.hourly"]),
        jobs=lambda: discover([Ledger], notes={}),
        start=unreachable,
        out=io.StringIO(),
        err=err,
    )

    assert code == EXIT_FAILED
    assert ledger.runs == []
    assert err.getvalue() == (
        "Ledger.hourly did not run: ConnectionRefusedError: connect call failed ('127.0.0.1', 5432)\n"
    )


def test_a_run_from_here_records_its_outcome_under_the_jobs_name_as_the_schedulers_runs_do() -> None:
    now = 1_800_001_000.0
    runs = ScheduledJobRuns(BatonMetrics(MetricsRegistry()), lambda: now)
    beans = Beans(RecordingLock(), runs.after_init(Ledger(), "ledger"), runs.after_init(Troubled(), "troubled"))

    assert ran(["job", "run", "Ledger.hourly"], beans)[0] == EXIT_DONE
    assert ran(["job", "run", "Troubled.partial"], beans)[0] == EXIT_FAILED
    assert ran(["job", "run", "Troubled.slow"], beans)[0] == EXIT_FAILED
    held = Beans(RecordingLock(held=True), *beans.instances.values())
    assert ran(["job", "run", "Troubled.broken"], held)[0] == EXIT_LOCKED

    assert BatonMetrics.sample(JOB_LAST_SUCCESS.name, scheduled_job="Ledger.hourly") == now
    assert BatonMetrics.sample(JOB_LAST_FAILURE.name, scheduled_job="Ledger.hourly") is None
    for failed in ("Troubled.partial", "Troubled.slow"):
        assert BatonMetrics.sample(JOB_LAST_FAILURE.name, scheduled_job=failed) == now
        assert BatonMetrics.sample(JOB_LAST_SUCCESS.name, scheduled_job=failed) is None
    assert BatonMetrics.sample(JOB_LAST_FAILURE.name, scheduled_job="Troubled.broken") is None


def test_a_synchronous_job_runs_too() -> None:
    code, out, _ = ran(["job", "run", "Troubled.synchronous"], Beans(RecordingLock(), Troubled()))

    assert code == EXIT_DONE
    assert out.endswith("; it answered 7\n")


# -- the server's context ----------------------------------------------------------------------------------------------


def test_the_scheduler_is_off_while_the_command_starts_the_context_and_back_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PYFLY_SCHEDULING_ENABLED", raising=False)
    config = Config({"pyfly": {"scheduling": {"enabled": True}}})

    with scheduler_off():
        during = config.get("pyfly.scheduling.enabled")

    assert during is False
    assert config.get("pyfly.scheduling.enabled") is True
