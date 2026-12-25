"""The baton server as one pyfly application (ADR 0028): component scanning of ``baton_server``, the ASGI app from
pyfly's ``create_app`` and the lifecycle of the application context.

``create_application()`` loads ``pyfly.yaml`` and its profile from the package (``baton_server/resources``), scans
every stereotype of the server (services, CQRS handlers, repositories, controllers, filters, the problem advice),
and serves the controllers on pyfly's filter chain; the actuator answers on its internal port. The OpenAPI document
is ``contracts/openapi.yaml``, not one generated from the controllers. Errors that escape a controller (an unknown
route, a failure outside the chain) answer as the contract's problems too.
"""

from __future__ import annotations

import gc
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

# The server requires Python 3.13, where importlib.metadata and importlib.resources are standard.
# nosemgrep: python.lang.compatibility.python37.python37-compatibility-importlib2
from importlib import metadata, resources
from pathlib import Path

from fastapi import FastAPI
from pyfly.container import bean, configuration
from pyfly.context import ApplicationContext, ApplicationEventPublisher
from pyfly.core import PyFlyApplication, pyfly_application
from pyfly.cqrs import CommandBus, QueryBus
from pyfly.cqrs.command.bus import DefaultCommandBus
from pyfly.cqrs.query.bus import DefaultQueryBus
from pyfly.kernel import MethodNotAllowedException
from pyfly.logging import get_logger
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import Response

from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.facts import FactPublisher
from baton_server.shared.web.problems import problem_response

NAME = "firefly baton"
VERSION = metadata.version("firefly-baton-server")

type Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]

_log = get_logger(__name__)


@pyfly_application(
    name=NAME,
    version=VERSION,
    scan_packages=["baton_server"],
    description="The live ledger for people and their AI agents",
)
class BatonApplication:
    """The application class pyfly reads: its name, version and the packages it scans."""


@configuration
class CompositionRoot:
    """What the contexts depend on through the shared kernel's ports, bound to pyfly's own beans."""

    @bean
    def facts(self, events: ApplicationEventPublisher) -> FactPublisher:
        """In-process facts between contexts go through pyfly's event publisher; listeners without a phase run
        inline, in the publishing transaction."""
        return events


@configuration
class CqrsPorts:
    """pyfly's CQRS auto-configuration registers its buses by their classes only; controllers, MCP tools and the
    hook endpoints take the ports. A configuration of its own, so a slice without the buses can use the
    composition root."""

    @bean
    def command_bus_port(self, bus: DefaultCommandBus) -> CommandBus:
        return bus

    @bean
    def query_bus_port(self, bus: DefaultQueryBus) -> QueryBus:
        return bus


def configuration_path() -> Path:
    """``pyfly.yaml`` packaged with the server; its profiles sit next to it."""
    return Path(str(resources.files("baton_server.resources").joinpath("pyfly.yaml")))


async def _unmatched(request: Request, error: Exception) -> Response:
    if isinstance(error, HTTPException) and error.status_code == 405:
        return problem_response(MethodNotAllowedException("This operation does not accept the method."))
    if isinstance(error, HTTPException) and error.status_code == 404:
        return problem_response(NotFound("operation"))
    return problem_response(error)


def web_application(context: ApplicationContext, lifespan: Lifespan) -> FastAPI:
    """pyfly's FastAPI app on ``context``, with baton's problems for whatever no controller answered. Once the
    context runs, ``/mcp`` is mounted and its transport runs with the application (pyfly mounts no MCP route
    itself)."""
    from baton_server.integration.mcp.server import serve_mcp

    @asynccontextmanager
    async def with_mcp(served: FastAPI) -> AsyncIterator[None]:
        async with lifespan(served), serve_mcp(served, context):
            yield

    app = create_web_app(context, with_mcp)
    app.add_exception_handler(HTTPException, _unmatched)
    app.add_exception_handler(Exception, _unmatched)
    return app


def create_web_app(context: ApplicationContext, lifespan: Lifespan) -> FastAPI:
    from pyfly.web.adapters.fastapi.app import create_app

    app = create_app(
        title=NAME,
        version=VERSION,
        context=context,
        lifespan=lifespan,
        docs_enabled=False,
        actuator_enabled=True,
    )
    # pyfly's tracing filter opens each request's server span: the one baton's log context filter annotates and the
    # log lines name. FastAPI's own telemetry would open a second, sibling server span of every request in the same
    # trace; FastAPI reads its telemetry settings only when the app is built, which pyfly's create_app does without
    # them, so its request spans are switched off here.
    app._telemetry["tracing"] = False
    return app


def create_application(application: PyFlyApplication | None = None) -> FastAPI:
    """The served ASGI app; the context starts and stops with the server's lifespan.

    Once the context has started, the lifespan collects the garbage once and freezes the garbage collector
    (``gc.freeze``): what the server built (modules, beans, routes, mappings, about 479,000 objects) moves to the
    permanent generation, so a full collection no longer walks it (measured: full collections stay under 14 ms, and
    the 1-path check's p99 fell from 106 to 44 ms). The gain is shorter full collections, not memory shared between
    workers: Uvicorn spawns each worker, which builds this app and freezes its own heap. Readiness waits for the
    freeze, which runs before the lifespan yields. A frozen object that becomes garbage later is not collected while
    the server runs: what startup builds lives as long as the server, and the collection before the freeze leaves
    no startup garbage behind, so this holds little. Shutdown thaws the collector, so a process that stops a server
    collects what it built."""
    pyfly = application or PyFlyApplication(BatonApplication, config_path=configuration_path())

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await pyfly.startup()
        try:
            gc.collect()
            gc.freeze()
            _log.info("the garbage collector is frozen", frozen=gc.get_freeze_count())
            yield
        finally:
            gc.unfreeze()
            await pyfly.shutdown()

    return web_application(pyfly.context, lifespan)
