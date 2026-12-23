"""``baton_live_listen_down_seconds``: how long this replica's LISTEN connection has been down, 0 while it listens.

The value is read from the live source at each scrape (``LiveSource.down_for``), the same clock the replica's
readiness uses (``ListenReadiness`` fails past 5 seconds). This binding lives apart from ``metrics`` because the live
source's module imports the journal's api, which records against ``metrics``.
"""

from __future__ import annotations

from pyfly.container import component

from baton_server.integration.live.stream import LiveSource
from baton_server.shared.observability.metrics import LISTEN_DOWN, BatonMetrics


@component
class ListenDownGauge:
    def __init__(self, source: LiveSource, metrics: BatonMetrics) -> None:
        self._source = source
        metrics.bind(LISTEN_DOWN, self.value)

    def value(self) -> float:
        return self._source.down_for() or 0.0
