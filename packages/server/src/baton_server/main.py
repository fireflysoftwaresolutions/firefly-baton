"""``baton-server``: serve the API (the default), ``bootstrap`` the organization, or run a scheduled ``job``.

``baton-server`` (or ``baton-server serve``) starts Uvicorn through pyfly's ``launch`` with the ``pyfly.server.*``
properties of the active profile, serving ``baton_server.main:app``, with Uvicorn's own handling of forwarded headers
off (:class:`BatonUvicornServer`) and a forced stop that ends at once (:class:`BatonServer`). ``baton-server
bootstrap --slug acme --name Acme --admin-issuer <issuer> --admin-subject <subject>`` creates the organization, its
default team and the single-use admin binding that the subject's first console sign-in redeems; it refuses when an
organization exists, unless ``--allow-additional`` says this deployment holds more than one. ``baton-server job ls``
lists the scheduled jobs and ``baton-server job run <name>`` runs one once, in the server's configuration, with the
scheduler off (:mod:`baton_server.shared.jobs_command`); ``baton-server erasures reapply <file>`` applies again, after a
restore, the member erasures the restore lost (:mod:`baton_server.privacy.adapters.restore_command`), and ``baton-server
admins add <organization> <member> --reason <why>`` makes another active person an admin first when the only active
admin is one of those members (:mod:`baton_server.identity.adapters.admin_command`); ``baton-server revocations reapply
<file>`` applies again the revocations a restore lost, or ``--all-tokens`` revokes every token when nothing lists them
(:mod:`baton_server.identity.adapters.revocations_command`); ``baton-server data-requests reapply <file>`` creates
again, after the erasures, the open data requests the restore lost
(:mod:`baton_server.privacy.adapters.data_requests_command`).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import signal
import socket
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

import uvicorn
from pyfly.config.properties.server import ServerProperties
from pyfly.core import Config, PyFlyApplication
from pyfly.logging import get_logger
from pyfly.observability.multiprocess import mark_worker_dead
from pyfly.server.adapters.uvicorn.adapter import UvicornServerAdapter
from uvicorn.config import STARTUP_FAILURE
from uvicorn.lifespan.on import LifespanOn
from uvicorn.supervisors.multiprocess import Multiprocess, Process

from baton_server.app import BatonApplication, configuration_path, create_application
from baton_server.identity.adapters import admin_command, revocations_command
from baton_server.privacy.adapters import data_requests_command, restore_command
from baton_server.shared import jobs_command
from baton_server.shared.observability import worker_health
from baton_server.shared.observability.metrics import MULTIPROCESS_DIRECTORY, share_across_workers
from baton_server.shared.web import security
from baton_server.shared.web.security import Limit, refuse_workers_above
from baton_server.shared.web.shutdown import RELAYED_CTRL_C, take_stop_from_supervisor

APP = "baton_server.main:app"
PYFLY_WORKERS: Final = "_PYFLY_WORKERS"
"""Where ``pyfly run`` tells its workers how many they are; the workers inherit it."""

SERVER_TYPES: Final = frozenset({"auto", "uvicorn"})
"""The ``pyfly.server.type`` values baton serves with: Uvicorn, the one server whose forwarded headers it turns off."""

FORCED_STOP_POLL_SECONDS: Final = 0.1
"""How often a stopping server looks for a forced stop: the pace at which Uvicorn looks at its own stop flags."""
FORCED_SHUTDOWN_SECONDS: Final = 1.0
"""How long a forced stop waits for the application's own shutdown, so the process still exits within 2 seconds."""
FORCED_WORKER_SECONDS: Final = 1.5
"""How long a supervisor waits for its workers after it forces their stop before it kills those still running: a
worker ends a forced stop within ``FORCED_SHUTDOWN_SECONDS`` and its polls, and the replica within 2 seconds."""
WORKER_JOIN_POLL_SECONDS: Final = 0.05
"""How often a stopping supervisor looks for a further stop signal while it waits for its workers."""
UNHEALTHY_WORKER_SECONDS: Final = 30.0
"""How long a worker of several may stay unhealthy before its supervisor replaces it: its LISTEN connection down while
another worker of the replica listens, or its event loop not writing its health. Well past the 5 seconds after which
its LISTEN connection fails the replica's readiness, so a connection that comes back by itself, as one does within a
second whenever PostgreSQL takes it, is never cut; and only while another worker listens, so a database that refuses
every worker does not have the supervisor replace them all."""
STOP_SIGNALS: Final = frozenset(
    number for number in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGBREAK", None)) if number is not None
)

