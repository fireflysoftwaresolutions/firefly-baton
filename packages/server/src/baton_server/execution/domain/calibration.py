"""Estimate calibration (R28.9, R36.3): the median ratio of actual to estimated time of the last 20 finished runs of
the same project and kind of work, and the estimate it suggests for a new one.

A figure built from fewer than 3 people is not shown to others (D21, EC-42): the reader sees it only when every run
counted is their own.
"""

from __future__ import annotations

import statistics
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from pyfly.domain import ValueObject

LAST_RUNS: Final = 20
MINIMUM_PEOPLE: Final = 3
SUPPRESSED: Final = "fewer than 3 people"


@dataclass(frozen=True, slots=True)
class CalibrationSample(ValueObject):
    """One finished run: its estimate, the active minutes it took, and its owner."""

    estimate_minutes: int
    actual_minutes: float
    owner_member_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class Calibration(ValueObject):
    runs_counted: int
    median_ratio: float | None
    suggested_minutes: int | None
    suppressed: str | None


def _half_up(value: float, places: str) -> Decimal:
    return Decimal(str(value)).quantize(Decimal(places), rounding=ROUND_HALF_UP)


def calibrate(
    samples: Sequence[CalibrationSample], *, reader: uuid.UUID | None, estimate_minutes: int | None
) -> Calibration:
    """``samples`` newest first; the ratio is rounded to two decimals, the suggestion to whole minutes."""
    counted = [sample for sample in samples[:LAST_RUNS] if sample.estimate_minutes > 0]
    if not counted:
        return Calibration(0, None, None, None)
    owners = {sample.owner_member_id for sample in counted}
    if len(owners) < MINIMUM_PEOPLE and owners != {reader}:
        return Calibration(len(counted), None, None, SUPPRESSED)
    ratio = float(_half_up(statistics.median(s.actual_minutes / s.estimate_minutes for s in counted), "0.01"))
    suggested = int(_half_up(estimate_minutes * ratio, "1")) if estimate_minutes is not None else None
    return Calibration(len(counted), ratio, suggested, None)
