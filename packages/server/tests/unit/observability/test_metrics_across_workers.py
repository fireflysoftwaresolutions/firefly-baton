"""With several workers, one scrape answers for the replica (prometheus_client's multiprocess mode, ADR 0057).

Two worker processes share a metrics directory, as ``baton-server serve`` sets it up for its workers, and each records
its own values through :class:`BatonMetrics`; pyfly's ``/actuator/prometheus`` endpoint then answers as any worker
would. Counters and histograms add up; each gauge combines by its rule, as one series per label set; a gauge a worker
computes when read reaches the scrape through its refresh; and once a worker stops, its gauges leave the scrape while
its counts stay, so ``rate()`` never reads a reset.

Each worker is a fresh interpreter: prometheus_client picks file-backed values when it is imported, and only with
``PROMETHEUS_MULTIPROC_DIR`` set.
"""

from __future__ import annotations

import asyncio
import glob
import json
import math
import os
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest
from prometheus_client.multiprocess import mark_process_dead
from prometheus_client.parser import text_string_to_metric_families
from prometheus_client.samples import Sample
from pyfly.actuator.endpoints.prometheus_endpoint import PrometheusEndpoint

from baton_server.shared.observability.metrics import (
    BREAKER_OPEN,
    CHECK_DURATION,
    CHECKPOINT_SINK_HEALTHY,
    CHECKPOINT_WRITE_FAILURES,
    EXPIRY_LAG,
    JOB_LAST_SUCCESS,
    JOB_SCHEDULED_SINCE,
    LISTEN_DOWN,
    METRICS,
    MULTIPROCESS_DIRECTORY,
    SIGN_IN_ATTEMPTS_HELD,
    share_across_workers,
)

JOB = "ClaimSweeper.sweep"

WORKER = """
import asyncio, json, sys
from pyfly.observability.metrics import MetricsRegistry
from baton_server.shared.observability.metrics import LISTEN_DOWN, BatonMetrics

values = json.loads(sys.argv[1])
metrics = BatonMetrics(MetricsRegistry())
for _ in range(values["write_failures"]):
    metrics.checkpoint_write_failed()
metrics.breaker_open("identity-provider", values["breaker_open"])
metrics.checkpoint_sink_healthy(values["sink_healthy"])
metrics.job_scheduled("ClaimSweeper.sweep", 1.0, values["scheduled_since"])
metrics.job_succeeded("ClaimSweeper.sweep", values["succeeded_at"])
metrics.job_failed("ClaimSweeper.sweep", values["succeeded_at"] - 10)
metrics.claim_checked("check", 1, values["check_seconds"])
metrics.sign_in_attempts_held(values["held"])
metrics.bind(LISTEN_DOWN, lambda: values["listen_down"])


async def serve_a_moment():
    await metrics.start_refreshing()
    await asyncio.sleep(0.05)
    await metrics.stop_refreshing()


asyncio.run(serve_a_moment())
print(__import__("os").getpid())
"""


@dataclass(frozen=True)
class Workers:
    directory: Path
    first: int
    second: int


BOUND_WORKER = """
import json, sys
from pyfly.observability.metrics import MetricsRegistry
from baton_server.shared.observability.metrics import EXPIRY_LAG, LISTEN_DOWN, BatonMetrics

values = json.loads(sys.argv[1])
metrics = BatonMetrics(MetricsRegistry())


def read(name):
    def value():
        if values[name] is None:
            raise RuntimeError(name)
        return values[name]

    return value


metrics.bind(EXPIRY_LAG, read("expiry_lag"))
metrics.bind(LISTEN_DOWN, read("listen_down"))
metrics.refresh()
print(__import__("os").getpid())
"""
"""A worker whose two computed gauges read ``expiry_lag`` and ``listen_down`` once: NaN for a sweeper before its first
pass, ``None`` for a read that raises."""