_log = get_logger(__name__)


class BatonServer(uvicorn.Server):
    """Uvicorn's server, except that a forced stop closes the connections still open instead of waiting for them.

    On the first Ctrl+C or SIGTERM Uvicorn stops taking connections and gives the requests in flight
    ``pyfly.server.graceful-timeout`` (30 seconds) to finish. A second Ctrl+C sets ``force_exit``: Uvicorn stops
    waiting for its connections and tasks, but Uvicorn 0.58 still awaits each listener's ``wait_closed()``, which from
    Python 3.12 returns only once every connection has closed, so a request held open kept the process running until
    the timeout. Once the stop is forced, this server aborts every connection still open (``abort_clients``, Python
    3.13), so the stop ends at once: each request still in flight receives ``http.disconnect`` and its client a reset
    connection, and a warning counts them.

    On a forced stop Uvicorn skips the application's shutdown, and the lifespan task is left waiting for it until
    ``asyncio.run`` cancels it as the process ends, which Uvicorn logs as an error with a ``KeyboardInterrupt`` and
    ``CancelledError`` traceback. This server sends the application its shutdown instead and waits at most
    ``FORCED_SHUTDOWN_SECONDS`` for it: in time, the lifespan ends as on a graceful stop; past them, a warning says
    so and the shutdown counts as failed, so its cancellation is not logged again.

    Uvicorn forces the stop on a second SIGINT only. :class:`~baton_server.shared.web.shutdown.GracefulShutdown`
    tells it every stop as SIGINT, so a second SIGTERM forces it too, and so do a second Ctrl+C and a second
    Ctrl+Break on Windows.
    """

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        cutting = asyncio.create_task(self._abort_once_forced(), name="baton-forced-stop")
        try:
            await super().shutdown(sockets)
        finally:
            cutting.cancel()
        if self.force_exit:
            await self._end_lifespan()

    async def _end_lifespan(self) -> None:
        """After a forced stop, end the application's lifespan if Uvicorn left it running: its shutdown gets at most
        ``FORCED_SHUTDOWN_SECONDS``."""
        lifespan = self.lifespan
        if not isinstance(lifespan, LifespanOn) or lifespan.shutdown_event.is_set():
            return  # no lifespan, or it has ended already (the stop was forced during the application's shutdown)
        try:
            async with asyncio.timeout(FORCED_SHUTDOWN_SECONDS):
                await lifespan.shutdown()
        except TimeoutError:
            # Uvicorn logs a lifespan that ends in an error unless its shutdown failed, which this one did.
            lifespan.shutdown_failed = True
            _log.warning("a forced stop cuts the application's shutdown short", seconds=FORCED_SHUTDOWN_SECONDS)

    async def _abort_once_forced(self) -> None:
        """While the server stops, abort the open connections whenever the stop is forced."""
        while True:
            if self.force_exit:
                if still_open := len(self.server_state.connections):
                    _log.warning("a forced stop closes the open connections", connections=still_open)
                for server in self.servers:
                    server.abort_clients()
            await asyncio.sleep(FORCED_STOP_POLL_SECONDS)


class BatonWorker(Process):
    """A worker process of :class:`BatonWorkers`: Uvicorn's, serving on :class:`BatonServer`, and taking Ctrl+C from
    its supervisor alone (:func:`~baton_server.shared.web.shutdown.take_stop_from_supervisor`)."""

    def target(self, sockets: list[socket.socket] | None = None) -> None:
        take_stop_from_supervisor()
        super().target(sockets)

    @property
    def server(self) -> uvicorn.Server:
        if self._server is None:
            self._server = BatonServer(config=self.config)
        return self._server


