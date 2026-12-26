"""A replica's readiness on its management port (R52.1, R52.2; ADR 0037, health and readiness, graceful shutdown).

``baton-server`` runs as its own process, started the way an operator starts it, on a database of its own in the
integration suite's PostgreSQL 17. A load balancer reads ``/actuator/health/readiness`` to decide where requests go:

- On ``SIGTERM`` readiness fails at once while the replica keeps serving for its drain delay, so the load balancer
  stops sending it requests before it stops accepting them.
- When the live stream's LISTEN connection is lost and cannot come back for more than 5 seconds, readiness fails, and
  it passes again once the connection is back. A connection that comes back at once leaves readiness up. The
  management port's ``baton_live_listen_down_seconds`` says how long it has been down, and 0 once it is back.
- Every ``baton_*`` metric is served at ``/actuator/prometheus``, and a replica with no checkpoint sink (the test
  profile configures none) stays ready: the sink is in readiness's details, never a reason to fail it.

The answers carry their components and details (``show-components`` and ``show-details: always`` for this process
only) so each test can tell the check that failed from the others.
"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pytest

from baton_server.integration.live.components import CHANNELS
from baton_server.shared.observability.metrics import LISTEN_DOWN, METRICS
from packages.server.tests.integration.conftest import BatonDatabase
from packages.server.tests.mcp.support import free_port

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM is a POSIX signal")

STARTUP_SECONDS = 90.0
DRAIN_DELAY_SECONDS = 3
"""The drain delay this replica runs with; production's default is 5 seconds."""
READINESS_FAILS_WITHIN = 1.0
"""ADR 0037: readiness fails from the first second of shutdown."""
LISTEN_GRACE_SECONDS = 5.0
"""ADR 0037: readiness fails while the LISTEN connection is down for more than 5 seconds."""
LISTEN_COMPONENT = "ListenReadiness"
"""The readiness component that reports the replica's LISTEN connection."""
SINK_COMPONENT = "CheckpointSinkReadiness"
"""The readiness component that reports the checkpoint sink."""