def _work(directory: Path, values: dict[str, object], script: str = WORKER) -> int:
    """Run one worker of ``script`` over ``directory`` and return its pid."""
    environment = {key: value for key, value in os.environ.items() if key != MULTIPROCESS_DIRECTORY}
    environment[MULTIPROCESS_DIRECTORY] = str(directory)
    done = subprocess.run(
        [sys.executable, "-c", script, json.dumps(values)], env=environment, capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return int(done.stdout.strip().splitlines()[-1])


@pytest.fixture
def workers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workers:
    directory = tmp_path / "metrics"
    monkeypatch.setenv(MULTIPROCESS_DIRECTORY, str(directory))
    assert share_across_workers(2) == str(directory)
    first = _work(
        directory,
        {
            "write_failures": 2,
            "breaker_open": True,
            "sink_healthy": True,
            "scheduled_since": 100.0,
            "succeeded_at": 500.0,
            "check_seconds": 0.01,
            "held": 5.0,
            "listen_down": 7.5,
        },
    )
    second = _work(  # it runs after the first, so its count of login attempts is the replica's latest
        directory,
        {
            "write_failures": 3,
            "breaker_open": False,
            "sink_healthy": False,
            "scheduled_since": 200.0,
            "succeeded_at": 400.0,
            "check_seconds": 0.3,
            "held": 9.0,
            "listen_down": 0.0,
        },
    )
    return Workers(directory, first, second)


def scrape() -> list[Sample]:
    """One scrape of ``/actuator/prometheus``, as any worker answers it."""
    answer = asyncio.run(PrometheusEndpoint().handle())
    return [sample for family in text_string_to_metric_families(answer["body"]) for sample in family.samples]


def value(samples: list[Sample], name: str, **labels: str) -> float:
    [found] = [sample.value for sample in samples if sample.name == name and sample.labels == labels]
    return found


def test_one_scrape_combines_the_workers_values_by_each_metrics_rule(workers: Workers) -> None:
    samples = scrape()
    assert value(samples, CHECKPOINT_WRITE_FAILURES.name) == 5.0  # 2 + 3
    assert value(samples, f"{CHECK_DURATION.name}_count", operation="check", paths="1") == 2.0
    assert value(samples, BREAKER_OPEN.name, dependency="identity-provider") == 1.0  # open on one worker
    assert value(samples, CHECKPOINT_SINK_HEALTHY.name) == 0.0  # unhealthy on one worker
    assert value(samples, JOB_LAST_SUCCESS.name, scheduled_job=JOB) == 500.0  # the newest success
    assert value(samples, JOB_SCHEDULED_SINCE.name, scheduled_job=JOB) == 100.0  # the first worker to take it up
    assert value(samples, SIGN_IN_ATTEMPTS_HELD.name) == 9.0  # the count that ended last
    assert value(samples, LISTEN_DOWN.name) == 7.5  # computed when read, written by the refresh


def test_each_baton_gauge_is_one_series_per_label_set(workers: Workers) -> None:
    gauges = {definition.name for definition in METRICS if definition.kind == "gauge"}
    served = [sample for sample in scrape() if sample.name in gauges]
    assert {sample.name for sample in served} == gauges
    assert [sample for sample in served if "pid" in sample.labels] == []


def test_a_stopped_workers_gauges_leave_the_scrape_and_its_counts_stay(workers: Workers) -> None:
    mark_process_dead(workers.first, str(workers.directory))
    samples = scrape()
    assert value(samples, LISTEN_DOWN.name) == 0.0
    assert value(samples, BREAKER_OPEN.name, dependency="identity-provider") == 0.0
    assert value(samples, CHECKPOINT_WRITE_FAILURES.name) == 5.0
    assert value(samples, JOB_LAST_SUCCESS.name, scheduled_job=JOB) == 500.0


def test_a_worker_whose_sweeper_has_not_run_hides_no_other_workers_expiry_lag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worker that just started, or replaced one, has an expiry lag of NaN until its sweeper's first pass. The
    replica's lag is the largest of its workers', and prometheus_client's largest keeps a NaN it reads first, so that
    worker's file, read first, would hide another worker's sweeper 9 seconds behind from BatonClaimExpiryLag."""
    directory = tmp_path / "metrics"
    monkeypatch.setenv(MULTIPROCESS_DIRECTORY, str(directory))
    assert share_across_workers(2) == str(directory)
    _work(directory, {"expiry_lag": 9.0, "listen_down": 0.0}, BOUND_WORKER)
    starting = _work(directory, {"expiry_lag": math.nan, "listen_down": 0.0}, BOUND_WORKER)
    files = glob.glob
    monkeypatch.setattr(
        glob, "glob", lambda pattern: sorted(files(pattern), key=lambda f: not f.endswith(f"_{starting}.db"))
    )

    assert value(scrape(), EXPIRY_LAG.name) == 9.0


def test_a_computed_gauge_whose_read_raises_keeps_its_value_and_the_next_is_still_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "metrics"
    monkeypatch.setenv(MULTIPROCESS_DIRECTORY, str(directory))
    assert share_across_workers(2) == str(directory)
    _work(directory, {"expiry_lag": 9.0, "listen_down": None}, BOUND_WORKER)

    samples = scrape()

    assert value(samples, EXPIRY_LAG.name) == 9.0
    assert value(samples, LISTEN_DOWN.name) == 0.0  # as it was, not the lag read before it


def test_a_new_start_begins_with_no_values_of_the_last_one(workers: Workers) -> None:
    assert share_across_workers(2) == str(workers.directory)
    assert list(workers.directory.glob("*.db")) == []
    assert [sample for sample in scrape() if sample.name == CHECKPOINT_WRITE_FAILURES.name] == []


def test_a_single_worker_keeps_the_process_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(MULTIPROCESS_DIRECTORY, raising=False)
    assert share_across_workers(1) is None
    assert MULTIPROCESS_DIRECTORY not in os.environ


LAUNCHER = """
import sys
from baton_server.shared.observability.metrics import share_across_workers

print(share_across_workers(2), flush=True)
sys.stdin.read()
"""


def _launch(temporary: Path) -> tuple[subprocess.Popen[str], Path]:
    """A server's launcher that set up its workers' directory in ``temporary`` and runs until it is killed."""
    environment = {key: value for key, value in os.environ.items() if key != MULTIPROCESS_DIRECTORY}
    environment["TMPDIR"] = str(temporary)
    launcher = subprocess.Popen(
        [sys.executable, "-c", LAUNCHER],
        env=environment,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert launcher.stdout is not None
    return launcher, Path(launcher.stdout.readline().strip())


def test_servers_on_one_host_keep_their_own_directories_and_a_start_removes_a_crashed_ones(tmp_path: Path) -> None:
    first, first_directory = _launch(tmp_path)
    second, second_directory = _launch(tmp_path)
    try:
        assert first_directory != second_directory
        assert first_directory.is_dir(), "the second server's start removed the running first server's directory"
        assert second_directory.is_dir()
        first.kill()  # a crash: nothing of the first server removes its directory
        first.wait()
        third, third_directory = _launch(tmp_path)
        try:
            assert not first_directory.exists()
            assert second_directory.is_dir()
            assert third_directory.is_dir()
        finally:
            third.kill()
            third.wait()
    finally:
        for launcher in (first, second):
            launcher.kill()
            launcher.wait()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX owners and modes")
def test_an_operator_chosen_directory_is_made_owner_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    chosen = tmp_path / "metrics"
    monkeypatch.setenv(MULTIPROCESS_DIRECTORY, str(chosen))
    assert share_across_workers(2) == str(chosen)
    assert stat.S_IMODE(chosen.stat().st_mode) == 0o700


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX owners and modes")
def test_an_operator_chosen_directory_other_users_can_write_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = tmp_path / "metrics"
    shared.mkdir()
    shared.chmod(0o770)  # another member of the group could add files the scrape sums
    monkeypatch.setenv(MULTIPROCESS_DIRECTORY, str(shared))
    with pytest.raises(ValueError, match=r"PROMETHEUS_MULTIPROC_DIR .*metrics is writable by other users"):
        share_across_workers(2)


OPEN_FOLDER_REFUSED = r"PROMETHEUS_MULTIPROC_DIR .*open is writable by other users without the sticky bit"


def _shared_folder(path: Path) -> Path:
    """A folder like ``/tmp``: anyone can add a name to it, and only a name's owner can remove or replace it."""
    path.mkdir()
    path.chmod(0o1777)
    return path


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX owners, modes and links")
def test_an_operator_chosen_link_is_refused_and_the_files_where_it_leads_stay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another local user plants the chosen name in a shared folder as a link to an owner-only directory of the
    server's user: followed, the start would check that directory and delete its ``.db`` files."""
    target = tmp_path / "app-data"
    target.mkdir(mode=0o700)
    (target / "orders.db").write_text("the application's database")
    link = _shared_folder(tmp_path / "shared") / "baton-metrics"
    link.symlink_to(target)
    monkeypatch.setenv(MULTIPROCESS_DIRECTORY, str(link))

    with pytest.raises(ValueError, match=r"PROMETHEUS_MULTIPROC_DIR .*baton-metrics is a symbolic link"):
        share_across_workers(2)

    assert (target / "orders.db").read_text() == "the application's database"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX owners, modes and links")
def test_an_operator_chosen_directory_in_a_folder_others_can_write_is_refused_and_its_files_stay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the sticky bit any user can rename the chosen directory away and put a link of theirs in its place."""
    open_folder = tmp_path / "open"
    open_folder.mkdir()
    open_folder.chmod(0o777)
    chosen = open_folder / "metrics"
    chosen.mkdir(mode=0o700)
    (chosen / "worker_1.db").write_text("counts")
    monkeypatch.setenv(MULTIPROCESS_DIRECTORY, str(chosen))

    with pytest.raises(ValueError, match=OPEN_FOLDER_REFUSED):
        share_across_workers(2)

    assert (chosen / "worker_1.db").read_text() == "counts"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX owners, modes and links")
def test_a_link_on_the_chosen_path_is_checked_where_it_leads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    open_folder = tmp_path / "open"
    open_folder.mkdir()
    open_folder.chmod(0o777)
    (open_folder / "metrics").mkdir(mode=0o700)
    alias = tmp_path / "alias"
    alias.symlink_to(open_folder)
    monkeypatch.setenv(MULTIPROCESS_DIRECTORY, str(alias / "metrics"))

    with pytest.raises(ValueError, match=OPEN_FOLDER_REFUSED):
        share_across_workers(2)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX owners, modes and links")
def test_a_directory_of_this_user_in_a_shared_folder_reached_through_a_link_of_its_own_serves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As ``/tmp/baton-metrics`` on macOS, where ``/tmp`` is root's link to the shared ``/private/tmp``: nobody else can
    replace the link or the directory, so the start empties the directory of the last start's files."""
    shared = _shared_folder(tmp_path / "shared")
    chosen = shared / "metrics"
    chosen.mkdir(mode=0o700)
    (chosen / "worker_1.db").write_text("counts")
    (chosen / "notes.txt").write_text("kept")
    alias = tmp_path / "tmp"
    alias.symlink_to(shared)
    monkeypatch.setenv(MULTIPROCESS_DIRECTORY, str(alias / "metrics"))

    assert share_across_workers(2) == str(alias / "metrics")

    assert sorted(entry.name for entry in chosen.iterdir()) == ["notes.txt"]