class BatonWorkers(Multiprocess):
    """Uvicorn's supervisor of several workers, as a replica runs it (ADR 0057), stopping as one server stops.

    Uvicorn's supervisor tells every stop to its workers as ``SIGTERM``, then waits for them without listening to
    signals, and keeps the listening socket it bound open until it exits. So a second ``SIGTERM`` or Ctrl+C was lost
    and the workers took their whole graceful-shutdown timeout, and the port kept taking connections that no worker
    would serve. This supervisor:

    - runs every worker it starts, replaces or adds on :class:`BatonServer`, so a worker's forced stop closes its open
      connections at once;
    - tells each worker the stop it was told, Ctrl+C as Ctrl+C (stop at once) and ``SIGTERM`` as ``SIGTERM`` (readiness
      fails, then the drain), and closes its own copy of the listening socket, so the port refuses connections once
      the workers stop serving;
    - forces the workers' stop on a further stop signal while they stop, and kills a worker still running
      ``FORCED_WORKER_SECONDS`` later, so a forced stop ends within 2 seconds, as with one worker;
    - marks a worker that died, or that it retired, as dead for the metrics, so its live gauges leave the scrape, and
      removes its health file, so its health leaves the replica's readiness;
    - replaces a worker that stays unhealthy for ``UNHEALTHY_WORKER_SECONDS``, as its health file says
      (:mod:`~baton_server.shared.observability.worker_health`): one whose LISTEN connection stays down while another
      worker listens is told to stop at once, as Ctrl+C tells it, so its requests in flight finish; one whose event
      loop stopped writing is killed, since it cannot stop. Either way Uvicorn's check of the workers then starts its
      replacement. Uvicorn's own check replaces only a worker that died or whose process stopped answering it, which a
      worker answers from a thread of its own, event loop or not.

    In a terminal, Ctrl+C reaches the workers as well as the supervisor. On POSIX a worker leaves that Ctrl+C to its
    supervisor, which tells it as :data:`~baton_server.shared.web.shutdown.RELAYED_CTRL_C`, so one Ctrl+C stops the
    replica as it stops one server, with its requests in flight, and a second one stops it at once. A worker of several
    stops for ``SIGINT`` only from its supervisor: stop one worker with ``SIGTERM``. On Windows each worker takes the
    console's Ctrl+C itself, and the supervisor's Ctrl+Break as a second stop.
    """

    def __init__(self, config: uvicorn.Config, sockets: list[socket.socket]) -> None:
        super().__init__(config, sockets)
        self._stop_signal: int = signal.SIGTERM
        self._stopping: set[int] = set()
        """The workers told to stop for their LISTEN connection, until they have exited."""
        self._killed: set[int] = set()
        """The workers killed for their silence, until they have exited."""

    def _started(self) -> BatonWorker:
        worker = BatonWorker(self.config, self.sockets)
        worker.start()
        return worker

    def init_processes(self) -> None:
        self.processes.extend(self._started() for _ in range(self.processes_num))

    def keep_subprocess_alive(self) -> None:
        """Uvicorn's: replace a worker that died or stopped answering, unless it never started; then stop the workers
        that stayed unhealthy, which the next pass replaces once they have exited."""
        if self.should_exit.is_set():
            return
        for index, worker in enumerate(self.processes):
            if worker.is_alive(timeout=self.config.timeout_worker_healthcheck):
                continue
            retired = worker.pid in self._stopping or worker.pid in self._killed
            worker.kill()
            worker.join()
            self._dead(worker)
            if worker.exitcode == STARTUP_FAILURE:
                _log.error("a worker failed to start; the server stops", pid=worker.pid)
                self.should_exit.set()
                return
            if self.should_exit.is_set():
                return
            if retired:
                _log.info("an unhealthy worker has stopped; a new one takes its place", pid=worker.pid)
            else:
                _log.info("a worker died; a new one takes its place", pid=worker.pid)
            self.processes[index] = self._started()
        self._stop_unhealthy()

    def _stop_unhealthy(self) -> None:
        """Stop each worker whose health file says it stayed unhealthy for ``UNHEALTHY_WORKER_SECONDS``. A file its
        worker stopped writing says nothing of its LISTEN connection any more, only that its event loop is silent, so a
        worker told to stop that then hangs is killed as well."""
        chosen = os.environ.get(MULTIPROCESS_DIRECTORY)
        if not chosen:
            return
        now = time.monotonic()
        health = {record.pid: record for record in worker_health.read(Path(chosen))}
        running = {
            worker.pid: worker
            for worker in self.processes
            if worker.exitcode is None and worker.pid is not None and worker.pid not in self._killed
        }
        listening = {
            pid
            for pid in running
            if (record := health.get(pid)) and record.fresh(now) and record.listen_down_at(now) is None
        }
        for pid, worker in running.items():
            record = health.get(pid)
            if record is None:  # it has not served yet, or it is stopping
                continue
            silent = now - record.written
            if silent > UNHEALTHY_WORKER_SECONDS:
                _log.warning("a worker's event loop stopped; it is killed and replaced", pid=pid, seconds=round(silent))
                self._killed.add(pid)
                worker.process.kill()
                continue
            down = record.listen_down_at(now) if record.fresh(now) else None
            if pid in self._stopping or down is None or down <= UNHEALTHY_WORKER_SECONDS or not listening - {pid}:
                continue
            _log.warning(
                "a worker's LISTEN connection stayed down while another worker listens; it is replaced",
                pid=pid,
                seconds=round(down, 1),
            )
            self._stopping.add(pid)
            self._tell(worker, signal.SIGINT)

    def restart_all(self) -> None:
        """Uvicorn's on ``SIGHUP``: replace each worker once its replacement serves."""
        for index, old in enumerate(self.processes):
            if self.should_exit.is_set():
                return
            new = self._started()
            if not new.wait_until_ready(self.config.timeout_worker_healthcheck, self.should_exit):
                new.kill()
                new.join()
                self._dead(new)
                if not self.should_exit.is_set():
                    _log.error("a new worker was not ready in time; the restart stops", pid=new.pid, kept=old.pid)
                return
            old.terminate()
            old.join()
            self._dead(old)
            self.processes[index] = new

    def handle_ttin(self) -> None:
        """Uvicorn's on ``SIGTTIN``: one worker more, unless a shared rate budget has fewer tokens than the new count,
        as :func:`serve` refuses such a start (each worker takes at least 1 token). The workers started from now on
        read the new count."""
        try:
            refuse_workers_above(_shared_budgets(), self.processes_num + 1)
        except ValueError as refused:
            _log.warning("SIGTTIN adds no worker", workers=self.processes_num, reason=str(refused))
            return
        self.processes_num += 1
        self._tell_worker_count()
        self.processes.append(self._started())

    def handle_ttou(self) -> None:
        """Uvicorn's on ``SIGTTOU``: one worker fewer, never none. The workers started from now on read the new
        count."""
        if self.processes_num <= 1:
            return
        self.processes_num -= 1
        self._tell_worker_count()
        worker = self.processes.pop()
        worker.terminate()
        worker.join()
        self._dead(worker)

    def handle_int(self) -> None:
        self._stop_signal = signal.SIGINT
        super().handle_int()

    def handle_term(self) -> None:
        self._stop_signal = signal.SIGTERM
        super().handle_term()

    def terminate_all(self) -> None:
        """Close this process's copy of the listening sockets, then tell each worker the stop."""
        for listening in self.sockets:
            listening.close()
        for worker in self.processes:
            self._tell(worker, self._stop_signal)

    def join_all(self) -> None:
        """Wait for the workers; a stop signal meanwhile forces their stop, and a worker still running
        ``FORCED_WORKER_SECONDS`` after that is killed."""
        forced_at: float | None = None
        while running := [worker for worker in self.processes if worker.exitcode is None]:
            running[0].process.join(WORKER_JOIN_POLL_SECONDS)
            told = [number for number in self.signal_queue if number in STOP_SIGNALS]
            self.signal_queue.clear()
            if told and forced_at is None:
                _log.warning("a second stop signal forces the workers' stop", workers=len(running))
                forced_at = time.monotonic()
                for worker in running:
                    self._tell(worker, told[-1])
            elif forced_at is not None and time.monotonic() - forced_at > FORCED_WORKER_SECONDS:
                _log.warning("workers still running after a forced stop are killed", pids=[w.pid for w in running])
                for worker in running:
                    worker.process.kill()
                forced_at = time.monotonic()
        for worker in self.processes:
            self._dead(worker)

    @staticmethod
    def _tell(worker: Process, number: int) -> None:
        """Send a running worker a stop signal: Ctrl+C as ``RELAYED_CTRL_C``, the one Ctrl+C a worker of several takes;
        on Windows, Ctrl+Break, which it raises as ``SIGTERM``."""
        if worker.exitcode is not None or worker.pid is None:
            return
        if os.name == "nt":
            number = signal.CTRL_BREAK_EVENT
        elif number == signal.SIGINT and RELAYED_CTRL_C is not None:
            number = RELAYED_CTRL_C
        with contextlib.suppress(ProcessLookupError):
            os.kill(worker.pid, number)

    def _tell_worker_count(self) -> None:
        """Tell the workers started from now on, added or replacing one, how many workers the replica runs, as
        :func:`serve` tells the first ones: each takes its share of a shared rate budget by it, and pyfly's
        ``server_workers`` gauge reports it. The workers already running keep the count they started with."""
        os.environ[PYFLY_WORKERS] = str(self.processes_num)

    def _dead(self, worker: Process) -> None:
        if worker.pid is None:
            return
        mark_worker_dead(worker.pid)
        self._stopping.discard(worker.pid)
        self._killed.discard(worker.pid)
        if chosen := os.environ.get(MULTIPROCESS_DIRECTORY):
            worker_health.remove(Path(chosen), worker.pid)


