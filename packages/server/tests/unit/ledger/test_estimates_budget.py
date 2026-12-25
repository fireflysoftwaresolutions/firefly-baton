"""The estimates read's cost (ADR 0058): deciding whether each row holds whole cells of the time report runs in
Python inside the request's handler, so it must grow with the time read and the rows, never with their product.

A month of 20 people, each with 40 intervals a day on 300 steps of 76 items in 5 kinds of work, is 24,800 intervals;
each day the people work on a third of the steps, so most rows hold whole cells of at least 3 people and the decision
reads every cell they touch.
Deciding each row by reading all of that time again over every day of the month took 28.8 s, past the 200 ms the
claim checks sharing the worker must answer in and near the 30 s ``transaction_timeout``. The read here is the
service's own, over the ledger's in-memory ports; their interval source answers without copying, as the database
does, so the time measured is the service's.
"""

from __future__ import annotations

import datetime as dt
import random
import time
import uuid
from collections.abc import Collection, Mapping, Sequence

import pytest

from baton_server.ledger.application.commands import AccountingEstimates
from baton_server.ledger.application.ports import IntervalQuery, Planned
from baton_server.ledger.domain.accounting import ActiveInterval, WorkContext
from baton_server.ledger.domain.refs import NodeRef, NodeType
from baton_server.portfolio.application.services import ProjectRegistration
from baton_server.shared.kernel.principal import ProjectRole
from baton_server.work.domain.items import Actor, WorkItem
from packages.server.tests.unit.ledger.test_ledger_services import AGENT, ANA, LEA, ORG, TEAM, Harness, principal

DECEMBER = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
FINAL = dt.datetime(2027, 1, 8, tzinfo=dt.UTC)
"""When December's figures can no longer change, so its rows carry numbers."""
BUDGET_SECONDS = 1.0
"""The read answers this month in about 0.2 s on an Apple silicon laptop, half of it the whole-cell decision and the
numbering; 1 s leaves five times that for a slower CI runner, while one more pass over everyone's time for each row
(305 rows by 24,800 intervals) costs more than the whole budget, and deciding every row over every day of all of it
took 28 s."""


class Reads:
    """The interval source's reads, by what they ask for: everyone's time in projects, or the rows' own time."""

    def __init__(self, harness: Harness) -> None:
        self.around: list[frozenset[uuid.UUID]] = []
        self.kinds = 0
        rows, execution = harness.intervals.rows, harness.execution
        kinds_of_work = execution.kinds_of_work

        async def overlapping(
            org_id: uuid.UUID, query: IntervalQuery, start: dt.datetime, end: dt.datetime
        ) -> Sequence[ActiveInterval]:
            if query.step_ids is None and query.item_ids is None and query.project_ids is not None:
                self.around.append(query.project_ids)
            return [
                i
                for i in rows.values()
                if i.start < end
                and i.end > start
                and (query.step_ids is None or i.context.step_id in query.step_ids)
                and (query.item_ids is None or i.context.item_id in query.item_ids)
                and (query.project_ids is None or i.context.project_id in query.project_ids)
            ]

        async def kinds(org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
            self.kinds += 1
            return await kinds_of_work(org_id, step_ids)

        harness.intervals.overlapping = overlapping
        execution.kinds_of_work = kinds


def items(harness: Harness, project: uuid.UUID, count: int, first: int) -> list[uuid.UUID]:
    """``count`` work items of the project, known to the read so each labels its own cells."""
    found: list[uuid.UUID] = []
    for n in range(first, first + count):
        item, _ = WorkItem.create(
            id=uuid.UUID(int=20_000 + n),
            org_id=ORG,
            human_id=f"T-{n:012d}",
            type="task",
            project_id=project,
            initiative_id=None,
            title=f"Desk research {n}",
            actor=Actor(ANA, ProjectRole.MAINTAINER),
            now=harness.clock.current,
        )
        harness.items.rows[item.id] = item
        found.append(item.id)
    return found


def month_of_work(
    harness: Harness, project: uuid.UUID, *, people: int, per_day: int, steps: int, days: int, seed: int
) -> list[Planned]:
    """``people`` each working ``per_day`` 9-minute intervals a day for ``days`` days of December, in one of three
    sessions a day, on random steps of the third of the project's steps that day works on; and one row per step,
    closed at the month's end."""
    rng = random.Random(seed)  # noqa: S311 - seeded test data, not a secret
    first = seed * 1_000
    step_ids = [uuid.UUID(int=10_000 + first + n) for n in range(steps)]
    item_ids = items(harness, project, steps // 4 + 1, first)
    for n, step in enumerate(step_ids):
        harness.execution.kinds[step] = f"kind {n % 5}"
    for day in range(days):
        for m in range(people):
            member = uuid.UUID(int=1 + m)
            start = DECEMBER + dt.timedelta(days=day, hours=8)
            session = uuid.UUID(int=1_000_000 + first + m * 100 + day % 3)
            for _ in range(per_day):
                n = (day % 3) * (steps // 3) + rng.randrange(steps // 3)
                end = start + dt.timedelta(minutes=9)
                context = WorkContext(project, item_ids[n // 4], None, step_ids[n])
                interval = ActiveInterval(uuid.uuid4(), ORG, session, AGENT, member, context, start, end, end)
                harness.intervals.rows[interval.id] = interval
                start += dt.timedelta(minutes=10)
    closed = DECEMBER + dt.timedelta(days=30, hours=23)
    return [
        Planned(
            NodeRef.of(NodeType.STEP, step),
            30,
            f"kind {n % 5}",
            frozenset({step}),
            closed_at=closed,
            project_id=project,
        )
        for n, step in enumerate(step_ids)
    ]


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    built.clock.current = FINAL
    return built


async def test_an_estimates_read_of_twenty_people_and_300_steps_decides_its_rows_within_its_budget(
    harness: Harness,
) -> None:
    """The probe's month: 24,800 intervals of 20 people and 300 step rows, plus each kind of work's row. The read
    answers every row within the budget, and enough of them carry numbers that the whole-cell decision really ran."""
    harness.execution.plans = month_of_work(harness, harness.project, people=20, per_day=40, steps=300, days=31, seed=1)
    Reads(harness)

    started = time.perf_counter()
    read = await harness.accounting.estimates(
        AccountingEstimates(principal(LEA), project_id=harness.project, month="2026-12")
    )
    seconds = time.perf_counter() - started

    numbered = [row for row in read.rows if row.actual_minutes is not None and row.suppressed is None]
    assert (len(read.rows), len(numbered) > 150) == (305, True), len(numbered)
    assert seconds < BUDGET_SECONDS, f"{seconds:.2f} s"


async def test_an_estimates_read_of_two_projects_reads_the_time_around_its_rows_and_its_labels_once(
    harness: Harness,
) -> None:
    """Two projects with rows in the month: everyone's time around the rows and what names their cells are each read
    once for both, never once per project."""
    research = (
        await harness.portfolio.register_project(
            principal(ANA), ProjectRegistration(key="acme/research", name="Research", team_id=TEAM, visibility="team")
        )
    ).project.id
    plans = month_of_work(harness, harness.project, people=4, per_day=3, steps=9, days=2, seed=2)
    plans += month_of_work(harness, research, people=4, per_day=3, steps=9, days=2, seed=3)
    harness.execution.plans = plans
    reads = Reads(harness)

    read = await harness.accounting.estimates(AccountingEstimates(principal(LEA), project_id=None, month="2026-12"))

    assert (len(read.rows), reads.around, reads.kinds) == (18, [frozenset({harness.project, research})], 1)
