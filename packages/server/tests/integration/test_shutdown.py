"""``baton-server`` stops promptly on Ctrl+C while a reader holds the live stream open (``GET /v1/stream``); on
SIGTERM it drains, then stops; and a second Ctrl+C or SIGTERM while a request is still in flight stops it at once.

The server runs as its own process, started the way an operator starts it, on a database of its own in the
integration suite's PostgreSQL 17, so no other test's rows reach its background jobs, with its management server on a
port of its own as a deployment runs it; the Ctrl+C cases also run with the management endpoints on the public port.
A console tab's stream stays open until the server ends it: SIGINT must end every open stream at once, with a
``stream.reload`` event so the tab reconnects elsewhere (ADR 0037), and the process exits within 2 seconds instead of
waiting out the graceful-shutdown timeout. On SIGTERM readiness answers 503 at once while the public port still
serves for the drain delay. Once the server stops taking connections, it gives a request in flight the
graceful-shutdown timeout to finish; a second Ctrl+C or SIGTERM in that time forces the stop: the process exits within
2 seconds, with 0 rather than dying of the signal, and prints no traceback: the request it cut is a disconnect, not a
server error, and the application's lifespan ends without an error. The client holds that request open until the
process has exited, so only the forced stop can end it.

A replica of several workers (ADR 0057: the image runs 4) stops the same way: Uvicorn's supervisor hands each worker
the stop, the port stops taking connections once the workers stop serving, and a second SIGTERM to the supervisor
stops every worker at once, within the same 2 seconds.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from prometheus_client.parser import text_string_to_metric_families

from baton_server.identity.adapters.persistence.identity import SqlTokens
from baton_server.identity.domain.tokens import TokenKind, generate_token, new_token
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import Scope
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.conftest import BatonDatabase, Organization, create_organization
from packages.server.tests.integration.units import in_unit, slice_of
from packages.server.tests.mcp.support import free_port

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="SIGINT is a POSIX signal")

STARTUP_SECONDS = 90.0
EXIT_SECONDS = 2.0
DRAIN_SECONDS = 1.0
"""A short drain for the SIGTERM case (``baton.shutdown.drain-delay``; 5 seconds by default)."""
WORKERS = 2


async def device_token(database: Any, org: Organization, scopes: frozenset[Scope] = frozenset({Scope.READ})) -> str:
    """A real device token of the organization's person, with the read scope a console tab's stream needs."""
    secret = generate_token(TokenKind.DEVICE)
    tokens = SqlTokens()
    token = new_token(
        org_id=org.id,
        token_id=uuid7(),
        secret=secret,
        scopes=scopes,
        now=dt.datetime.now(dt.UTC),  # a device token lives for days: the clocks' skew does not matter here
        subject_member_id=org.member_id,
        device_id=org.device_id,
    )
    async with slice_of(database, SqlTokens, pool_size=2):
        await in_unit(TransactionSettings(org.id, org.member_id, "shutdown-test"), lambda: tokens.add(token))
    return secret.plaintext


@pytest.fixture
def database(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    return database_factory("baton_shutdown")


@dataclass(frozen=True)
class Served:
    process: subprocess.Popen[bytes]
    url: str
    port: int
    management_url: str
    log: Path

    def logs(self) -> str:
        return self.log.read_text(errors="replace")[-3000:]


HANGING_SERVER = '''"""baton-server whose workers hang once they have shut the application down. multiprocessing's spawn
runs this script in every worker too, as __mp_main__: there, after the application's stop actions, a worker writes
hung-<its pid> in BATON_TEST_HOOKS and holds its event loop for good, so only a kill ends it."""
import functools
import os
import sys
import threading
from pathlib import Path

from baton_server import main
from baton_server.shared.web.shutdown import GracefulShutdown

stop = GracefulShutdown.stop


@functools.wraps(stop)
async def stop_then_hang(self):
    await stop(self)
    (Path(os.environ["BATON_TEST_HOOKS"]) / f"hung-{os.getpid()}").touch()
    threading.Event().wait()


GracefulShutdown.stop = stop_then_hang

if __name__ == "__main__":
    sys.exit(main.main())
'''


@contextlib.contextmanager
def started(
    database: BatonDatabase,
    tmp_path: Path,
    *,
    drain_delay: float = 0.0,
    management_apart: bool = True,
    workers: int = 1,
    arguments: Sequence[str] = ("-m", "baton_server.main"),
    extra: Mapping[str, str] | None = None,
) -> Iterator[Served]:
    """``baton-server`` as its own process on free loopback ports, started with ``arguments`` after the interpreter;
    killed if a test leaves it running. With ``management_apart`` false the management server shares the public port,
    so it never takes the stop signals. The process runs in a process group of its own, as a terminal runs a command
    in the foreground, so killing the group at the end stops its workers too."""
    port = free_port()
    management = free_port() if management_apart else port
    url = f"http://127.0.0.1:{port}"
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("PYFLY_", "BATON_")) and key != "PROMETHEUS_MULTIPROC_DIR"
    }
    environment.update(
        {
            "PYFLY_PROFILES_ACTIVE": "test",
            "PYFLY_SERVER_WORKERS": str(workers),
            "PYFLY_DATA_RELATIONAL_URL": database.url("baton_app", driver="asyncpg"),
            "PYFLY_SERVER_HOST": "127.0.0.1",
            "PYFLY_SERVER_PORT": str(port),
            "PYFLY_MANAGEMENT_SERVER_PORT": str(management),
            "PYFLY_BATON_PUBLIC_URL": url,
            "PYFLY_BATON_SHUTDOWN_DRAIN_DELAY": str(drain_delay),
            "PYTHONUTF8": "1",
            **(extra or {}),
        }
    )
    path = tmp_path / "baton-server.log"
    log = path.open("wb")
    process = subprocess.Popen(
        [sys.executable, *arguments],
        env=environment,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    served = Served(process, url, port, f"http://127.0.0.1:{management}", path)
    try:
        deadline = time.monotonic() + STARTUP_SECONDS
        while not _ready(url):
            if process.poll() is not None or time.monotonic() > deadline:
                log.flush()
                pytest.fail(f"baton-server did not start: {served.logs()}")
            time.sleep(0.2)
        yield served
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        log.close()


@pytest.fixture(params=[True, False], ids=["management-apart", "management-shared"])
def server(database: BatonDatabase, tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Served]:
    """Both ways a replica serves its management endpoints: on a port of its own (the management server holds the
    stop signals, and the chain goes over it), or on the public port (only the server's own handler is chained)."""
    with started(database, tmp_path, management_apart=request.param) as served:
        yield served


@pytest.fixture
def draining_server(database: BatonDatabase, tmp_path: Path) -> Iterator[Served]:
    with started(database, tmp_path, drain_delay=DRAIN_SECONDS) as served:
        yield served


@pytest.fixture
def draining_workers(database: BatonDatabase, tmp_path: Path) -> Iterator[Served]:
    """A replica of 2 workers with the short drain, its management server on a port of its own."""
    with started(database, tmp_path, drain_delay=DRAIN_SECONDS, workers=WORKERS) as served:
        yield served


@pytest.fixture
def workers(database: BatonDatabase, tmp_path: Path) -> Iterator[Served]:
    """A replica of 2 workers, its management server on a port of its own."""
    with started(database, tmp_path, workers=WORKERS) as served:
        yield served


def _ready(url: str) -> bool:
    try:
        return httpx.get(f"{url}/v1/meta", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def _status(url: str) -> int | None:
    try:
        return httpx.get(url, timeout=1).status_code
    except httpx.HTTPError:
        return None


def _accepts(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def _until(condition: Callable[[], bool], seconds: float) -> bool:
    """Whether ``condition`` holds within ``seconds``, looked at every 50 ms."""
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def _exits_within(process: subprocess.Popen[bytes], seconds: float) -> bool:
    try:
        process.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        return False
    return True


@contextlib.contextmanager
def held_request(served: Served, token: str) -> Iterator[socket.socket]:
    """A ``POST /v1/items`` whose body never ends, on a connection the client holds open until the block ends: a
    request in flight that only the server can end. The token needs the work scope.

    The block starts once the server holds the request. A stop that came before the server read it would close the
    connection as an idle one, so the request is followed by one on another connection, which the server answers only
    after it read the first."""
    head = (
        "POST /v1/items HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
        f"Authorization: Bearer {token}\r\nIdempotency-Key: shutdown-in-flight\r\nContent-Length: 400\r\n\r\n"
    )
    with socket.create_connection(("127.0.0.1", served.port), timeout=5) as in_flight:
        in_flight.sendall(head.encode() + b'{"type": "task", "title": "Survey the ')  # the rest never comes
        assert _ready(served.url), served.logs()
        in_flight.setblocking(False)
        yield in_flight


def _reply(in_flight: socket.socket) -> str | None:
    """What the server sent on the held request's connection so far (``closed`` when it closed it), or ``None`` while
    the request is still in flight."""
    try:
        received = in_flight.recv(200, socket.MSG_PEEK)
    except BlockingIOError:
        return None
    except OSError as error:
        return f"closed: {error!r}"
    return repr(received) if received else "closed"


async def test_ctrl_c_ends_an_open_live_stream_and_the_server_exits_within_two_seconds(
    database: BatonDatabase, server: Served
) -> None:
    process, url = server.process, server.url
    token = await device_token(database, await create_organization(database))
    async with (
        httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client,
        client.stream("GET", f"{url}/v1/stream", headers={"Authorization": f"Bearer {token}"}) as stream,
    ):
        assert stream.status_code == 200
        frames = stream.aiter_text()
        assert (await anext(frames)).startswith(": keep-alive")  # the stream is open on the server
        process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=EXIT_SECONDS)
        except subprocess.TimeoutExpired:
            pytest.fail(f"baton-server still ran {EXIT_SECONDS:g} s after Ctrl+C with a live stream open")
        # The server ended the stream as a complete answer: a connection cut mid-answer raises here instead.
        rest = "".join([frame async for frame in frames])
    assert rest == "event: io.firefly.baton.stream.reload\ndata: {}\n\n"
    assert process.returncode == 0, server.logs()


async def test_a_second_ctrl_c_while_a_request_is_in_flight_stops_the_server_at_once(
    database: BatonDatabase, server: Served
) -> None:
    token = await device_token(database, await create_organization(database), frozenset({Scope.READ, Scope.WORK}))
    with held_request(server, token) as in_flight:
        server.process.send_signal(signal.SIGINT)
        assert _until(lambda: not _accepts(server.port), 5), server.logs()  # the server stops taking connections
        assert _reply(in_flight) is None, f"the request ended before the second Ctrl+C: {_reply(in_flight)}"
        assert server.process.poll() is None, "the server did not wait for the request in flight"
        server.process.send_signal(signal.SIGINT)

        stopped = _exits_within(server.process, EXIT_SECONDS)  # while the client still holds the request open
    assert stopped, f"baton-server still ran {EXIT_SECONDS:g} s after a second Ctrl+C: {server.logs()}"
    log = server.log.read_text(errors="replace")
    assert "a second stop signal forces the stop" in log
    assert "a forced stop closes the open connections" in log  # the operator sees the request it cut
    assert "Traceback" not in log, server.logs()
    assert "unhandled_error" not in log, server.logs()
    assert server.process.returncode == 0, server.logs()


async def test_sigterm_drains_then_a_second_sigterm_while_a_request_is_in_flight_stops_the_server_at_once(
    database: BatonDatabase, draining_server: Served
) -> None:
    served, readiness = draining_server, f"{draining_server.management_url}/actuator/health/readiness"
    token = await device_token(database, await create_organization(database), frozenset({Scope.READ, Scope.WORK}))
    with held_request(served, token) as in_flight:
        assert _status(readiness) == 200
        served.process.send_signal(signal.SIGTERM)

        assert _until(lambda: _status(readiness) == 503, 2), served.logs()  # readiness fails at once
        assert _ready(served.url), served.logs()  # while the public port still serves
        assert _until(lambda: not _accepts(served.port), DRAIN_SECONDS + 5), served.logs()  # the server stops
        assert _reply(in_flight) is None, f"the request ended before the second signal: {_reply(in_flight)}"
        assert served.process.poll() is None, "the server did not wait for the request in flight"
        served.process.send_signal(signal.SIGTERM)  # during the in-flight grace

        stopped = _exits_within(served.process, EXIT_SECONDS)  # while the client still holds the request open
    assert stopped, f"baton-server still ran {EXIT_SECONDS:g} s after a second SIGTERM: {served.logs()}"
    log = served.log.read_text(errors="replace")
    assert "a second stop signal forces the stop" in log
    assert "a forced stop closes the open connections" in log  # the operator sees the request it cut
    assert "Traceback" not in log, served.logs()
    assert "unhandled_error" not in log, served.logs()
    assert served.process.returncode == 0, served.logs()


def _in_flight(served: Served) -> float:
    """The requests in flight on the replica's public port, over every worker, as one scrape of its management port
    counts them."""
    answer = httpx.get(f"{served.management_url}/actuator/prometheus", timeout=2)
    families = text_string_to_metric_families(answer.text)
    return sum(
        sample.value for family in families for sample in family.samples if sample.name == "server_in_flight_requests"
    )


async def test_with_several_workers_a_second_sigterm_while_a_request_is_in_flight_stops_every_worker_at_once(
    database: BatonDatabase, draining_workers: Served
) -> None:
    served, readiness = draining_workers, f"{draining_workers.management_url}/actuator/health/readiness"
    token = await device_token(database, await create_organization(database), frozenset({Scope.READ, Scope.WORK}))
    with held_request(served, token) as in_flight:
        # The request that follows the held one may go to the other worker: the scrape says when a worker holds it.
        assert _until(lambda: _in_flight(served) >= 1, 5), served.logs()
        served.process.send_signal(signal.SIGTERM)

        assert _until(lambda: _status(readiness) == 503, 2), served.logs()  # every worker fails readiness
        assert _until(lambda: not _accepts(served.port), DRAIN_SECONDS + 5), served.logs()  # the replica stops
        assert _reply(in_flight) is None, f"the request ended before the second signal: {_reply(in_flight)}"
        assert served.process.poll() is None, "the replica did not wait for the request in flight"
        served.process.send_signal(signal.SIGTERM)  # during the in-flight grace

        stopped = _exits_within(served.process, EXIT_SECONDS)  # while the client still holds the request open
    assert stopped, f"baton-server still ran {EXIT_SECONDS:g} s after a second SIGTERM: {served.logs()}"
    log = served.log.read_text(errors="replace")
    assert "a second stop signal forces the stop" in log
    assert "a forced stop closes the open connections" in log  # the worker that held the request cut it
    assert "Traceback" not in log, served.logs()
    assert "unhandled_error" not in log, served.logs()
    assert served.process.returncode == 0, served.logs()


async def test_with_several_workers_ctrl_c_in_a_terminal_lets_a_request_in_flight_finish(
    database: BatonDatabase, workers: Served
) -> None:
    """A terminal's Ctrl+C reaches every process of its foreground group, the supervisor and each worker alike. The
    workers take the stop from the supervisor alone, so one Ctrl+C stops the replica as it stops one server: the port
    stops taking connections, a request in flight keeps its grace, and a second Ctrl+C stops it at once."""
    served = workers
    token = await device_token(database, await create_organization(database), frozenset({Scope.READ, Scope.WORK}))
    with held_request(served, token) as in_flight:
        assert _until(lambda: _in_flight(served) >= 1, 5), served.logs()
        os.killpg(served.process.pid, signal.SIGINT)  # Ctrl+C, as a terminal sends it

        assert _until(lambda: not _accepts(served.port), 5), served.logs()
        # The supervisor tells its workers the stop within half a second; told twice, a worker cuts the request.
        cut = _until(lambda: _reply(in_flight) is not None, 1.0)
        assert not cut, f"one Ctrl+C cut the request in flight: {_reply(in_flight)}; {served.logs()}"
        assert served.process.poll() is None, "the replica did not wait for the request in flight"
        os.killpg(served.process.pid, signal.SIGINT)  # the second Ctrl+C

        stopped = _exits_within(served.process, EXIT_SECONDS)  # while the client still holds the request open
    assert stopped, f"baton-server still ran {EXIT_SECONDS:g} s after a second Ctrl+C: {served.logs()}"
    log = served.log.read_text(errors="replace")
    assert "a forced stop closes the open connections" in log  # the worker that held the request cut it
    assert "Traceback" not in log, served.logs()
    assert served.process.returncode == 0, served.logs()


def test_with_several_workers_a_worker_still_running_after_a_forced_stop_is_killed(
    database: BatonDatabase, tmp_path: Path
) -> None:
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    script = tmp_path / "hanging_server.py"
    script.write_text(HANGING_SERVER, encoding="utf-8")
    environment = {"BATON_TEST_HOOKS": str(hooks)}
    with started(database, tmp_path, workers=WORKERS, arguments=[str(script)], extra=environment) as served:
        served.process.send_signal(signal.SIGTERM)
        assert _until(lambda: len(list(hooks.glob("hung-*"))) == WORKERS, 10), served.logs()
        assert served.process.poll() is None, "the replica did not wait for its hung workers"
        served.process.send_signal(signal.SIGTERM)  # forces the stop, which no hung worker can take

        stopped = _exits_within(served.process, EXIT_SECONDS)
    assert stopped, f"baton-server still ran {EXIT_SECONDS:g} s after a second SIGTERM: {served.logs()}"
    assert "workers still running after a forced stop are killed" in served.logs()
    assert served.process.returncode == 0, served.logs()
