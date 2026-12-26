"""A replica that is asked to stop (ADR 0037): readiness fails and the live streams end at the first signal; on
SIGTERM the server keeps serving for the drain delay before it stops as Ctrl+C stops it; Ctrl+C, or a second
signal during the drain, stops it at once. Ctrl+Break on Windows stops it as Ctrl+C does, and a second one forces
the stop. A management server that does not take the stop signals in time is warned about. The LISTEN connection's
readiness fails only after 5 seconds down.

The chained handlers are called directly, as the process would call them; only Ctrl+Break is raised as a signal.
"""

import asyncio
import signal
from types import FrameType
from typing import Any

import pytest
import uvicorn
from pyfly.core import Config

from baton_server.integration.live.components import ListenReadiness
from baton_server.shared.observability.worker_health import WorkerHealthFile
from baton_server.shared.web import shutdown as shutdown_module
from baton_server.shared.web.health import ShutdownReadiness
from baton_server.shared.web.shutdown import GracefulShutdown
from packages.server.tests.unit.integration.test_live_stream import Source

APART = {"pyfly": {"server": {"port": 8080}, "management": {"server": {"port": -1}}}}
OWN_PORT = {"pyfly": {"server": {"port": 8080}, "management": {"server": {"port": 9090}}}}
"""The management server on a port of its own, as a deployment runs it: it takes the stop signals for itself."""


class Server:
    """The handler that was there: the server's, which records each stop it is given."""

    def __init__(self) -> None:
        self.stops: list[int] = []
        self.stopped = asyncio.Event()

    def handle_exit(self, number: int, frame: FrameType | None) -> None:
        self.stops.append(number)
        self.stopped.set()


def stopping(delay: float, ports: dict[str, Any] = APART) -> tuple[GracefulShutdown, ShutdownReadiness, list[str]]:
    readiness = ShutdownReadiness()
    shutdown = GracefulShutdown(readiness, Config({**ports, "baton": {"shutdown": {"drain-delay": delay}}}))
    actions: list[str] = []
    shutdown.on_stop(lambda: actions.append("streams ended"))
    shutdown._loop = asyncio.get_running_loop()  # what start() binds, without touching the process
    return shutdown, readiness, actions


async def status(readiness: ShutdownReadiness) -> str:
    return (await readiness.health()).status


async def test_sigterm_fails_readiness_at_once_and_stops_the_server_as_ctrl_c_after_the_drain() -> None:
    """AC-238 (in part: 50 requests in flight): A replica shuts down without breaking requests."""
    shutdown, readiness, actions = stopping(0.2)
    server = Server()
    handler = shutdown._handler(server.handle_exit)  # the handler the chain installs
    handler(signal.SIGTERM, None)
    await asyncio.sleep(0)  # the loop runs what the signal handed it
    assert (await status(readiness), actions, server.stops) == ("OUT_OF_SERVICE", ["streams ended"], [])
    await asyncio.wait_for(server.stopped.wait(), timeout=2)
    assert server.stops == [signal.SIGINT]


async def test_ctrl_c_and_a_second_signal_during_the_drain_stop_the_server_at_once() -> None:
    shutdown, _, actions = stopping(3600)
    ctrl_c, draining = Server(), Server()
    shutdown._handler(ctrl_c.handle_exit)(signal.SIGTERM, None)
    await asyncio.sleep(0)
    shutdown._handler(draining.handle_exit)(signal.SIGINT, None)  # the second signal
    await asyncio.wait_for(draining.stopped.wait(), timeout=1)
    assert (draining.stops, ctrl_c.stops, actions) == ([signal.SIGINT], [], ["streams ended"])

    first, _, _ = stopping(3600)
    server = Server()
    first._handler(server.handle_exit)(signal.SIGINT, None)  # Ctrl+C never drains
    await asyncio.wait_for(server.stopped.wait(), timeout=1)
    assert server.stops == [signal.SIGINT]


class Warnings:
    """Stands for the module's logger: the warnings it was given."""

    def __init__(self) -> None:
        self.events: list[str] = []

    def warning(self, event: str, **fields: Any) -> None:
        self.events.append(event)

    def info(self, event: str, **fields: Any) -> None:
        return None


