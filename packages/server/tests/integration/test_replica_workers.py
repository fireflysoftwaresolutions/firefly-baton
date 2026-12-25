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
from packages.server.tests.integration.conftest import BatonDatabase, create_organization
from packages.server.tests.integration.test_shutdown import device_token
from packages.server.tests.mcp.support import free_port

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the test stops the replica's process group")

WORKERS = 2
STARTUP_SECONDS = 90.0
LISTEN_GRACE_SECONDS = 5.0
"""ADR 0037: a LISTEN connection down for more than 5 seconds fails readiness and fires the alert."""
REQUESTS = 20
"""Requests each worker serves while the other is held."""
READ = "/v1/me"
"""A read with a device token, outside every rate limit, so the count never depends on a worker's share of a budget."""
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


HOOKED_SERVER = '''"""baton-server with test hooks. multiprocessing's spawn runs this script in every worker too, as
__mp_main__, so the hooks reach the workers: a worker refuses its LISTEN connections while the hooks directory holds
no-listen-<its pid>, its event loop stops at its next metrics refresh while it holds stuck-<its pid>, and waits at
its next claim sweep while it holds hold-<its pid>, with held-<its pid> written meanwhile; readiness names the worker
that answers it. The supervisor stops an unhealthy worker after BATON_TEST_UNHEALTHY_SECONDS instead
of its 30."""
import functools
import os
import sys
import threading
import time
from pathlib import Path

import asyncpg
from pyfly.actuator import HealthStatus

from baton_server import main
from baton_server.coordination.application.jobs import ClaimSweeper
from baton_server.integration.live import components
from baton_server.shared.observability import metrics
from baton_server.shared.persistence import live_source

hooks = Path(os.environ["BATON_TEST_HOOKS"])


class RefusingAsyncpg:
    def __getattr__(self, name):
        return getattr(asyncpg, name)

    async def connect(self, *arguments, **options):
        if (hooks / f"no-listen-{os.getpid()}").exists():
            raise OSError("the test refuses this worker's LISTEN connection")
        return await asyncpg.connect(*arguments, **options)


refresh = metrics.BatonMetrics.refresh


def refresh_unless_stuck(self):
    if (hooks / f"stuck-{os.getpid()}").exists():
        threading.Event().wait()  # the event loop stops here; the worker's other threads go on
    refresh(self)


readiness = components.ListenReadiness.health


async def readiness_naming_the_worker(self):
    answer = await readiness(self)
    return HealthStatus(answer.status, {**answer.details, "worker": str(os.getpid())})


sweep = ClaimSweeper.sweep


@functools.wraps(sweep)
async def sweep_unless_held(self):
    hold, held = hooks / f"hold-{os.getpid()}", hooks / f"held-{os.getpid()}"
    if hold.exists():
        held.touch()
        while hold.exists():
            time.sleep(0.01)  # the event loop waits here until the test lets it go
        held.unlink()
    return await sweep(self)


ClaimSweeper.sweep = sweep_unless_held
live_source.asyncpg = RefusingAsyncpg()
metrics.BatonMetrics.refresh = refresh_unless_stuck
components.ListenReadiness.health = readiness_naming_the_worker
main.UNHEALTHY_WORKER_SECONDS = float(os.environ["BATON_TEST_UNHEALTHY_SECONDS"])

if __name__ == "__main__":
    sys.exit(main.main())
'''
UNHEALTHY_SECONDS = 10.0
"""The hooked replica's bound on an unhealthy worker: past the 5 seconds after which readiness fails, with time to
probe it."""


@dataclass(frozen=True)
class Hooked:
    replica: Replica
    hooks: Path


@pytest.fixture
def replica(database_factory: Callable[..., BatonDatabase], tmp_path: Path) -> Iterator[Replica]:
    """``baton-server`` with 2 workers on free loopback ports and a database of its own."""
    with _served(database_factory("baton_workers"), tmp_path, ["-m", "baton_server.main"], {}) as running:
        yield running


@pytest.fixture
def hooked(database_factory: Callable[..., BatonDatabase], tmp_path: Path) -> Iterator[Hooked]:
    """The replica of :func:`replica`, started by :data:`HOOKED_SERVER`, its health answered with details."""
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    script = tmp_path / "hooked_server.py"
    script.write_text(HOOKED_SERVER, encoding="utf-8")
    environment = {
        "BATON_TEST_HOOKS": str(hooks),
        "BATON_TEST_UNHEALTHY_SECONDS": str(UNHEALTHY_SECONDS),
        "PYFLY_MANAGEMENT_ENDPOINT_HEALTH_SHOW_DETAILS": "always",
        "PYFLY_MANAGEMENT_ENDPOINT_HEALTH_SHOW_COMPONENTS": "always",
    }
    with _served(database_factory("baton_workers"), tmp_path, [str(script)], environment) as running:
        yield Hooked(running, hooks)


