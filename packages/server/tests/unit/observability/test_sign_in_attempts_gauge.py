"""``baton_sign_in_attempts_held`` serves the scheduled count of the login attempts held against the cap: unknown
until a count succeeds, each count as it is read, and unknown again after a count fails, so the alert never reads a
stale value. The count's own query is tested on PostgreSQL 17 in ``tests/integration/test_login_attempts_gauge.py``.

prometheus_client's collectors are process-global, so each test reads the gauge after its own change."""

from __future__ import annotations

import math

import pytest
from pyfly.observability.metrics import MetricsRegistry

from baton_server.shared.observability.metrics import SIGN_IN_ATTEMPTS_HELD, BatonMetrics
from baton_server.shared.observability.sign_in import SignInAttemptsGauge


class Counts:
    """The database's answers to each count, in order: a number of attempts, or the error the count raises."""

    def __init__(self, *answers: int | Exception) -> None:
        self._answers = list(answers)

    async def held(self) -> int:
        answer = self._answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def held() -> float:
    value = BatonMetrics.sample(SIGN_IN_ATTEMPTS_HELD.name)
    assert value is not None
    return value


async def test_the_gauge_serves_each_count_and_nothing_known_before_the_first_or_after_a_failed_one() -> None:
    counts = Counts(812, ConnectionError("the database does not answer"), 3)
    gauge = SignInAttemptsGauge(counts, BatonMetrics(MetricsRegistry()))
    assert math.isnan(held())

    assert await gauge.count() == 812
    assert held() == 812.0

    with pytest.raises(ConnectionError):
        await gauge.count()
    assert math.isnan(held())

    assert await gauge.count() == 3
    assert held() == 3.0