async def test_a_management_server_that_does_not_take_the_stop_signals_in_time_is_warned_about(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    warned = Warnings()
    monkeypatch.setattr(shutdown_module, "_log", warned)
    monkeypatch.setattr(shutdown_module, "TAKEOVER_SECONDS", 0.05)
    shutdown, _, _ = stopping(5)
    try:
        await shutdown._over_management(signal.getsignal(signal.SIGTERM))  # nothing takes them: the wait runs out
    finally:
        await shutdown.stop()  # the process gets its own handlers back
    assert warned.events == [
        "the management server did not take the stop signals in time; the chain stays over the server's own"
    ]


class Uvicorn(Server):
    """A server that holds the stop signals as Uvicorn 0.58's ``capture_signals`` does: it installs its own handler
    over the one it finds, and once it stops puts back exactly the one it found."""

    def __init__(self) -> None:
        super().__init__()
        self.found: dict[int, Any] = {}

    def capture(self) -> None:
        self.found = {number: signal.signal(number, self.handle_exit) for number in shutdown_module.STOP_SIGNALS}

    def give_back(self) -> None:
        for number, handler in self.found.items():
            signal.signal(number, handler)


async def until(condition: Any) -> None:
    for _ in range(500):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the condition never held")


async def test_the_chain_holds_the_instant_the_management_server_gives_the_signals_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real signal table, as the process runs it: the server holds the signals, the chain starts, the management
    server takes them, the first SIGTERM stops the management server, and as it stops it gives back what it found and
    re-raises the stop. A second SIGTERM right then must reach the chain, never the server's own handler: there it
    would be re-raised once the server stopped and kill the process (exit 143)."""
    warned = Warnings()
    monkeypatch.setattr(shutdown_module, "_log", warned)
    process = {number: signal.getsignal(number) for number in shutdown_module.STOP_SIGNALS}
    server, management = Uvicorn(), Uvicorn()
    shutdown, readiness, actions = stopping(0, OWN_PORT)
    try:
        server.capture()  # the server holds the signals when the application starts
        await shutdown.start()
        await asyncio.sleep(0)  # the application goes on starting
        management.capture()  # pyfly's management server takes them after every @post_construct
        await until(lambda: signal.getsignal(signal.SIGTERM) != management.handle_exit)  # the chain went over it
        signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)  # type: ignore[operator]
        await until(lambda: management.stops == [signal.SIGINT])  # the management server is told to stop

        management.give_back()  # it stopped: the handler it found is back, with no wait in between
        signal.getsignal(signal.SIGINT)(signal.SIGINT, None)  # type: ignore[operator]  # its re-raised stop
        signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)  # type: ignore[operator]  # the second SIGTERM
        await until(lambda: len(server.stops) == 2)
    finally:
        await shutdown.stop()
        for number, handler in process.items():
            signal.signal(number, handler)
    assert (await status(readiness), actions) == ("OUT_OF_SERVICE", ["streams ended"])
    assert server.stops == [signal.SIGINT, signal.SIGINT]  # stopped as Ctrl+C, then forced: never a SIGTERM
    assert warned.events == ["a second stop signal forces the stop"]


async def test_ctrl_break_stops_the_server_as_ctrl_c_and_a_second_one_forces_the_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Uvicorn stops on Ctrl+Break on Windows (``SIGBREAK``), but forces the stop on a second ``SIGINT`` only. Through
    the chain, the first Ctrl+Break fails readiness and ends the live streams before the server stops, without the
    drain a SIGTERM gets, and the second forces the stop. Each Ctrl+Break is raised through the C runtime's signal
    delivery (``signal.raise_signal``), so on the Windows runner a real ``SIGBREAK`` reaches the installed chain;
    outside Windows a stand-in signal plays Ctrl+Break, so the case runs on every platform."""
    ctrl_break = getattr(signal, "SIGBREAK", None)
    if ctrl_break is None:
        ctrl_break = signal.SIGUSR1
        monkeypatch.setattr(shutdown_module, "STOP_SIGNALS", shutdown_module.stop_signals(ctrl_break))
    warned = Warnings()
    monkeypatch.setattr(shutdown_module, "_log", warned)
    server = uvicorn.Server(uvicorn.Config(lambda scope, receive, send: None))  # its handle_exit, as on Windows
    found = signal.signal(ctrl_break, server.handle_exit)  # what Uvicorn's capture_signals installs there
    shutdown, readiness, actions = stopping(3600)  # a drain Ctrl+Break must not wait for
    try:
        await shutdown.start()
        signal.raise_signal(ctrl_break)
        await until(lambda: server.should_exit)
        assert (await status(readiness), actions, server.force_exit) == ("OUT_OF_SERVICE", ["streams ended"], False)

        signal.raise_signal(ctrl_break)  # the second Ctrl+Break
        await until(lambda: server.force_exit)
    finally:
        await shutdown.stop()
        signal.signal(ctrl_break, found)
    assert actions == ["streams ended"]
    assert warned.events == ["a second stop signal forces the stop"]


@pytest.mark.parametrize(("down", "expected"), [(None, "UP"), (4.9, "UP"), (5.1, "DOWN")])
async def test_the_listen_connection_fails_readiness_only_after_five_seconds_down(
    down: float | None, expected: str
) -> None:
    """AC-510 (in part: no two replicas): Readiness fails while PostgreSQL is unreachable."""
    source = Source([])
    source.down = down
    found: Any = await ListenReadiness(
        source, WorkerHealthFile(GracefulShutdown(ShutdownReadiness(), Config({})))
    ).health()
    assert found.status == expected
    assert (found.details.get("down_seconds") if expected == "DOWN" else None) == (5.1 if down == 5.1 else None)
