"""No number of a time report depends on time it withholds (D21, C-SN-08, TM-39).

A month's time falls in cells, one per day, item, project and kind of work: the finest parts the groupings of a time
report share. A cell that covers fewer than 3 people and is not the reader's alone may not be shown. Here a month of
random work is read twice by one reader, the second time with every other person's time in such cells changed, and
the total and every group of every grouping must carry the same numbers both times.

That is the sound form of "no difference of two shown numbers of one read equals one person's time in a cell they
alone hold": a number that does not move when that person's time moves cannot be made into it by any sum or
difference of shown numbers, while a literal check of every difference would also flag sums that only happen to be
equal.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass

from hypothesis import given, settings
from hypothesis import strategies as st

from baton_server.ledger.domain.accounting import (
    Figure,
    GroupBy,
    Span,
    calendar_days,
    month_cells,
    time_report,
    zone,
)

PEOPLE = tuple(uuid.UUID(int=100 + n) for n in range(6))
OUTSIDER = uuid.UUID(int=200)
"""A reader who worked on nothing, as a lead reading her team's month."""
ITEMS = ("PAY-1", "PAY-2", "PAY-3")
PROJECTS = ("acme/payments", "acme/research")
KINDS = ("review", "writing")
NOVEMBER = dt.datetime(2026, 11, 2, tzinfo=dt.UTC)
DAYS = calendar_days(NOVEMBER, NOVEMBER + dt.timedelta(days=2), zone("UTC"))


@dataclass(frozen=True)
class Work:
    """One stretch of one person's session: where it counts, when it starts, and two lengths it may have."""

    member: int
    item: int
    project: int
    kind: int
    day: int
    start: int
    minutes: int
    other_minutes: int

    def span(self, session: int, minutes: int) -> Span:
        start = NOVEMBER + dt.timedelta(days=self.day, minutes=self.start)
        return Span(
            uuid.UUID(int=session),
            PEOPLE[self.member],
            start,
            start + dt.timedelta(minutes=minutes),
            uuid.UUID(int=self.item + 1),
            uuid.UUID(int=self.project + 1),
            uuid.UUID(int=self.kind + 1),
        )

    @property
    def cell(self) -> tuple[int, int, int, int]:
        return (self.day, self.item, self.project, self.kind)


work = st.builds(
    Work,
    member=st.integers(0, len(PEOPLE) - 1),
    item=st.integers(0, len(ITEMS) - 1),
    project=st.integers(0, len(PROJECTS) - 1),
    kind=st.integers(0, len(KINDS) - 1),
    day=st.integers(0, 1),
    start=st.integers(0, 600),
    minutes=st.integers(1, 90),
    other_minutes=st.integers(1, 90),
)
LABELS = {
    GroupBy.ITEM: lambda s: ITEMS[s.item_id.int - 1] if s.item_id is not None else "none",
    GroupBy.PROJECT: lambda s: PROJECTS[s.project_id.int - 1] if s.project_id is not None else "none",
    GroupBy.KIND_OF_WORK: lambda s: KINDS[s.step_id.int - 1] if s.step_id is not None else "none",
}


def numbers(spans: list[Span], reader: uuid.UUID) -> list[tuple[str, str, Figure]]:
    total, groups = time_report(month_cells(spans, DAYS, LABELS), reader)
    return [
        ("total", "", total),
        *((by.value, group.key, group.figure) for by, found in groups.items() for group in found),
    ]


@settings(max_examples=400, deadline=None)
@given(st.lists(work, min_size=1, max_size=14), st.sampled_from((*PEOPLE[:2], OUTSIDER)))
def test_others_time_in_a_cell_that_may_not_be_shown_never_moves_a_number(
    stretches: list[Work], reader: uuid.UUID
) -> None:
    people: dict[tuple[int, int, int, int], set[uuid.UUID]] = {}
    for stretch in stretches:
        people.setdefault(stretch.cell, set()).add(PEOPLE[stretch.member])
    hidden = {cell for cell, found in people.items() if len(found) < 3 and not found <= {reader}}
    first = [stretch.span(n, stretch.minutes) for n, stretch in enumerate(stretches)]
    second = [
        stretch.span(n, stretch.other_minutes)
        if stretch.cell in hidden and PEOPLE[stretch.member] != reader
        else stretch.span(n, stretch.minutes)
        for n, stretch in enumerate(stretches)
    ]

    assert numbers(second, reader) == numbers(first, reader)
