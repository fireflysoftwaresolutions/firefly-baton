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
from dataclasses import dataclass, replace

from hypothesis import assume, example, given, settings
from hypothesis import strategies as st

from baton_server.ledger.domain.accounting import (
    CellsAround,
    EstimateScope,
    Figure,
    GroupBy,
    Span,
    calendar_days,
    figure,
    month_cells,
    numbered_rows,
    remainder,
    spent,
    time_report,
    whole_cells,
    zone,
)

PEOPLE = tuple(uuid.UUID(int=100 + n) for n in range(6))
OUTSIDER = uuid.UUID(int=200)
"""A reader who worked on nothing, as a lead reading her team's month."""
ITEMS = ("PAY-1", "PAY-2", "PAY-3")
PROJECTS = ("acme/payments", "acme/research")
KINDS = ("review", "writing")
AGENT_KINDS = ("claude-code", "codex")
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
    agent: int = 0
    """The kind of the session's agent, in ``AGENT_KINDS``."""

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
            uuid.UUID(int=1001 + self.agent),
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
    agent=st.integers(0, len(AGENT_KINDS) - 1),
)
LABELS = {
    GroupBy.ITEM: lambda s: ITEMS[s.item_id.int - 1] if s.item_id is not None else "none",
    GroupBy.PROJECT: lambda s: PROJECTS[s.project_id.int - 1] if s.project_id is not None else "none",
    GroupBy.KIND_OF_WORK: lambda s: KINDS[s.step_id.int - 1] if s.step_id is not None else "none",
}


def agent_kind(span: Span) -> str:
    return AGENT_KINDS[span.agent_id.int - 1001] if span.agent_id is not None else "none"


def numbers(spans: list[Span], reader: uuid.UUID) -> list[tuple[str, str, Figure]]:
    total, groups = time_report(month_cells(spans, DAYS, LABELS), reader, agent_kind)
    return [
        ("total", "", total),
        *((by.value, group.key, group.figure) for by, found in groups.items() for group in found),
    ]


CODEX_ALONE_BESIDE_CLAUDE_CODE = [
    Work(0, 0, 0, 0, 0, 0, 30, 50, agent=1),
    Work(1, 0, 0, 0, 0, 40, 20, 70, agent=1),
    *(Work(member, 1, 0, 0, 1, 10 * member, 30, 30, agent=0) for member in (2, 3, 4)),
]
"""Codex alone in a cell of two people on November 2, and Claude Code in a cell of three on November 3: the Codex
total covers the hidden cell, and the Claude Code total, shown, never does."""


@settings(max_examples=400, deadline=None)
@given(st.lists(work, min_size=1, max_size=14), st.sampled_from((*PEOPLE[:2], OUTSIDER)))
@example(CODEX_ALONE_BESIDE_CLAUDE_CODE, OUTSIDER)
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


ONE_CODEX_BESIDE_THREE_CLAUDE_CODES = [
    *(Work(member, 0, 0, 0, 0, 10 * member, 60, 50, agent=0) for member in (2, 3, 4)),
    Work(2, 0, 0, 0, 0, 100, 45, 15, agent=1),
]
"""One cell of three people with Claude Code, one of whom also used Codex: the cell may be shown, its Codex part
may not, so neither kind's total may hold it."""


@settings(max_examples=400, deadline=None)
@given(st.lists(work, min_size=1, max_size=14), st.sampled_from((*PEOPLE[:2], OUTSIDER)))
@example(ONE_CODEX_BESIDE_THREE_CLAUDE_CODES, OUTSIDER)
def test_others_time_in_a_cell_whose_agent_kinds_may_not_each_be_shown_never_moves_an_agent_kinds_number(
    stretches: list[Work], reader: uuid.UUID
) -> None:
    """R36.2: a cell that may be shown is still split by agent kind, and a kind's part of fewer than 3 people, not the
    reader's alone, may not be shown. Others' time in a cell with such a part never moves a number of agent kind, so
    the total, or a day, less the shown kinds never gives that part: the cell counts only in groups that hold it
    whole."""
    parts: dict[tuple[tuple[int, int, int, int], int], set[uuid.UUID]] = {}
    for stretch in stretches:
        parts.setdefault((stretch.cell, stretch.agent), set()).add(PEOPLE[stretch.member])
    unsplit = {cell for (cell, _), found in parts.items() if len(found) < 3 and not found <= {reader}}
    first = [stretch.span(n, stretch.minutes) for n, stretch in enumerate(stretches)]
    second = [
        stretch.span(n, stretch.other_minutes)
        if stretch.cell in unsplit and PEOPLE[stretch.member] != reader
        else stretch.span(n, stretch.minutes)
        for n, stretch in enumerate(stretches)
    ]

    def kinds(spans: list[Span]) -> list[tuple[str, str, Figure]]:
        return [number for number in numbers(spans, reader) if number[0] == GroupBy.AGENT_KIND.value]

    assert kinds(second) == kinds(first)