class BatonUvicornServer(UvicornServerAdapter):
    """pyfly's Uvicorn adapter with Uvicorn's own handling of forwarded headers off, serving on
    :class:`BatonServer`.

    By default Uvicorn rewrites a request's client address and scheme from ``X-Forwarded-For`` and
    ``X-Forwarded-Proto`` whenever the direct peer is in ``FORWARDED_ALLOW_IPS`` (``127.0.0.1`` and ``::1`` unless
    the environment says otherwise), before baton sees the request. baton decides itself whose forwarded header
    counts, with ``baton.trusted-proxies`` (:func:`baton_server.shared.web.security.client_address`). Under Uvicorn's
    rule any process on a replica's host could name its own address: it would get a new sign-in and device-code
    bucket for every address it names, and it would choose the requester address the device approval page shows.
    With ``proxy_headers`` off Uvicorn never reads those headers, whatever ``FORWARDED_ALLOW_IPS`` says, and a
    request's client is its direct peer.

    pyfly's ``pyfly.server.*`` properties have no key for it; ``launch`` takes the server to serve with. ``serve``,
    ``serve_async`` and ``serve_reload`` all take their Uvicorn settings from ``_build_kwargs``.

    ``serve``, which ``baton-server`` runs, serves on :class:`BatonServer`: in its own process with one worker, as the
    local stack runs it, and in each worker of :class:`BatonWorkers` with more, as the image runs 4 (ADR 0057), so a
    forced stop ends within 2 seconds either way. ``serve_async`` keeps Uvicorn's own server.
    """

    @staticmethod
    def _build_kwargs(host: str, port: int, loop: str, config: Any) -> dict[str, Any]:
        kwargs = UvicornServerAdapter._build_kwargs(host, port, loop, config)
        kwargs["proxy_headers"] = False
        return kwargs

    def serve(self, app: str | Any, config: Any) -> None:
        """Serve as ``uvicorn.run`` serves, on :class:`BatonServer`: in this process with one worker, and under
        :class:`BatonWorkers` with more, which needs ``app`` as an import string, as Uvicorn does."""
        kwargs = self._build_kwargs(config.host, config.port, config.event_loop, config)
        if config.workers > 1:
            if not isinstance(app, str):
                raise ValueError("several workers import the application themselves: give it as an import string")
            settings = uvicorn.Config(app, workers=config.workers, **kwargs)
            with contextlib.suppress(KeyboardInterrupt):
                BatonWorkers(settings, sockets=[settings.bind_socket()]).run()
            return
        settings = uvicorn.Config(app, **kwargs)
        settings.load_app()  # as uvicorn.run does: an application that does not import stops the start here
        server = BatonServer(settings)
        with contextlib.suppress(KeyboardInterrupt):  # the stop signal Uvicorn raises again once it has stopped
            server.run()
        if not server.started:
            sys.exit(STARTUP_FAILURE)


