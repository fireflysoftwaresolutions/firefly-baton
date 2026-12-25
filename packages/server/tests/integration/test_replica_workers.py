"""A replica of several Uvicorn workers (ADR 0057: the image runs 4) answers its management port as one replica.

``baton-server`` runs as its own process with ``PYFLY_SERVER_WORKERS=2``, started the way an operator starts it, on a
database of its own in the integration suite's PostgreSQL 17. Each worker is a process of its own that binds the
management port too, and the kernel hands each connection to one of them, so:

- One scrape of ``/actuator/prometheus`` counts every worker: both workers' startups, and every request the replica
  served, whichever worker served it and whichever worker answers the scrape; and each worker reports the 2 workers
  the replica runs, as ``pyfly run`` makes them report it.
- A gauge that a worker computes when it is read, such as how long its LISTEN connection has been down, reaches the
  scrape from every worker, and the replica's value is its worst worker's: one worker without its LISTEN connection
  shows in every scrape, as ``BatonListenConnectionDown`` reads it.
- Each ``baton_*`` gauge is one series per label set, never one per worker process.
- Liveness and readiness answer ``200`` from every worker.
- A worker that dies is replaced, and its gauges leave the scrape while its counts stay.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import asyncpg
import httpx
import pytest
from prometheus_client.parser import text_string_to_metric_families
from prometheus_client.samples import Sample

from baton_server.integration.live.components import CHANNELS
from baton_server.shared.observability.metrics import LISTEN_DOWN, METRICS, REFRESH_SECONDS
from packages.server.tests.integration.conftest import BatonDatabase
from packages.server.tests.mcp.support import free_port

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the test stops the replica's process group")

WORKERS = 2
STARTUP_SECONDS = 90.0
LISTEN_GRACE_SECONDS = 5.0
"""ADR 0037: a LISTEN connection down for more than 5 seconds fails readiness and fires the alert."""
REQUESTS = 40
SCRAPES = 12
"""Scrapes read for a property that must hold whichever worker answers: with 2 workers, a property that held on one
worker only would pass all 12 by chance about once in 4,000 runs, if the kernel spread them evenly."""


@dataclass(frozen=True)
class Replica:
    process: subprocess.Popen[bytes]
    public_url: str
    management_url: str
    database: BatonDatabase
    log: Path

    def logs(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace")[-3000:]

    def scrape(self) -> list[Sample]:
        """Every sample of one scrape of the management port, on a connection of its own."""
        answer = httpx.get(f"{self.management_url}/actuator/prometheus", timeout=5)
        assert answer.status_code == 200, answer.text[:300]
        return [sample for family in text_string_to_metric_families(answer.text) for sample in family.samples]

    def status(self, path: str) -> int:
        return httpx.get(f"{self.management_url}{path}", timeout=5).status_code


def _answers(url: str) -> bool:
    try:
        return httpx.get(url, timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


@pytest.fixture
def replica(database_factory: Callable[..., BatonDatabase], tmp_path: Path) -> Iterator[Replica]:
    """``baton-server`` with 2 workers on free loopback ports and a database of its own. It runs in a process group
    of its own, so the end of the test stops the workers with the supervisor."""
    database = database_factory("baton_workers")
    port, management = free_port(), free_port()
    public_url, management_url = f"http://127.0.0.1:{port}", f"http://127.0.0.1:{management}"
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("PYFLY_", "BATON_")) and key != "PROMETHEUS_MULTIPROC_DIR"
    }
    environment.update(
        {
            "PYFLY_PROFILES_ACTIVE": "test",
            "PYFLY_DATA_RELATIONAL_URL": database.url("baton_app", driver="asyncpg"),
            "PYFLY_SERVER_HOST": "127.0.0.1",
            "PYFLY_SERVER_PORT": str(port),
            "PYFLY_SERVER_WORKERS": str(WORKERS),
            "PYFLY_MANAGEMENT_SERVER_PORT": str(management),
            "PYFLY_BATON_PUBLIC_URL": public_url,
            "PYTHONUTF8": "1",
        }
    )
    log_path = tmp_path / "baton-server.log"
    log = log_path.open("wb")
    process = subprocess.Popen(
        [sys.executable, "-m", "baton_server.main"],
        env=environment,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    running = Replica(process, public_url, management_url, database, log_path)
    try:
        deadline = time.monotonic() + STARTUP_SECONDS
        while not (_answers(f"{management_url}/actuator/health/readiness") and _workers_listening(database) == WORKERS):
            if process.poll() is not None or time.monotonic() > deadline:
                log.flush()
                pytest.fail(f"baton-server did not start {WORKERS} workers: {running.logs()}")
            time.sleep(0.2)
        yield running
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        log.close()


def _started(samples: list[Sample]) -> dict[str, float]:
    """``server_started_total`` by worker process, as one scrape reads it: pyfly counts each worker's startup once."""
    return {sample.labels["worker_pid"]: sample.value for sample in samples if sample.name == "server_started_total"}


def _workers_listening(database: BatonDatabase) -> int:
    """The workers that hold their live stream LISTEN connection, which each opens as it starts."""

    async def count() -> int:
        async with database.connect() as superuser:
            return len(await _live_listeners(superuser, database.name))

    return asyncio.run(count())


def _requests_served(samples: list[Sample], uri: str) -> float:
    """The requests to ``uri`` the scrape counts, over every status and method."""
    return sum(
        sample.value
        for sample in samples
        if sample.name == "http_server_requests_seconds_count" and sample.labels.get("uri") == uri
    )