@settings(max_examples=400, deadline=None)
@given(
    st.lists(work, min_size=1, max_size=14),
    st.sampled_from((*PEOPLE[:2], OUTSIDER)),
    st.integers(0, len(DAYS)),
)
def test_others_time_in_a_cell_that_may_not_be_shown_never_moves_spent_time(
    stretches: list[Work], reader: uuid.UUID, final: int
) -> None:
    """ADR 0058, an item's spent time: the months of the first property, each item read through ``spent`` with the
    days up to ``final`` past the replay bound. Others' time in a cell that may not be shown never moves an item's
    spent time, so no two reads of it differ by such a cell, whichever days are final."""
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
    final_end = DAYS[final][1] if final < len(DAYS) else DAYS[-1][2]

    def by_item(spans: list[Span]) -> dict[str, float | None]:
        return {
            item: spent([span for span in spans if LABELS[GroupBy.ITEM](span) == item], DAYS, LABELS, reader, final_end)
            for item in ITEMS
        }

    assert by_item(second) == by_item(first)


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
    agent: int = 0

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
            uuid.UUID(int=1001 + self.agent),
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
        agent=st.integers(0, len(AGENT_KINDS) - 1),
    )
    return draw(st.lists(stretch, min_size=1, max_size=16))


def scoped_numbers(month: list[tuple[Span, bool]], reader: uuid.UUID) -> dict[tuple[str, str], tuple[float, float]]:
    """The wall and agent minutes of every number a read of the scope shows: its total and its groups."""
    inside = [span for span, within in month if within]
    outside = [span for span, within in month if not within]
    total, groups = time_report(month_cells(inside, DAYS, LABELS, rest=outside), reader, agent_kind)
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


ROW = frozenset({uuid.UUID(int=900)})
"""The steps of one estimates row; ``Scoped.inside`` says whether a stretch lies on them."""


def row_of(month: list[tuple[Span, bool]], close: dt.datetime, reader: uuid.UUID) -> tuple[bool, float | None]:
    """Whether the row is numbered, and its wall minutes: its steps' time up to its close, beside everyone's time."""
    part = [replace(span, end=min(span.end, close)) for span, on_row in month if on_row and span.start < close]
    everyone = [span for span, _ in month]

    def whole(row: EstimateScope) -> bool:
        return whole_cells(row.spans, remainder(everyone, row.spans), DAYS, LABELS, reader)

    (numbered,) = numbered_rows([EstimateScope(ROW, tuple(part))], reader, whole=whole)
    return numbered, figure(part, reader).wall_minutes


@st.composite
def closed_rows(draw: st.DrawFn) -> tuple[list[Scoped], dt.datetime]:
    """Stretches as ``scoped_months`` draws them, and a row's close: inside one of them, so its steps often went on
    after it, or after all of them, so a cell whose stretches all lie on the row has no rest."""
    stretches = draw(scoped_months())
    if draw(st.booleans()):
        return stretches, NOVEMBER + dt.timedelta(days=len(DAYS))
    cut = draw(st.sampled_from(stretches))
    day = cut.cell[0]
    close = NOVEMBER + dt.timedelta(days=day, minutes=cut.start + draw(st.integers(0, cut.minutes)))
    return stretches, close


LONE_CELL = (
    [
        *(Scoped((0, 0, 0), member, 0, 30, True, None, None) for member in (2, 3, 4)),
        Scoped((0, 1, 0), 5, 100, 30, True, None, None),
    ],
    NOVEMBER + dt.timedelta(days=len(DAYS)),
)
"""A row over 4 people: 3 in one cell and one other person alone in another, with no one else's time in either."""


