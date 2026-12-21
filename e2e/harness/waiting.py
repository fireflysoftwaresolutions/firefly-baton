"""Waiting for a condition instead of sleeping for a guess."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TypeVar

from e2e.harness.errors import FeatureMissingError

T = TypeVar("T")


class ConditionTimeoutError(AssertionError):
    """The condition never held within its deadline; the message says what was awaited and what was seen last."""


def eventually(probe: Callable[[], T | None], *, timeout: float, what: str, interval: float = 0.05) -> T:
    """Call ``probe`` until it returns something other than ``None`` and return it, or fail after ``timeout`` seconds.

    The deadline is the criterion's own bound (5 seconds for a revocation, the lease end plus 5 seconds for an
    expiry), so a slow product fails the scenario instead of a longer wait hiding it.
    """
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while True:
        try:
            value = probe()
        except FeatureMissingError:
            raise  # a slice that is not built never becomes "slow": the scenario waits for it, visibly
        except Exception as error:  # the probe's own failure is evidence, kept for the message
            last_error = error
            value = None
        if value is not None:
            return value
        if time.monotonic() >= deadline:
            detail = f"; last error: {last_error!r}" if last_error is not None else ""
            raise ConditionTimeoutError(f"{what}: not within {timeout:g} s{detail}")
        time.sleep(interval)
