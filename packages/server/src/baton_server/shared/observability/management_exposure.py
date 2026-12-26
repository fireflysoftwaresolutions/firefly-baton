"""The actuator answers on a port of its own with health, info and Prometheus only, or the prod profile refuses to
start.

``pyfly.yaml`` serves the actuator on its own port (9090) with ``health,info,prometheus`` exposed, health details and
components hidden, and pyfly's admin dashboard off. That port has no sign-in and listens on the server's host
(``0.0.0.0``) unless ``pyfly.management.server.address`` names another, and one environment variable widens it:
``PYFLY_MANAGEMENT_ENDPOINTS_WEB_EXPOSURE_INCLUDE=*`` serves ``/actuator/env`` and ``/actuator/configprops``, and
``PYFLY_ADMIN_ENABLED=true`` the dashboard's environment pages. pyfly hides a value there by its key's name only, so
a value under a key that names no secret (a database URL's query, ``baton.broker.signing-keys``) would show.

One more setting moves the actuator to the public port: pyfly mounts it on the application when
``pyfly.management.server.port`` equals the application's port (``PYFLY_MANAGEMENT_SERVER_PORT=8080``, or
``PYFLY_SERVER_PORT=9090``), and when the value is not a whole number (empty, ``abc``, ``-1.0``), which pyfly reads as
unset. There ``/actuator`` passes baton's sign-in and rate limit filters, which leave it to its own port, so anyone who
reaches the API reads health and every metric. ``-1`` switches the actuator off and is allowed.

:class:`ManagementExposureCheck` reads the settings the context runs with, profile files and environment included,
the way pyfly reads them. In the prod profile a wider setting refuses to start the server, and so ``baton-server job
run``, which starts the same context; the dev and test profiles keep their settings and log a warning that names each
one.
"""

from __future__ import annotations

import os
from typing import Final

from pyfly.actuator.exposure import web_exposure
from pyfly.config.properties.server import resolve_app_port
from pyfly.container import component
from pyfly.context import post_construct
from pyfly.core import Config
from pyfly.logging import get_logger
from pyfly.server.management_server import resolve_management_mode

from baton_server.configuration import BatonProperties

SERVED: Final = frozenset({"health", "info", "prometheus"})
"""The actuator endpoints the prod profile serves."""

EXPOSURE: Final = "pyfly.management.endpoints.web.exposure.include"
SHOW_DETAILS: Final = "pyfly.management.endpoint.health.show-details"
SHOW_COMPONENTS: Final = "pyfly.management.endpoint.health.show-components"
ADMIN: Final = "pyfly.admin.enabled"
PORT: Final = "pyfly.management.server.port"

SETTING: Final = (
    f"{PORT} other than pyfly.server.port (or -1, no actuator), {EXPOSURE} health,info,prometheus, {SHOW_DETAILS} "
    f"never, {SHOW_COMPONENTS} never and {ADMIN} false"
)

SERVED_PORT: Final = "_PYFLY_SERVER_PORT"
"""The port pyfly's launcher serves the application on; pyfly's web adapter compares the management port with it
before ``pyfly.server.port``."""

_HEALTH_DEFAULT: Final = "when-authorized"
"""pyfly's value for a health key that is not set, which shows the details."""

_log = get_logger(__name__)


class WidenedManagementPortError(RuntimeError):
    """The prod profile's actuator would answer on the application's port or show more than health, info and
    Prometheus."""


def environment_variable(key: str) -> str:
    """The environment variable that sets ``key`` (``pyfly.admin.enabled`` from ``PYFLY_ADMIN_ENABLED``)."""
    return "PYFLY_" + key.removeprefix("pyfly.").upper().replace(".", "_").replace("-", "_")


def _named(key: str, value: str) -> str:
    return f"{key} {value} ({environment_variable(key)})"


def application_port(config: Config) -> int:
    """The application's port as pyfly's web adapter reads it to place the actuator: the port the launcher serves on,
    else ``pyfly.server.port``."""
    served = os.environ.get(SERVED_PORT)
    return int(served) if served else resolve_app_port(config)


def widened(config: Config) -> tuple[str, ...]:
    """Each setting under which the actuator answers on the application's port, or shows more than health, info and
    Prometheus without health details, as ``<key> <value> (<environment variable>)``; empty when it shows only those
    on a port of its own or is off. Values are read as pyfly reads them: the port through pyfly's own
    ``resolve_management_mode``, any health value but ``never`` shows, and ``*`` exposes every endpoint."""
    found: list[str] = []
    port = application_port(config)
    mode, _ = resolve_management_mode(config, port)
    if mode == "shared":
        configured = config.get(PORT)
        shown = "unset" if configured is None or str(configured).strip() == "" else str(configured)
        found.append(_named(PORT, f"{shown} puts the actuator on the application's port {port}"))
    include, _ = web_exposure(config)
    beyond = sorted(include - SERVED)
    if beyond:
        found.append(_named(EXPOSURE, "adds " + ",".join(beyond)))
    for key in (SHOW_DETAILS, SHOW_COMPONENTS):
        value = str(config.get(key, _HEALTH_DEFAULT))
        if value.lower() != "never":
            found.append(_named(key, value))
    admin = str(config.get(ADMIN, "false"))
    if admin.lower() in ("true", "1", "yes"):
        found.append(_named(ADMIN, admin.lower()))
    return tuple(found)


@component
class ManagementExposureCheck:
    def __init__(self, properties: BatonProperties, config: Config) -> None:
        self._profile = properties.profile
        self._config = config

    @post_construct
    def check(self) -> None:
        found = widened(self._config)
        if not found:
            return
        if self._profile == "prod":
            raise WidenedManagementPortError(
                f"the actuator has no sign-in and would answer on the application's port or show more than health, "
                f"info and Prometheus: {'; '.join(found)}. On the application's port anyone who reaches the API "
                f"reads it, and pyfly hides configuration values by key name only, so a database URL or a signing key "
                f"could show; the prod profile needs {SETTING}, as pyfly.yaml sets them"
            )
        _log.warning(
            "the actuator answers on the application's port or shows more than health, info and Prometheus, which "
            "the prod profile refuses",
            settings=list(found),
            profile=self._profile,
        )