@settings(max_examples=600, deadline=None)
@given(closed_rows(), st.sampled_from((*PEOPLE[:2], OUTSIDER)))
@example(LONE_CELL, OUTSIDER)
def test_an_estimates_row_numbered_holds_whole_cells_and_never_moves(
    drawn: tuple[list[Scoped], dt.datetime], reader: uuid.UUID
) -> None:
    """ADR 0058, estimates rows: two months hold the same stretches at the same times in the same cells, and the
    row's steps have time in the same cells in both; they differ only in who did stretches, among people other than
    the reader, and in whether a stretch of someone other than the reader lies on the row's steps. A row numbered in
    both shows the same wall minutes. And a numbered row is made of whole cells that may be shown: in each cell its
    time touches, unless its time there is the reader's own, its time there covers at least 3 people (the reader
    among them) and every stretch of someone other than the reader lies on its steps and ends by its close, so no time
    report group of those cells less the row is anyone's time but the reader's, and the row's time in no cell is that
    of 1 or 2 people other than the reader."""
    stretches, close = drawn
    others = [person for person in PEOPLE if person != reader]
    months: tuple[list[tuple[Span, bool]], list[tuple[Span, bool]]] = ([], [])
    for n, stretch in enumerate(stretches):
        member = PEOPLE[stretch.member]
        months[0].append((stretch.span(n, member), stretch.inside))
        if member == reader:
            months[1].append((stretch.span(n, member), stretch.inside))
        else:
            redrawn = member if stretch.other_member is None else others[stretch.other_member % len(others)]
            within = stretch.inside if stretch.other_inside is None else stretch.other_inside
            months[1].append((stretch.span(n, redrawn), within))

    def cells(month: list[tuple[Span, bool]]) -> dict[tuple[int, int, int], bool]:
        """Each cell the row has time in, and whether anyone but the reader has time there on the row."""
        found: dict[tuple[int, int, int], bool] = {}
        for stretch, (span, on_row) in zip(stretches, month, strict=True):
            if on_row and span.start < close:
                found[stretch.cell] = found.get(stretch.cell, False) or span.member_id != reader
        return found

    assume(cells(months[0]) == cells(months[1]))
    (first, first_wall), (second, second_wall) = (row_of(month, close, reader) for month in months)

    if first and second:
        assert first_wall == second_wall
    for month, numbered in zip(months, (first, second), strict=True):
        if not numbered:
            continue
        for cell, others_on_row in cells(month).items():
            if others_on_row:
                assert all(
                    on_row and span.end <= close
                    for stretch, (span, on_row) in zip(stretches, month, strict=True)
                    if stretch.cell == cell and span.member_id != reader
                ), cell
                people_on_row = {
                    span.member_id
                    for stretch, (span, on_row) in zip(stretches, month, strict=True)
                    if stretch.cell == cell and on_row and span.start < close
                }
                assert len(people_on_row) >= 3, cell


@dataclass(frozen=True)
class Stretch:
    """A stretch of one of a few sessions, so a session has several, which may cross midnight or run past the read's
    last day; whether it lies on an estimates row's steps."""

    session: int
    item: int
    kind: int
    start: int
    minutes: int
    on_row: bool

    def span(self) -> Span:
        start = NOVEMBER + dt.timedelta(minutes=self.start)
        return Span(
            uuid.UUID(int=self.session + 1),
            PEOPLE[self.session % len(PEOPLE)],
            start,
            start + dt.timedelta(minutes=self.minutes),
            uuid.UUID(int=self.item + 1),
            uuid.UUID(int=1),
            uuid.UUID(int=self.kind + 1),
        )


stretches = st.builds(
    Stretch,
    session=st.integers(0, 7),
    item=st.integers(0, 1),
    kind=st.just(0),
    start=st.integers(0, 2 * 1440 - 1),
    minutes=st.integers(1, 600),
    on_row=st.booleans(),
)


@st.composite
def rows_around(draw: st.DrawFn) -> tuple[list[Stretch], int]:
    """A row that often holds whole cells, and what may break it: up to 3 cells each hold 3 to 5 sessions' stretches
    on the row, inside the cell's day; then up to 3 stretches anywhere, on the row or not; and a close, after all of
    it or anywhere, which may cut a stretch so its session's time after it is the rest's."""
    cells = draw(st.lists(st.tuples(st.integers(0, 1), st.integers(0, 1)), min_size=1, max_size=3, unique=True))
    drawn: list[Stretch] = []
    for day, item in cells:
        for session in draw(st.lists(st.integers(0, 7), min_size=3, max_size=5, unique=True)):
            minutes = draw(st.integers(1, 300))
            drawn.append(Stretch(session, item, 0, day * 1440 + draw(st.integers(0, 1440 - minutes)), minutes, True))
    drawn += draw(st.lists(stretches, max_size=3))
    return drawn, draw(st.just(3 * 1440) | st.integers(0, 3 * 1440))


@settings(max_examples=800, deadline=None)
@given(rows_around(), st.sampled_from((*PEOPLE[:2], OUTSIDER)))
def test_the_cells_around_the_rows_decide_each_row_as_its_cells_and_their_rest_do(
    drawn: tuple[list[Stretch], int], reader: uuid.UUID
) -> None:
    """ADR 0058, read once for every row: everyone's time cut into cells once decides whether a row holds whole cells
    as the cells of the row's time and everyone's time less the row's, session by session, do. The row's time is its
    stretches up to its close, which may fall inside one of them."""
    found, close = drawn
    closed = NOVEMBER + dt.timedelta(minutes=close)
    everyone = [stretch.span() for stretch in found]
    part = [
        replace(span, end=min(span.end, closed))
        for stretch, span in zip(found, everyone, strict=True)
        if stretch.on_row and span.start < closed
    ]

    assert CellsAround(everyone, DAYS, LABELS).whole(part, reader) == whole_cells(
        part, remainder(everyone, part), DAYS, LABELS, reader
    )