@contextlib.contextmanager
def _served(database: BatonDatabase, tmp_path: Path, arguments: list[str], extra: dict[str, str]) -> Iterator[Replica]:
    """``baton-server`` started with ``arguments`` after the interpreter. It runs in a process group of its own, so
    the end of the test stops the workers with the supervisor."""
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
            **extra,
        }
    )
    log_path = tmp_path / "baton-server.log"
    log = log_path.open("wb")
    process = subprocess.Popen(
        [sys.executable, *arguments],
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


def test_one_scrape_counts_every_request_the_replica_served(hooked: Hooked) -> None:
    # The kernel may hand every connection to one worker, as macOS does to a burst of them. While one worker's event
    # loop is held, the other accepts every connection, so each worker serves REQUESTS of them for sure.
    replica = hooked.replica
    token = asyncio.run(_device_token(replica.database))
    before = _requests_served(replica.scrape(), READ)
    for worker in sorted(_live_workers(replica.scrape())):
        with _held(hooked, worker):
            for _ in range(REQUESTS):  # each on a connection of its own
                answer = httpx.get(
                    f"{replica.public_url}{READ}", headers={"Authorization": f"Bearer {token}"}, timeout=5
                )
                assert answer.status_code == 200, replica.logs()
    for _ in range(SCRAPES):
        assert _requests_served(replica.scrape(), READ) - before == WORKERS * REQUESTS


async def _device_token(database: BatonDatabase) -> str:
    return await device_token(database, await create_organization(database))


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


@contextlib.contextmanager
def _held(hooked: Hooked, worker: str) -> Iterator[None]:
    """``worker``'s event loop held at its next claim sweep, which runs every second, so the replica's other worker
    accepts every new connection; let go at the end."""
    hold, held = hooked.hooks / f"hold-{worker}", hooked.hooks / f"held-{worker}"
    hold.touch()
    try:
        assert _until(held.exists, 5), hooked.replica.logs()
        yield
    finally:
        hold.unlink()
    assert _until(lambda: not held.exists(), 5), hooked.replica.logs()


def _probe(replica: Replica) -> int | None:
    """Readiness as one probe on a connection of its own reads it, or ``None`` when no worker answered."""
    try:
        return replica.status("/actuator/health/readiness")
    except httpx.HTTPError:
        return None


def _answering_worker(replica: Replica) -> str:
    """The worker that answers a readiness probe, as the hooked server names it."""
    answer = httpx.get(f"{replica.management_url}/actuator/health/readiness", timeout=5).json()
    [worker] = {
        component["details"]["worker"]
        for component in answer["components"].values()
        if "worker" in component.get("details", {})
    }
    return str(worker)


def _live_now(replica: Replica) -> set[str]:
    """The workers a scrape serves now; none while the scrape's connection is reset by a worker that went away."""
    try:
        return _live_workers(replica.scrape())
    except httpx.TransportError:
        return set()


def _until(condition: Callable[[], bool], seconds: float) -> bool:
    """Whether ``condition`` holds within ``seconds``, looked at every 100 ms."""
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.1)
    return True


def _terminate_live_listeners(database: BatonDatabase) -> None:
    async def terminate() -> None:
        async with database.connect() as superuser:
            for backend in await _live_listeners(superuser, database.name):
                assert await superuser.fetchval("SELECT pg_terminate_backend($1)", backend)

    asyncio.run(terminate())


def test_a_worker_that_cannot_listen_fails_readiness_from_every_worker_until_the_supervisor_replaces_it(
    hooked: Hooked,
) -> None:
    replica = hooked.replica
    # Where the kernel hands every connection to one worker (macOS), only the other one losing its connection shows
    # whether readiness reads the replica rather than the worker that answers.
    healthy = _answering_worker(replica)
    [sick] = _live_workers(replica.scrape()) - {healthy}
    (hooked.hooks / f"no-listen-{sick}").touch()
    _terminate_live_listeners(replica.database)  # the healthy worker listens again within a second

    assert _until(lambda: _probe(replica) == 503, LISTEN_GRACE_SECONDS + 3), replica.logs()
    probed = [_probe(replica) for _ in range(SCRAPES)]
    assert probed == [503] * SCRAPES, f"readiness answered {probed} while one worker could not listen"

    def replaced() -> bool:
        live = _live_now(replica)
        return sick not in live and healthy in live and len(live) == WORKERS

    assert _until(replaced, UNHEALTHY_SECONDS + STARTUP_SECONDS), replica.logs()
    assert _until(lambda: all(_probe(replica) == 200 for _ in range(SCRAPES)), STARTUP_SECONDS), replica.logs()


def test_a_worker_whose_event_loop_stops_is_replaced(hooked: Hooked) -> None:
    replica = hooked.replica
    stuck, running = sorted(_live_workers(replica.scrape()))
    (hooked.hooks / f"stuck-{stuck}").touch()

    def replaced() -> bool:
        live = _live_now(replica)
        return stuck not in live and running in live and len(live) == WORKERS

    assert _until(replaced, UNHEALTHY_SECONDS + STARTUP_SECONDS), replica.logs()


def test_no_worker_is_replaced_while_none_of_them_can_listen(hooked: Hooked) -> None:
    replica = hooked.replica
    workers = _live_workers(replica.scrape())
    refused = [hooked.hooks / f"no-listen-{pid}" for pid in workers]
    for hook in refused:
        hook.touch()
    _terminate_live_listeners(replica.database)

    # A new worker would fare no better than these: each listens again once the database takes it.
    assert _until(lambda: _probe(replica) == 503, LISTEN_GRACE_SECONDS + 3), replica.logs()
    assert not _until(lambda: _live_now(replica) != workers, UNHEALTHY_SECONDS + 3), replica.logs()
    for hook in refused:
        hook.unlink()
    assert _until(lambda: all(_probe(replica) == 200 for _ in range(SCRAPES)), LISTEN_GRACE_SECONDS), replica.logs()
