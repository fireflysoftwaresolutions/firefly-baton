"""NFR-1's budgets as the release check judges them, and the waivers that let a measured miss ship (R53.5, AC-241).

Each :class:`Budget` is a row of the published budget table (docs/architecture/overview.md, "Performance budgets"):
a path, the statistic its target names and the limit. :func:`judge` reads the statistic off the measured times and
says whether the budget held. A miss blocks the release, naming the budget, unless ``e2e/perf/waivers.json`` holds a
waiver for that budget (its name and its statistic) and the version under test whose profile is a file committed in
``e2e/perf/profiles``: R53.5 lets a path that misses its budget ship only with a profile that shows the cause and
the Product owner's waiver. A waiver is reviewed like any change, in the pull request that adds it.

:class:`Results` keeps every verdict, with its times, in the JSON file ``BATON_PERF_RESULTS`` names, which the release
check uploads as its evidence.
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal

Statistic = Literal["p50", "p95", "p99", "max"]

WAIVERS = Path(__file__).with_name("waivers.json")
PROFILES = "e2e/perf/profiles"
"""The folder of the repository that holds the profiles waivers name, as a waiver names it."""


@dataclass(frozen=True)
class Budget:
    name: str
    statistic: Statistic
    limit_ms: float
    gates: bool = True
    """Whether a miss blocks the release. A budget that does not gate is measured and reported only: ADR 0057's check
    burst on one replica, which the release check's free runner cannot hold."""

    def measure(self, times_ms: Sequence[float]) -> float:
        """The statistic of ``times_ms``: a percentile between the two nearest ranks, or the largest time."""
        if not times_ms:
            raise ValueError(f"{self.name}: nothing was measured")
        ordered = sorted(times_ms)
        if self.statistic == "max":
            return ordered[-1]
        rank = (len(ordered) - 1) * int(self.statistic[1:]) / 100
        low, high = math.floor(rank), math.ceil(rank)
        return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


ONE_PATH_P50 = Budget("Claim check, one path (NFR-1)", "p50", 50)
ONE_PATH_P99 = Budget("Claim check, one path (NFR-1)", "p99", 200)
THOUSAND_PATHS = Budget("Claim check, 1,000 paths (NFR-1)", "p95", 1_000)
TEN_THOUSAND_PATHS = Budget("Claim check, 10,000 paths (NFR-1)", "max", 3_000)
PUSH_BATCH = Budget("pre-push batch of 10,000 paths, server time (NFR-1)", "max", 3_000)
PUSH = Budget("pre-push of 100,000 paths (EC-16)", "max", 15_000)
BURST_ONE_PATH_P50 = Budget("Claim check, one path, in one replica's check burst (ADR 0057)", "p50", 50, gates=False)
BURST_ONE_PATH_P99 = Budget("Claim check, one path, in one replica's check burst (ADR 0057)", "p99", 200, gates=False)


@dataclass(frozen=True)
class Waiver:
    """The Product owner's waiver of one budget for one release, with the profile that shows the miss's cause. The
    budget is its name and its statistic: the one-path check has two budgets of one name, its p50 and its p99."""

    budget: str
    statistic: Statistic
    version: str
    profile: str
    approved_by: str
    reason: str


def load_waivers(path: Path = WAIVERS) -> list[Waiver]:
    document = json.loads(path.read_text(encoding="utf-8"))
    return [Waiver(**entry) for entry in document["waivers"]]


@dataclass(frozen=True)
class Verdict:
    budget: Budget
    measured_ms: float
    count: int
    waiver: Waiver | None = None

    @property
    def within(self) -> bool:
        return self.measured_ms < self.budget.limit_ms

    @property
    def passed(self) -> bool:
        return self.within or self.waiver is not None or not self.budget.gates

    def line(self) -> str:
        """``Claim check, one path (NFR-1): p99 260 ms over 200 measurements, budget 200 ms: missed``."""
        if self.within:
            outcome = "held"
        elif self.waiver:
            outcome = "missed, waived"
        else:
            outcome = "missed" if self.budget.gates else "missed, reported"
        measured = f"{self.budget.statistic} {self.measured_ms:,.0f} ms over {self.count} measurements"
        return f"{self.budget.name}: {measured}, budget {self.budget.limit_ms:,.0f} ms: {outcome}"


def profile_in(root: Path, profile: str) -> bool:
    """Whether ``profile`` names a file of ``root``'s :data:`PROFILES` folder: a relative path without ``..`` that,
    its links followed, ends in that folder. Any other file, however it is named, shows no cause."""
    given = PurePosixPath(profile.replace("\\", "/"))
    if given.is_absolute() or ".." in given.parts:
        return False
    found = (root / given).resolve()
    return found.is_relative_to((root / PROFILES).resolve()) and found.is_file()


def judge(budget: Budget, times_ms: Sequence[float], *, version: str, waivers: Sequence[Waiver], root: Path) -> Verdict:
    """Whether ``times_ms`` meet ``budget``; a miss passes only with a waiver of this budget, by name and statistic,
    for ``version``, whose profile is a file of ``root``'s profiles folder."""
    measured = budget.measure(times_ms)
    if measured < budget.limit_ms:
        return Verdict(budget, measured, len(times_ms))
    waiver = next(
        (
            waiver
            for waiver in waivers
            if (waiver.budget, waiver.statistic, waiver.version) == (budget.name, budget.statistic, version)
            and profile_in(root, waiver.profile)
        ),
        None,
    )
    return Verdict(budget, measured, len(times_ms), waiver)


def blocking(verdict: Verdict) -> str:
    """What the release check says when a budget blocks the release."""
    return (
        f"{verdict.line()}. The release is blocked: attach a profile that shows the cause, and either fix the path or "
        "add the Product owner's waiver for this version to e2e/perf/waivers.json (R53.5)"
    )


@dataclass
class Results:
    """The verdicts of a run, with their times, written to ``path`` after each one."""

    path: Path | None
    version: str
    context: dict[str, Any] = field(default_factory=dict[str, Any])
    """What the measurements ran on: the data set's scale and load time, the load's rate."""
    verdicts: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    lines: list[str] = field(default_factory=list[str])

    def keep(self, verdict: Verdict, times_ms: Sequence[float], **extra: Any) -> None:
        entry = {
            "budget": asdict(verdict.budget),
            "measured_ms": round(verdict.measured_ms, 1),
            "within": verdict.within,
            "passed": verdict.passed,
            "waiver": asdict(verdict.waiver) if verdict.waiver else None,
            "times_ms": [round(time, 1) for time in times_ms],
            **extra,
        }
        self.verdicts.append(entry)
        self.lines.append(verdict.line())
        self.write()

    def problem(self, line: str, *, gates: bool = True, **extra: Any) -> None:
        """Keep what blocks the release beside the budgets: a load that did not hold, checks that failed. A problem of
        a measurement that does not gate is kept as reported, blocking nothing."""
        self.verdicts.append({"problem": line, "passed": not gates, "gates": gates, **extra})
        self.lines.append(line)
        self.write()

    def write(self) -> None:
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            document = {"version": self.version, "context": self.context, "verdicts": self.verdicts}
            self.path.write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8")