def test_one_scrape_counts_the_startup_of_every_worker(replica: Replica) -> None:
    for _ in range(SCRAPES):
        started = _started(replica.scrape())
        assert len(started) == WORKERS, f"one scrape counted the startups of {started}; log: {replica.logs()}"
        assert set(started.values()) == {1.0}


def test_every_worker_reports_the_number_of_workers_the_replica_runs(replica: Replica) -> None:
    workers = {
        sample.labels["worker_pid"]: sample.value for sample in replica.scrape() if sample.name == "server_workers"
    }
    assert workers == dict.fromkeys(_started(replica.scrape()), float(WORKERS)), replica.logs()


def test_one_scrape_counts_every_request_the_replica_served(replica: Replica) -> None:
    before = _requests_served(replica.scrape(), "/v1/meta")
    for _ in range(REQUESTS):  # each on a connection of its own, which the kernel hands to either worker
        assert httpx.get(f"{replica.public_url}/v1/meta", timeout=5).status_code == 200
    for _ in range(SCRAPES):
        assert _requests_served(replica.scrape(), "/v1/meta") - before == REQUESTS


def test_each_baton_gauge_is_one_series_per_label_set(replica: Replica) -> None:
    gauges = {definition.name for definition in METRICS if definition.kind == "gauge"}
    served = [sample for sample in replica.scrape() if sample.name in gauges]
    assert {sample.name for sample in served} >= {LISTEN_DOWN.name}
    per_process = [sample for sample in served if "pid" in sample.labels]
    assert per_process == [], "a baton gauge is served once per worker process"
    keys = [(sample.name, tuple(sorted(sample.labels.items()))) for sample in served]
    assert len(keys) == len(set(keys)), "a baton gauge is served twice with the same labels"


def _live_workers(samples: list[Sample]) -> set[str]:
    """The workers whose uptime the scrape serves: pyfly's ``server_uptime_seconds`` is one series a running worker."""
    return {sample.labels["worker_pid"] for sample in samples if sample.name == "server_uptime_seconds"}


def test_a_worker_that_dies_is_replaced_and_leaves_the_scrape_while_its_counts_stay(replica: Replica) -> None:
    started = _started(replica.scrape())
    assert _live_workers(replica.scrape()) == set(started)
    killed, kept = sorted(started)
    os.kill(int(killed), signal.SIGKILL)  # no stop of its own: only the supervisor can say it is gone

    deadline = time.monotonic() + STARTUP_SECONDS
    live: set[str] = {killed}
    while len(live) != WORKERS or killed in live:
        assert time.monotonic() < deadline, f"the scrape serves the workers {live}; log: {replica.logs()}"
        time.sleep(0.2)
        # The kernel resets the connections it had queued for the dead worker's management socket.
        with contextlib.suppress(httpx.TransportError):
            live = _live_workers(replica.scrape())
    assert kept in live
    started_now = _started(replica.scrape())
    assert set(started_now) == set(started) | live  # the dead worker's startup still counts
    assert sum(started_now.values()) == WORKERS + 1


def test_liveness_and_readiness_answer_from_every_worker(replica: Replica) -> None:
    for _ in range(SCRAPES):
        assert replica.status("/actuator/health/liveness") == 200, replica.logs()
        assert replica.status("/actuator/health/readiness") == 200, replica.logs()
        assert replica.status("/actuator/health") == 200, replica.logs()


async def _live_listeners(connection: asyncpg.Connection, database: str) -> list[int]:
    """The backend pids of the live stream LISTEN connections, one a worker; the workers' other LISTEN connections
    (their lesson caches') are not them."""
    rows = await connection.fetch(
        "SELECT pid, query FROM pg_stat_activity"
        " WHERE datname = $1 AND usename = 'baton_app' AND query ILIKE 'LISTEN %'",
        database,
    )
    return [int(row["pid"]) for row in rows if str(row["query"]).split(maxsplit=1)[1].strip('"') in CHANNELS]


def _listen_down(replica: Replica) -> float:
    [value] = [sample.value for sample in replica.scrape() if sample.name == LISTEN_DOWN.name]
    return value


async def test_one_worker_without_its_listen_connection_shows_in_every_scrape(replica: Replica) -> None:
    # A worker writes the value it computes to the scrape's files once a second, so the scrape may read how long its
    # LISTEN connection was down while it started for up to a second more.
    deadline = time.monotonic() + 2 * REFRESH_SECONDS + 1
    while _listen_down(replica) != 0.0:
        assert time.monotonic() < deadline, f"the scrape still reads a LISTEN connection down; log: {replica.logs()}"
        await asyncio.sleep(0.1)
    for _ in range(SCRAPES):
        assert _listen_down(replica) == 0.0
    name = replica.database.name
    async with replica.database.connect() as superuser:
        backends = await _live_listeners(superuser, name)
        assert len(backends) == WORKERS
        # New connections to this database are refused from now on (the superuser is exempt): the connections the
        # workers hold keep working, and the LISTEN connection of the worker that loses it cannot come back.
        open_now = await superuser.fetchval("SELECT count(*) FROM pg_stat_activity WHERE datname = $1", name)
        assert isinstance(open_now, int)
        await superuser.execute(f'ALTER DATABASE "{name}" CONNECTION LIMIT {open_now - 1}')
        try:
            assert await superuser.fetchval("SELECT pg_terminate_backend($1)", backends[0])
            await asyncio.sleep(LISTEN_GRACE_SECONDS + 2)
            seen = [_listen_down(replica) for _ in range(SCRAPES)]
            assert min(seen) > LISTEN_GRACE_SECONDS, f"the scrapes read {seen}; log: {replica.logs()}"
        finally:
            await superuser.execute(f'ALTER DATABASE "{name}" CONNECTION LIMIT -1')
