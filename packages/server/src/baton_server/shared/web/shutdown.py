"""Graceful shutdown (ADR 0037 decision 2): what a replica does when the process is asked to stop.

On ``SIGTERM`` readiness fails at once and every registered stop action runs (the live streams end with a
``stream.reload`` event), while the server keeps serving for the drain delay (``baton.shutdown.drain-delay``, 5 seconds
by default), so the load balancer stops sending requests before the replica stops taking them; then the server stops
as Ctrl+C stops it, and in-flight requests finish within the server's grace. Ctrl+C, or a second signal during the
drain, stops the server at once after the same actions. On Windows, Ctrl+Break (``SIGBREAK``, which Uvicorn also
stops on there) is chained as Ctrl+C is: it never drains, and a second one forces the stop. Windows sends no
``SIGTERM`` from outside the process, so the drain is for POSIX replicas.

The process's stop signals are chained to this component: the chained handler hands the stop to the event loop, and
the handler that was there (the server's own) gets it afterwards. Each handler under the chain is told to stop once,
as Ctrl+C tells it; a signal that comes for a handler already told, or during the drain, forces the stop as a second
Ctrl+C does, with a warning. Two facts of the server shape the chain:

- pyfly's embedded management server takes the stop signals for itself when it starts, after every
  ``@post_construct`` (pyfly v26.11.08 overrides ``install_signal_handlers``, which Uvicorn 0.58 no longer calls; it
  uses ``capture_signals``). Under its handler the first signal would close the management port, and readiness with
  it, at once. The chain goes over the server's own handler at once, and when the management server runs on a port
  of its own, over its handler too once it holds the signals (a warning says so when it does not take them in
  time). As it stops, the management server puts back the handler it found, which is the chain over the server's
  own, and re-raises the stop it was told: the chain tells the server, and a second signal at any moment of the
  in-flight grace still reaches the chain, never the server's own handler.
- A server re-raises the signal it stopped for once it has stopped. A re-raised ``SIGTERM`` would kill the process
  after a clean stop (exit 143); the chain tells every server with ``SIGINT``, which ends in the
  ``KeyboardInterrupt`` that ``uvicorn.run`` absorbs, so a graceful stop exits 0.

A worker of several (``baton_server.main.BatonWorkers``) takes Ctrl+C from its supervisor alone, on POSIX. A terminal's
Ctrl+C reaches every process of its foreground group, the workers as well as the supervisor, which tells each worker
the stop too: told twice, a worker forced its stop and cut its requests in flight. So the supervisor tells a worker
Ctrl+C as :data:`RELAYED_CTRL_C`, which the worker raises as ``SIGINT`` again (:func:`take_stop_from_supervisor`), and
until a worker has begun to stop the chain leaves any other ``SIGINT`` to the supervisor. Once it stops, a ``SIGINT``
reaches the chain as before: the servers' own re-raised stops, and a second Ctrl+C. Windows has no signal to relay it
with, so there each worker takes the console's Ctrl+C as well as its supervisor's Ctrl+Break.
"""

from __future__ import annotations

import asyncio
import contextlib
import signal
import threading
from collections.abc import Callable
from types import FrameType
from typing import Any, Final

from pyfly.container import component
from pyfly.context import post_construct, pre_destroy
from pyfly.core import Config
from pyfly.logging import get_logger
from pyfly.server.management_server import resolve_management_mode

from baton_server.shared.web.health import ShutdownReadiness


def stop_signals(ctrl_break: int | None) -> tuple[int, ...]:
    """The signals the chain takes: Ctrl+C (``SIGINT``) and ``SIGTERM``, and Ctrl+Break where the platform has it."""
    return (signal.SIGINT, signal.SIGTERM) if ctrl_break is None else (signal.SIGINT, signal.SIGTERM, ctrl_break)


STOP_SIGNALS: Final = stop_signals(getattr(signal, "SIGBREAK", None))
"""``SIGBREAK`` exists on Windows only."""
RELAYED_CTRL_C: Final[int | None] = getattr(signal, "SIGUSR2", None)
"""The signal a supervisor of several workers tells a worker Ctrl+C with, on POSIX; none on Windows. Nothing else in a
worker uses it."""
_supervised = False
"""Whether this process is a worker that takes Ctrl+C from its supervisor alone."""
_relayed = False
"""Whether the ``SIGINT`` being handled is the supervisor's Ctrl+C, raised again by :func:`_raise_relayed`."""


def take_stop_from_supervisor() -> None:
    """In a worker of several, before it serves: take Ctrl+C from the supervisor alone, as :data:`RELAYED_CTRL_C`,
    which it raises again as ``SIGINT``. On Windows, nothing changes."""
    global _supervised
    if RELAYED_CTRL_C is None:
        return
    _supervised = True
    signal.signal(RELAYED_CTRL_C, _raise_relayed)


def _raise_relayed(number: int, frame: FrameType | None) -> None:
    global _relayed
    _relayed = True
    signal.raise_signal(signal.SIGINT)


def _taken_from_supervisor() -> bool:
    """Whether the ``SIGINT`` being handled is the supervisor's Ctrl+C; the answer is given once."""
    global _relayed
    relayed, _relayed = _relayed, False
    return relayed


DRAIN_DELAY_KEY: Final = "baton.shutdown.drain-delay"
DRAIN_DELAY_DEFAULT: Final = 5.0
TAKEOVER_SECONDS: Final = 5.0
"""How long the chain waits at startup for the management server to take the stop signals."""
TAKEOVER_POLL_SECONDS: Final = 0.01

