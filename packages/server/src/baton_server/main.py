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
import socket
import sys
from collections.abc import Sequence
from typing import Any, Final

import uvicorn
from pyfly.config.properties.server import ServerProperties
from pyfly.core import Config, PyFlyApplication
from pyfly.logging import get_logger
from pyfly.server.adapters.uvicorn.adapter import UvicornServerAdapter
from uvicorn.config import STARTUP_FAILURE
from uvicorn.lifespan.on import LifespanOn

from baton_server.app import BatonApplication, configuration_path, create_application
from baton_server.identity.adapters import admin_command, revocations_command
from baton_server.privacy.adapters import data_requests_command, restore_command
from baton_server.shared import jobs_command
from baton_server.shared.observability.metrics import share_across_workers

APP = "baton_server.main:app"

SERVER_TYPES: Final = frozenset({"auto", "uvicorn"})
"""The ``pyfly.server.type`` values baton serves with: Uvicorn, the one server whose forwarded headers it turns off."""

FORCED_STOP_POLL_SECONDS: Final = 0.1
"""How often a stopping server looks for a forced stop: the pace at which Uvicorn looks at its own stop flags."""
FORCED_SHUTDOWN_SECONDS: Final = 1.0
"""How long a forced stop waits for the application's own shutdown, so the process still exits within 2 seconds."""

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

    ``serve``, which ``baton-server`` runs, serves on :class:`BatonServer` with one worker, the way baton's image and
    the local stack run it. With ``pyfly.server.workers`` above 1, Uvicorn's supervisor runs each worker on Uvicorn's
    own server, so a forced stop still waits for the open connections there. ``serve_async`` also keeps Uvicorn's
    own server.
    """

    @staticmethod
    def _build_kwargs(host: str, port: int, loop: str, config: Any) -> dict[str, Any]:
        kwargs = UvicornServerAdapter._build_kwargs(host, port, loop, config)
        kwargs["proxy_headers"] = False
        return kwargs

    def serve(self, app: str | Any, config: Any) -> None:
        """Serve as ``uvicorn.run`` serves one worker, on :class:`BatonServer`."""
        if config.workers > 1:
            super().serve(app, config)
            return
        settings = uvicorn.Config(app, **self._build_kwargs(config.host, config.port, config.event_loop, config))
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
    them all (:func:`~baton_server.shared.observability.metrics.share_across_workers`)."""
    from pyfly.server import launch

    config = Config.from_file(configuration_path(), active_profiles=_active_profiles())
    properties = config.bind(ServerProperties)
    share_across_workers(properties.workers)
    launch(APP, properties, server=application_server(properties))
    return 0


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
