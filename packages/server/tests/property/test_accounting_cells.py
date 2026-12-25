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

from hypothesis import assume, given, settings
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


@dataclass(frozen=True)
class Scoped:
    """A stretch of a month read through a scope narrower than a cell (a team, a step, a run): its cell (day, item,
    kind of work) and when it starts, whether it lies inside the scope, and who did it and whether it lies inside in
    a second month (``None``: as in the first)."""

    cell: tuple[int, int, int]
    member: int
    start: int
    minutes: int
    inside: bool
    other_member: int | None
    other_inside: bool | None

    def span(self, session: int, member: uuid.UUID) -> Span:
        day, item, kind = self.cell
        start = NOVEMBER + dt.timedelta(days=day, minutes=self.start)
        return Span(
            uuid.UUID(int=session),
            member,
            start,
            start + dt.timedelta(minutes=self.minutes),
            uuid.UUID(int=item + 1),
            uuid.UUID(int=1),
            uuid.UUID(int=kind + 1),
        )


@st.composite
def scoped_months(draw: st.DrawFn) -> list[Scoped]:
    """Up to 16 stretches in up to 3 cells, so several people share a cell."""
    cells = draw(st.lists(st.tuples(st.integers(0, 1), st.integers(0, 1), st.integers(0, 1)), min_size=1, max_size=3))
    stretch = st.builds(
        Scoped,
        cell=st.sampled_from(cells),
        member=st.integers(0, len(PEOPLE) - 1),
        start=st.integers(0, 600),
        minutes=st.integers(1, 90),
        inside=st.booleans(),
        other_member=st.none() | st.integers(0, len(PEOPLE) - 1),
        other_inside=st.none() | st.booleans(),
    )
    return draw(st.lists(stretch, min_size=1, max_size=16))


def scoped_numbers(month: list[tuple[Span, bool]], reader: uuid.UUID) -> dict[tuple[str, str], tuple[float, float]]:
    """The wall and agent minutes of every number a read of the scope shows: its total and its groups."""
    inside = [span for span, within in month if within]
    outside = [span for span, within in month if not within]
    total, groups = time_report(month_cells(inside, DAYS, LABELS, rest=outside), reader)
    found = [("total", "", total), *((by.value, group.key, group.figure) for by, at in groups.items() for group in at)]
    return {
        (by, key): (shown.wall_minutes, shown.agent_minutes)
        for by, key, shown in found
        if shown.wall_minutes is not None and shown.agent_minutes is not None and shown.suppressed is None
    }


@settings(max_examples=600, deadline=None)
@given(scoped_months(), st.sampled_from((*PEOPLE[:2], OUTSIDER)))
def test_who_did_others_stretches_and_which_lie_inside_a_scope_never_moves_a_scoped_number(
    stretches: list[Scoped], reader: uuid.UUID
) -> None:
    """ADR 0058: two months hold the same stretches at the same times in the same cells, and the scope has time in
    the same cells in both; they differ only in who did stretches, among people other than the reader, and in whether
    a stretch of someone other than the reader lies inside the scope. Every number a scoped read shows in both months
    is the same, in wall and in agent minutes: a number made of whole cells and the reader's own time cannot move.

    A cell whose part is the reader's own time in one month and the whole cell in the other shows both, so each cell
    also keeps whether anyone but the reader has time inside the scope (a reader in a cell of 3 people learns the
    other two people's sum, D1063)."""
    others = [person for person in PEOPLE if person != reader]
    first: list[tuple[Span, bool]] = []
    second: list[tuple[Span, bool]] = []
    for n, stretch in enumerate(stretches):
        member = PEOPLE[stretch.member]
        first.append((stretch.span(n, member), stretch.inside))
        if member == reader:
            second.append((stretch.span(n, member), stretch.inside))
        else:
            redrawn = member if stretch.other_member is None else others[stretch.other_member % len(others)]
            within = stretch.inside if stretch.other_inside is None else stretch.other_inside
            second.append((stretch.span(n, redrawn), within))

    def cells(month: list[tuple[Span, bool]]) -> dict[tuple[int, int, int], bool]:
        """Each cell the scope has time in, and whether anyone but the reader has time there inside the scope."""
        found: dict[tuple[int, int, int], bool] = {}
        for stretch, (span, within) in zip(stretches, month, strict=True):
            if within:
                found[stretch.cell] = found.get(stretch.cell, False) or span.member_id != reader
        return found

    assume(cells(first) == cells(second))
    before, after = scoped_numbers(first, reader), scoped_numbers(second, reader)

    assert {key: before[key] for key in before.keys() & after.keys()} == {
        key: after[key] for key in before.keys() & after.keys()
    }