def application_server(properties: ServerProperties) -> BatonUvicornServer:
    """The server ``launch`` serves baton with. Another ``pyfly.server.type`` stops the start, naming the key, rather
    than being ignored."""
    if properties.type not in SERVER_TYPES:
        raise ValueError(f"pyfly.server.type is {properties.type!r}; baton serves on uvicorn")
    return BatonUvicornServer()


def __getattr__(name: str) -> Any:
    """``baton_server.main:app`` is built when the server imports it, not when ``bootstrap`` runs."""
    if name == "app":
        application = create_application()
        globals()["app"] = application
        return application
    raise AttributeError(name)


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="baton-server", description="The firefly baton server.")
    commands = root.add_subparsers(dest="command")
    commands.add_parser("serve", help="serve the API (the default)")
    bootstrap = commands.add_parser("bootstrap", help="create the deployment's organization and its admin binding")
    bootstrap.add_argument("--slug", required=True, help="the organization's slug, as in the console's address")
    bootstrap.add_argument("--name", required=True, help="the organization's display name")
    bootstrap.add_argument("--admin-issuer", required=True, help="the OIDC issuer of the first admin")
    bootstrap.add_argument("--admin-subject", required=True, help="the OIDC subject of the first admin")
    bootstrap.add_argument(
        "--allow-additional", action="store_true", help="create it although an organization exists already"
    )
    jobs_command.add_arguments(
        commands.add_parser("job", help="list the scheduled jobs, or run one once in this server's configuration")
    )
    restore_command.add_arguments(
        commands.add_parser("erasures", help="after a restore, apply again the member erasures the restore lost")
    )
    admin_command.add_arguments(
        commands.add_parser(
            "admins", help="after a restore, make another person an admin of an organization whose only admin is erased"
        )
    )
    revocations_command.add_arguments(
        commands.add_parser("revocations", help="after a restore, apply again the revocations the restore lost")
    )
    data_requests_command.add_arguments(
        commands.add_parser("data-requests", help="after a restore, create again the open data requests it lost")
    )
    return root


