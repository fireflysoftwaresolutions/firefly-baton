"""Estimate calibration (R28.9, R36.3): the median ratio of actual to estimated time of the last complete block of 20
finished runs of the same project and kind of work, and the estimate it suggests for a new one.

The finished runs are numbered by their close, in fixed blocks: runs 1 to 20, 21 to 40, and so on (OQ-171, as the
estimates report numbers its samples, C-SN-07). Only a complete block shows a number and a complete block never
changes, so a calibration read before and after one more run finishes cannot be subtracted to show that run's time;
the runs of the block being filled count in no number until it completes.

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

BLOCK: Final = 20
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


def runs_after_the_last_block(finished: int) -> int | None:
    """How many of the newest of ``finished`` runs belong to the block being filled, which the calibration leaves out;
    None before the first block completes."""
    return finished % BLOCK if finished >= BLOCK else None


def _half_up(value: float, places: str) -> Decimal:
    return Decimal(str(value)).quantize(Decimal(places), rounding=ROUND_HALF_UP)


def calibrate(
    samples: Sequence[CalibrationSample], *, reader: uuid.UUID | None, estimate_minutes: int | None
) -> Calibration:
    """``samples``: the last complete block of finished runs; fewer than a block counts none. The ratio is rounded to
    two decimals, the suggestion to whole minutes."""
    counted = [sample for sample in samples[:BLOCK] if sample.estimate_minutes > 0]
    if len(counted) < BLOCK:
        return Calibration(0, None, None, None)
    owners = {sample.owner_member_id for sample in counted}
    if len(owners) < MINIMUM_PEOPLE and owners != {reader}:
        return Calibration(len(counted), None, None, SUPPRESSED)
    ratio = float(_half_up(statistics.median(s.actual_minutes / s.estimate_minutes for s in counted), "0.01"))
    suggested = int(_half_up(estimate_minutes * ratio, "1")) if estimate_minutes is not None else None
    return Calibration(len(counted), ratio, suggested, None)