type SignalHandler = Callable[[int, FrameType | None], Any]

_log = get_logger(__name__)


def drain_delay(config: Config) -> float:
    """``baton.shutdown.drain-delay`` in seconds: 0 or more (0 stops at once)."""
    value = float(config.get(DRAIN_DELAY_KEY, DRAIN_DELAY_DEFAULT))
    if value < 0:
        raise ValueError(f"{DRAIN_DELAY_KEY} is 0 or more seconds")
    return value


def management_apart(config: Config) -> bool:
    """Whether pyfly runs its management server on a port of its own (``pyfly.management.server.port``)."""
    mode, _ = resolve_management_mode(config, int(config.get("pyfly.server.port", 8080)))
    return mode == "separate"


@component
class GracefulShutdown:
    def __init__(self, readiness: ShutdownReadiness, config: Config) -> None:
        self._readiness = readiness
        self._delay = drain_delay(config)
        self._apart = management_apart(config)
        self._actions: list[Callable[[], object]] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._chained: list[tuple[int, SignalHandler, SignalHandler]] = []
        """Each handler the chain installed, with the one under it, in the order installed."""
        self._takeover: asyncio.Task[None] | None = None
        self._pending: asyncio.TimerHandle | None = None
        self._told: list[SignalHandler] = []
        """The handlers under the chain that were told to stop."""
        self._stopping = False

    def on_stop(self, action: Callable[[], object]) -> None:
        """Run ``action`` on the event loop as soon as the process is asked to stop, after readiness fails; it must
        not block."""
        self._actions.append(action)

    @post_construct
    async def start(self) -> None:
        """Chain the stop signals over the server's own handler at once and, when the management server runs on a
        port of its own, over its handler too once it holds them. Signals are handled on the main thread only."""
        if threading.current_thread() is not threading.main_thread():
            return
        self._loop = asyncio.get_running_loop()
        self._chain()
        if self._apart:
            ours = signal.getsignal(signal.SIGTERM)
            self._takeover = self._loop.create_task(self._over_management(ours), name="baton-stop-signals")

    @pre_destroy
    async def stop(self) -> None:
        if self._takeover is not None:
            self._takeover.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._takeover
            self._takeover = None
        if self._pending is not None:
            self._pending.cancel()
            self._pending = None
        for number, ours, previous in reversed(self._chained):
            if signal.getsignal(number) is ours:  # unless another handler replaced it since
                signal.signal(number, previous)
        self._chained.clear()

    async def _over_management(self, ours: SignalHandler | int | None) -> None:
        """Wait, at most ``TAKEOVER_SECONDS``, for the management server to take the stop signals over ``ours``, then
        chain over its handler. It puts ``ours`` back as it stops, so the chain never lapses."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + TAKEOVER_SECONDS
        # No event marks a new signal handler, so the wait looks, bounded by the deadline.
        while signal.getsignal(signal.SIGTERM) is ours and loop.time() < deadline:  # noqa: ASYNC110
            await asyncio.sleep(TAKEOVER_POLL_SECONDS)
        if signal.getsignal(signal.SIGTERM) is ours:
            _log.warning(
                "the management server did not take the stop signals in time; the chain stays over the server's own",
                seconds=TAKEOVER_SECONDS,
            )
            return
        self._chain()

    def _chain(self) -> None:
        """Chain each stop signal whose handler is a Python callable; an ignored or default signal keeps its own
        meaning."""
        for number in STOP_SIGNALS:
            previous = signal.getsignal(number)
            if callable(previous):
                handler = self._handler(previous)
                signal.signal(number, handler)
                self._chained.append((number, handler, previous))

    def _handler(self, previous: SignalHandler) -> SignalHandler:
        def handler(number: int, frame: FrameType | None) -> None:
            relayed = number == signal.SIGINT and _taken_from_supervisor()
            if number == signal.SIGINT and _supervised and not relayed and not self._stopping:
                return  # a Ctrl+C the supervisor also had: it tells this worker the stop itself
            # A signal handler interrupts whatever the loop runs: the stop is handed to the loop, never run here.
            loop = self._loop
            if loop is None or loop.is_closed():
                previous(number, frame)
                return
            loop.call_soon_threadsafe(self._requested, number, previous)

        return handler

    def _requested(self, number: int, previous: SignalHandler) -> None:
        if not self._stopping:
            self._stopping = True
            self._readiness.begin()
            for action in self._actions:
                try:
                    action()
                except Exception:
                    _log.exception("stop action failed", action=getattr(action, "__qualname__", repr(action)))
            if number == signal.SIGTERM and self._delay > 0 and self._loop is not None:
                _log.info("draining before the stop", seconds=self._delay)
                self._pending = self._loop.call_later(self._delay, self._stop_server, previous)
                return
        elif self._pending is not None or previous in self._told:
            # during the drain, or for a server already told: a second Ctrl+C. Otherwise the stop reaches the next
            # server down the chain (the management server's re-raised stop reaching the server's own handler).
            _log.warning("a second stop signal forces the stop", signal=signal.Signals(number).name)
        self._stop_server(previous)

    def _stop_server(self, previous: SignalHandler) -> None:
        """The server under the chain stops as Ctrl+C stops it; told again, it is forced to exit."""
        if self._pending is not None:
            self._pending.cancel()
            self._pending = None
        self._told.append(previous)
        previous(signal.SIGINT, None)
