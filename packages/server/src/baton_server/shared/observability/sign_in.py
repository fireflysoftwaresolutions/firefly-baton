"""``baton_sign_in_attempts_held``: the login attempts the deployment holds against its cap of 1,000.

Every ``GET /auth/login`` and every anonymous ``GET /auth/broker/authorize`` writes a login attempt that lives 10
minutes, unless its callback takes it first. The trigger ``console_login_attempts_cap`` refuses an attempt past 1,000
of them, and then every console and connector sign-in of the deployment fails until some end (D478). The gauge shows
how close that is.

:class:`SignInAttemptsGauge` counts them every 30 seconds through :class:`LoginAttemptCount`, a single count over the
attempts' age index (``shared.persistence.login_attempts``), never on a request. It runs on every replica, without a
cluster lock, so every replica serves the same deployment-wide count and the alert reads their ``max``. A failed count
sets the gauge to NaN, so the alert never reads a stale value, and the run counts as failed
(``BatonScheduledJobStale``). Each count sets the gauge when it ends, so with several workers a replica serves the
count that ended last on any of them (``livemostrecent``).
"""

from __future__ import annotations

import datetime as dt
import math
from typing import Protocol

from pyfly.container import component
from pyfly.scheduling import scheduled

from baton_server.shared.observability.metrics import BatonMetrics

COUNT_EVERY = dt.timedelta(seconds=30)
"""How often each replica counts the attempts: ten counts in the alert's 5 minutes, one query a replica each time."""


class LoginAttemptCount(Protocol):
    async def held(self) -> int:
        """The login attempts the cap counts now (created in the last 10 minutes), in a read-only unit of its own."""
        ...


@component
class SignInAttemptsGauge:
    def __init__(self, attempts: LoginAttemptCount, metrics: BatonMetrics) -> None:
        self._attempts = attempts
        self._metrics = metrics
        metrics.sign_in_attempts_held(math.nan)

    @scheduled(fixed_delay=COUNT_EVERY)
    async def count(self) -> int:
        """Count the attempts held against the cap; returns the count."""
        try:
            held = await self._attempts.held()
        except Exception:
            self._metrics.sign_in_attempts_held(math.nan)
            raise
        self._metrics.sign_in_attempts_held(float(held))
        return held