def serve() -> int:
    """Serve the API with the active profile's ``pyfly.server.*`` properties. With more than one worker, the metrics
    directory the workers share is made first, as ``pyfly run`` makes it, so one scrape of any worker answers for
    them all (:func:`~baton_server.shared.observability.metrics.share_across_workers`). As ``pyfly run`` does, it
    tells the workers how many they are in ``_PYFLY_WORKERS``, which pyfly's ``server_workers`` gauge and its startup
    log read."""
    from pyfly.server import launch

    config = Config.from_file(configuration_path(), active_profiles=_active_profiles())
    properties = config.bind(ServerProperties)
    refuse_workers_above(_shared_budgets(), properties.workers)
    share_across_workers(properties.workers)
    os.environ[PYFLY_WORKERS] = str(max(1, properties.workers))
    launch(APP, properties, server=application_server(properties))
    return 0


def _shared_budgets() -> dict[str, Limit]:
    """Every rate budget a replica's workers share, by name: the security filter's and the console reports', read from
    their modules so a budget added there counts."""
    from baton_server.integration.console import reports

    return {
        name: value
        for module in (security, reports)
        for name, value in vars(module).items()
        if isinstance(value, Limit) and not value.per_worker
    }


def _active_profiles() -> list[str]:
    import os

    chosen = os.environ.get("PYFLY_PROFILES_ACTIVE", "").strip()
    return [profile.strip() for profile in chosen.split(",") if profile.strip()] or ["prod"]


async def bootstrap(arguments: argparse.Namespace) -> int:
    from baton_server.identity.application.api import BootstrapOrganization, OrganizationBootstrapped

    pyfly = PyFlyApplication(BatonApplication, config_path=configuration_path())
    await pyfly.startup()
    try:
        from pyfly.cqrs import CommandBus

        done = await pyfly.context.get_bean(CommandBus).send(
            BootstrapOrganization(
                slug=arguments.slug,
                name=arguments.name,
                admin_issuer=arguments.admin_issuer,
                admin_subject=arguments.admin_subject,
                allow_additional=arguments.allow_additional,
            )
        )
    finally:
        await pyfly.shutdown()
    assert isinstance(done, OrganizationBootstrapped)  # noqa: S101 - the handler's declared result
    sys.stdout.write(
        f"organization {done.slug} created (id {done.organization_id}); "
        f"sign in to the console as {arguments.admin_subject} at {done.admin_issuer} to become its admin\n"
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parser().parse_args(argv)
    if arguments.command == "bootstrap":
        return asyncio.run(bootstrap(arguments))
    if arguments.command == "job":
        return jobs_command.command(arguments)
    if arguments.command == "erasures":
        return restore_command.command(arguments)
    if arguments.command == "admins":
        return admin_command.command(arguments)
    if arguments.command == "revocations":
        return revocations_command.command(arguments)
    if arguments.command == "data-requests":
        return data_requests_command.command(arguments)
    return serve()


if __name__ == "__main__":
    raise SystemExit(main())