@dataclass(frozen=True)
class Replica:
    process: subprocess.Popen[bytes]
    public_url: str
    management_url: str
    database: BatonDatabase
    log: Path

    def readiness(self) -> tuple[int, dict[str, Any]]:
        answer = httpx.get(f"{self.management_url}/actuator/health/readiness", timeout=2)
        return answer.status_code, answer.json()

    def logs(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace")[-3000:]

    def metrics(self) -> str:
        answer = httpx.get(f"{self.management_url}/actuator/prometheus", timeout=2)
        assert answer.status_code == 200, answer.text[:300]
        return answer.text

    def metric(self, name: str) -> float:
        """The value of an unlabelled metric in a scrape of the management port."""
        for line in self.metrics().splitlines():
            if line.startswith(f"{name} "):
                return float(line.split()[1])
        raise AssertionError(f"the scrape has no sample {name}")


def _answers(url: str) -> bool:
    try:
        return httpx.get(url, timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


@pytest.fixture
def replica(database_factory: Callable[..., BatonDatabase], tmp_path: Path) -> Iterator[Replica]:
    """``baton-server`` on free loopback ports, with a database of its own; killed if a test leaves it running."""
    database = database_factory("baton_resilience")
    port, management = free_port(), free_port()
    public_url, management_url = f"http://127.0.0.1:{port}", f"http://127.0.0.1:{management}"
    environment = {key: value for key, value in os.environ.items() if not key.startswith(("PYFLY_", "BATON_"))}
    environment.update(
        {
            "PYFLY_PROFILES_ACTIVE": "test",
            "PYFLY_DATA_RELATIONAL_URL": database.url("baton_app", driver="asyncpg"),
            "PYFLY_SERVER_HOST": "127.0.0.1",
            "PYFLY_SERVER_PORT": str(port),
            "PYFLY_MANAGEMENT_SERVER_PORT": str(management),
            "PYFLY_MANAGEMENT_ENDPOINT_HEALTH_SHOW_COMPONENTS": "always",
            "PYFLY_MANAGEMENT_ENDPOINT_HEALTH_SHOW_DETAILS": "always",
            "PYFLY_BATON_PUBLIC_URL": public_url,
            "PYFLY_BATON_SHUTDOWN_DRAIN_DELAY": str(DRAIN_DELAY_SECONDS),
            "PYTHONUTF8": "1",
        }
    )
    log_path = tmp_path / "baton-server.log"
    log = log_path.open("wb")
    process = subprocess.Popen(
        [sys.executable, "-m", "baton_server.main"], env=environment, stdout=log, stderr=subprocess.STDOUT
    )
    running = Replica(process, public_url, management_url, database, log_path)
    try:
        deadline = time.monotonic() + STARTUP_SECONDS
        while not _answers(f"{management_url}/actuator/health/readiness"):
            if process.poll() is not None or time.monotonic() > deadline:
                log.flush()
                pytest.fail(f"baton-server did not become ready: {running.logs()}")
            time.sleep(0.2)
        yield running
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        log.close()


def test_sigterm_fails_readiness_at_once_and_the_replica_serves_through_the_drain_delay(replica: Replica) -> None:
    status, _ = replica.readiness()
    assert status == 200

    replica.process.send_signal(signal.SIGTERM)
    signalled = time.monotonic()
    seen: list[tuple[float, int, str]] = []
    while time.monotonic() - signalled < READINESS_FAILS_WITHIN:
        try:
            status, body = replica.readiness()
        except httpx.HTTPError as error:
            seen.append((time.monotonic() - signalled, 0, type(error).__name__))
            break
        seen.append((time.monotonic() - signalled, status, str(body.get("status"))))
        if status == 503:
            break
        time.sleep(0.05)
    assert seen, "readiness was not read after SIGTERM"
    assert seen[-1][1:] == (503, "OUT_OF_SERVICE"), (
        f"readiness after SIGTERM, as (seconds, status, answer): {seen}; log: {replica.logs()}"
    )

    # Through the drain delay the process runs and the public port takes every request, not only the first few
    # milliseconds after the signal (a server without the delay stops accepting within about 0.1 s).
    while (into := time.monotonic() - signalled) < DRAIN_DELAY_SECONDS - 1:
        assert replica.process.poll() is None, f"the replica stopped {into:.1f} s into its drain delay"
        assert _answers(f"{replica.public_url}/v1/meta"), (
            f"the public port refused a request {into:.1f} s into the drain"
        )
        time.sleep(0.2)

    try:
        replica.process.wait(timeout=DRAIN_DELAY_SECONDS + 10)
    except subprocess.TimeoutExpired:
        pytest.fail(f"baton-server still ran {DRAIN_DELAY_SECONDS + 10} s after SIGTERM with no request open")
    assert replica.process.returncode == 0, replica.logs()


def _listens_to(query: str) -> str:
    """The channel of a ``LISTEN "channel"`` statement."""
    return query.split(maxsplit=1)[1].strip('"')


async def _listen_backend(connection: asyncpg.Connection, database: str) -> int:
    """The pid of the live stream's LISTEN connection, the one readiness reports: the one backend of the role whose
    last statement is a LISTEN on a live stream channel. The replica's other LISTEN connections (its lesson cache's)
    are not it."""
    deadline = time.monotonic() + 10
    listening: list[tuple[int, str]] = []
    while time.monotonic() < deadline:
        rows = await connection.fetch(
            "SELECT pid, query FROM pg_stat_activity"
            " WHERE datname = $1 AND usename = 'baton_app' AND query ILIKE 'LISTEN %'",
            database,
        )
        listening = [(int(row["pid"]), str(row["query"])) for row in rows]
        live = [pid for pid, query in listening if _listens_to(query) in CHANNELS]
        if len(live) == 1:
            return live[0]
        await asyncio.sleep(0.1)
    pytest.fail(f"the live stream's LISTEN connection did not show as one backend in pg_stat_activity: {listening}")


def _listen_status(replica: Replica) -> tuple[int, str]:
    status, body = replica.readiness()
    component = body.get("components", {}).get(LISTEN_COMPONENT)
    assert component is not None, f"readiness has no {LISTEN_COMPONENT} component: {body}"
    return status, str(component.get("status"))


async def test_readiness_fails_while_the_listen_connection_stays_down_and_passes_once_it_is_back(
    replica: Replica,
) -> None:
    assert _listen_status(replica) == (200, "UP")
    name = replica.database.name
    async with replica.database.connect() as superuser:
        await _listen_backend(superuser, name)
        # New connections to this database are refused from now on (the superuser is exempt): the connections the
        # replica holds keep working, and the LISTEN connection cannot come back.
        open_now = await superuser.fetchval("SELECT count(*) FROM pg_stat_activity WHERE datname = $1", name)
        assert isinstance(open_now, int)
        await superuser.execute(f'ALTER DATABASE "{name}" CONNECTION LIMIT {open_now - 1}')
        try:
            assert await superuser.fetchval("SELECT pg_terminate_backend($1)", await _listen_backend(superuser, name))
            lost = time.monotonic()
            down_after: float | None = None
            status = 0
            while time.monotonic() - lost < LISTEN_GRACE_SECONDS + 5:
                status, listen = _listen_status(replica)
                if listen != "UP":
                    down_after = time.monotonic() - lost
                    break
                await asyncio.sleep(0.2)
            assert down_after is not None, f"readiness kept the LISTEN component UP: {replica.readiness()[1]}"
            assert status == 503
            assert down_after >= LISTEN_GRACE_SECONDS - 1, f"readiness failed {down_after:.1f} s after the loss"
            assert replica.metric(LISTEN_DOWN.name) > LISTEN_GRACE_SECONDS  # what BatonListenConnectionDown reads
        finally:
            await superuser.execute(f'ALTER DATABASE "{name}" CONNECTION LIMIT -1')

    back = time.monotonic()
    while _listen_status(replica) != (200, "UP"):
        if time.monotonic() - back > 10:
            pytest.fail(f"readiness did not pass after the LISTEN connection could come back: {replica.readiness()}")
        await asyncio.sleep(0.2)
    assert replica.metric(LISTEN_DOWN.name) == 0.0


def test_the_management_port_serves_every_baton_metric_and_a_replica_without_a_sink_stays_ready(
    replica: Replica,
) -> None:
    served = replica.metrics()
    assert [definition.name for definition in METRICS if f"# HELP {definition.name} " not in served] == []
    assert replica.metric(LISTEN_DOWN.name) == 0.0
    status, body = replica.readiness()
    sink = body.get("components", {}).get(SINK_COMPONENT)
    assert status == 200, body
    assert sink is not None, f"readiness has no {SINK_COMPONENT} component: {body}"
    assert sink["status"] == "UP"
    assert set(sink["details"]) == {"writable", "unwritten", "failed_writes", "stale_chains"}


async def test_a_listen_connection_that_comes_back_at_once_leaves_readiness_up(replica: Replica) -> None:
    async with replica.database.connect() as superuser:
        first = await _listen_backend(superuser, replica.database.name)
        assert await superuser.fetchval("SELECT pg_terminate_backend($1)", first)
        lost = time.monotonic()
        seen: set[tuple[int, str]] = set()
        # Read often: the connection is back within about 0.1 s, and a check without its grace is DOWN only then.
        while time.monotonic() - lost < LISTEN_GRACE_SECONDS + 1:
            seen.add(_listen_status(replica))
            await asyncio.sleep(0.02)
        assert await _listen_backend(superuser, replica.database.name) != first, "the LISTEN connection did not return"
    assert seen == {(200, "UP")}
