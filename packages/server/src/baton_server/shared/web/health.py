"""Readiness beyond the database (R52.1, R52.2): pyfly's relational module reports PostgreSQL in the readiness group;
this indicator turns readiness ``OUT_OF_SERVICE`` from the first stop signal (``GracefulShutdown`` calls
:meth:`ShutdownReadiness.begin`), or at the latest when the application context starts closing, so a load balancer
stops sending this replica new requests while it drains."""

from __future__ import annotations

from pyfly.actuator import HealthStatus, ProbeGroup
from pyfly.container import component
from pyfly.context import ContextClosedEvent, app_event_listener


@component
class ShutdownReadiness:
    probe_groups = frozenset({ProbeGroup.READINESS})

    def __init__(self) -> None:
        self._closing = False

    def begin(self) -> None:
        """The replica is stopping: readiness fails from now on."""
        self._closing = True

    @app_event_listener
    async def closing(self, event: ContextClosedEvent) -> None:
        self.begin()

    async def health(self) -> HealthStatus:
        if self._closing:
            return HealthStatus("OUT_OF_SERVICE", {"reason": "shutting down"})
        return HealthStatus("UP")
