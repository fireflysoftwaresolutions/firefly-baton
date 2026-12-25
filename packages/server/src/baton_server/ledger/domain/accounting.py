"""Active time (R36.1, R36.2, D21): intervals of activity per session, and the figures shown from them.

A session's active time is the union of its intervals; each interval runs from an event to 5 minutes after the
session's last event in it. An event before that bound extends the interval; a later event, or one that changes the
activity, step, item or project, starts the next one, so a session's intervals never overlap.

Figures: wall time counts a moment once however many sessions were active in it; agent time adds the sessions
(three agents for an hour are 60 wall minutes and 180 agent minutes, EC-27). A figure shown to a reader covers at
least 3 people; under that, the reader sees only their own share, and anyone else sees "fewer than 3 people" and no
number (D21, PO-4). Figures are never ranked or compared between people.

Periods (D986, C-SN-07, C-SN-08): the accounting reads take one calendar month of the organization's time zone, the
only partition of time they know, so no two reads cover periods that overlap without nesting. A time report counts the
month through its last ended day, in cells of one day, item, project and kind of work; its total, and a group of any
grouping, carries a number only when every cell it covers is empty, the reader's own, or covers at least 3 people, so
no shown number, alone or less another, holds a withheld cell's time. An estimates report numbers a month only once
it is final: ended, and the longest replay the server accepts for activity (7 days) past, so its figures never change
between two reads. A month the organization's retention is removing answers no figures at all, since it loses its
time one ended session at a time.
"""

from __future__ import annotations

import datetime as dt
import re
import statistics
import uuid
from bisect import bisect_right
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pyfly.domain import Entity, ValueObject

from baton_server.shared.kernel.errors import ValidationFailed

ACTIVE_TAIL: Final = dt.timedelta(minutes=5)
MINIMUM_PEOPLE: Final = 3
SUPPRESSED: Final = "fewer than 3 people"
NOT_FINAL: Final = "the month is not final"
DAY_NOT_FINAL: Final = "the day is not final"
PAST_RETENTION: Final = "past retention"
REPLAY_BOUND: Final = dt.timedelta(days=7)
"""The oldest activity the server accepts, the outage buffer's limit (R8.12, D643): a month is final this long after it
ends (OQ-172)."""
_MONTH: Final = re.compile(r"^([0-9]{4})-(0[1-9]|1[0-2])$")


class ScopeKind(StrEnum):
    SESSION = "session"
    ACTIVITY = "activity"
    STEP = "step"
    ITEM = "item"
    RUN = "run"
    MEMBER = "member"
    AGENT = "agent"
    TEAM = "team"
    PROJECT = "project"


class GroupBy(StrEnum):
    DAY = "day"
    ITEM = "item"
    PROJECT = "project"
    KIND_OF_WORK = "kind_of_work"
    AGENT_KIND = "agent_kind"


CELL_GROUPINGS: Final = (GroupBy.DAY, GroupBy.ITEM, GroupBy.PROJECT, GroupBy.KIND_OF_WORK)
"""The groupings whose groups are unions of whole cells; an agent kind splits a cell into parts."""


@dataclass(frozen=True, slots=True)
class WorkContext(ValueObject):
    """What a session worked on during an interval; a change starts the next interval."""

    project_id: uuid.UUID | None = None
    item_id: uuid.UUID | None = None
    activity_id: uuid.UUID | None = None
    step_id: uuid.UUID | None = None


@dataclass(slots=True, eq=False)
class ActiveInterval(Entity[uuid.UUID]):
    """``[start, end)`` of one session's activity; ``end`` is the last event plus 5 minutes."""

    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    session_id: uuid.UUID
    agent_id: uuid.UUID
    member_id: uuid.UUID | None
    context: WorkContext
    start: dt.datetime
    end: dt.datetime
    last_event_at: dt.datetime


@dataclass(frozen=True, slots=True)
class Placement:
    """What one event changes: the interval it extends or closes, and the interval it opens."""

    update: ActiveInterval | None = None
    insert: ActiveInterval | None = None


def within_run(context: WorkContext, run_started_at: dt.datetime | None, at: dt.datetime) -> WorkContext:
    """``context`` as an event at ``at`` may carry it: its step only from the start of the step's run, so no step's
    time precedes its run's start, which the estimates rows' past retention rests on; a step no run holds is no one's
    step. Either way the event keeps its project, item and activity."""
    if context.step_id is None or (run_started_at is not None and run_started_at <= at):
        return context
    return replace(context, step_id=None)


def replayable(at: dt.datetime, now: dt.datetime) -> bool:
    """Whether an event at ``at`` may still add time: at most ``REPLAY_BOUND`` old, so a final month never changes."""
    return at >= now - REPLAY_BOUND


def place_event(
    *,
    at: dt.datetime,
    context: WorkContext,
    current: ActiveInterval | None,
    following: ActiveInterval | None,
    new_interval: Callable[[dt.datetime, dt.datetime], ActiveInterval],
) -> Placement:
    """Where an event at ``at`` goes, given the session's interval that starts at or before it (``current``) and the
    next one after it (``following``, present only for a replayed event). ``new_interval(start, end)`` builds an
    interval of this session in ``context``.

    An event inside a stretch already counted, later replayed, changes nothing: the time is in a figure already.
    """
    limit = following.start if following is not None else None

    def capped(end: dt.datetime) -> dt.datetime:
        return min(end, limit) if limit is not None else end

    if current is not None and at < current.end:
        if at < current.last_event_at:
            return Placement()
        if current.context == context:
            extended = replace(current, end=capped(max(current.end, at + ACTIVE_TAIL)), last_event_at=at)
            return Placement(update=extended)
        if at == current.start:
            return Placement(update=replace(current, context=context, last_event_at=at))
        closed = replace(current, end=at)
        return Placement(update=closed, insert=new_interval(at, capped(at + ACTIVE_TAIL)))
    if following is not None and following.context == context and following.start - at <= ACTIVE_TAIL:
        return Placement(update=replace(following, start=at))
    return Placement(insert=new_interval(at, capped(at + ACTIVE_TAIL)))


@dataclass(frozen=True, slots=True)
class Span:
    """One interval clipped to a period, with whom it belongs to and the keys it groups under."""

    session_id: uuid.UUID
    member_id: uuid.UUID | None
    start: dt.datetime
    end: dt.datetime
    item_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    step_id: uuid.UUID | None = None
    agent_id: uuid.UUID | None = None

    @property
    def length(self) -> dt.timedelta:
        return self.end - self.start


def clip(intervals: Iterable[ActiveInterval], start: dt.datetime, end: dt.datetime, now: dt.datetime) -> list[Span]:
    """The parts of the intervals inside ``[start, end)``; an interval still open counts up to now."""
    spans: list[Span] = []
    for interval in intervals:
        lower = max(interval.start, start)
        upper = min(interval.end, end, now)
        if upper > lower:
            spans.append(
                Span(
                    interval.session_id,
                    interval.member_id,
                    lower,
                    upper,
                    interval.context.item_id,
                    interval.context.project_id,
                    interval.context.step_id,
                    interval.agent_id,
                )
            )
    return spans


def _union(spans: Iterable[Span]) -> dt.timedelta:
    total = dt.timedelta()
    reach: dt.datetime | None = None
    for span in sorted(spans, key=lambda s: (s.start, s.end)):
        if reach is None or span.start >= reach:
            total += span.length
            reach = span.end
        elif span.end > reach:
            total += span.end - reach
            reach = span.end
    return total


def _minutes(length: dt.timedelta) -> float:
    return round(length.total_seconds() / 60, 2)


@dataclass(frozen=True, slots=True)
class Figure:
    wall_minutes: float | None
    agent_minutes: float | None
    contributors: int | None
    suppressed: str | None = None


def figure(spans: Sequence[Span], reader_member_id: uuid.UUID | None) -> Figure:
    """The figure a reader may see over these spans (module docstring)."""
    people = {span.member_id for span in spans if span.member_id is not None}
    shown = list(spans)
    if len(people) < MINIMUM_PEOPLE:
        if reader_member_id is None or reader_member_id not in people:
            return Figure(None, None, None, SUPPRESSED)
        shown = [span for span in spans if span.member_id == reader_member_id]
        people = {reader_member_id}
    by_session: dict[uuid.UUID, list[Span]] = {}
    for span in shown:
        by_session.setdefault(span.session_id, []).append(span)
    agent = sum((_union(group) for group in by_session.values()), dt.timedelta())
    return Figure(_minutes(_union(shown)), _minutes(agent), len(people))


@dataclass(frozen=True, slots=True)
class EstimateScope:
    """A row of the estimates report as the differencing rule reads it: the steps its time is made of and its spans."""

    steps: frozenset[uuid.UUID]
    spans: tuple[Span, ...]


def _people(spans: Iterable[Span]) -> set[uuid.UUID]:
    """Whose time the spans are: member ids, since a span of no member is no one's."""
    return {span.member_id for span in spans if span.member_id is not None}


def _may_show(spans: Iterable[Span], reader_member_id: uuid.UUID | None) -> bool:
    people = _people(spans)
    return len(people) >= MINIMUM_PEOPLE or people <= {reader_member_id}


def _part_may_show(part: Iterable[Span], rest: Iterable[Span], reader_member_id: uuid.UUID | None) -> bool:
    """Whether a read narrower than a cell may number its part of the cell (ADR 0058): the part holds no one's time
    but the reader's, or it covers at least 3 people and the rest of the cell holds no one's time but the reader's,
    so the part is the whole cell up to the reader's own time. A read of a whole cell has no rest."""
    people = _people(part)
    if people <= {reader_member_id}:
        return True
    return len(people) >= MINIMUM_PEOPLE and _people(rest) <= {reader_member_id}


def numbered_rows(
    rows: Sequence[EstimateScope],
    reader_member_id: uuid.UUID | None,
    tz: ZoneInfo | None = None,
    whole: Callable[[EstimateScope], bool] | None = None,
) -> list[bool]:
    """Whether each row of an estimates report carries a number (R36.2, ADR 0055), decided in the report's order,
    innermost first (steps, runs, items, kinds of work): its time is the reader's alone or covers at least 3 people,
    and so is the part of it outside every earlier row inside it (whose steps it holds) that carries a number, so
    that no difference between rows shows the time of fewer than 3 other people. With ``tz``, a row whose time falls
    in more than one month of that zone is numbered only when its time in each month is so too (C-SN-07), so a time
    report of one month cannot be subtracted from it. With ``whole`` (:func:`whole_cells` over the row's project), a
    row is numbered only when it holds whole cells of the time report up to the reader's own time (ADR 0058), and a
    row that does not counts as a row without a number for the rows around it."""
    shown: list[bool] = []
    for index, row in enumerate(rows):
        numbered = (whole is None or whole(row)) and _may_show(row.spans, reader_member_id)
        if numbered and tz is not None:
            numbered = all(_may_show(part, reader_member_id) for part in month_parts(row.spans, tz).values())
        if numbered:
            covered = {
                span
                for inner, inner_shown in zip(rows[:index], shown, strict=True)
                if inner_shown and inner.steps and inner.steps <= row.steps
                for span in inner.spans
            }
            numbered = _may_show((span for span in row.spans if span not in covered), reader_member_id)
        shown.append(numbered)
    return shown


def against_estimate(
    spans: Sequence[Span], estimate_minutes: int | None, reader_member_id: uuid.UUID | None
) -> tuple[Figure, float | None]:
    """Actual time against an estimate (R36.3): the ratio only when the figure is the whole time, never a share."""
    shown = figure(spans, reader_member_id)
    people = {span.member_id for span in spans if span.member_id is not None}
    whole = shown.suppressed is None and (len(people) >= MINIMUM_PEOPLE or people <= {reader_member_id})
    if not whole or not estimate_minutes or shown.wall_minutes is None:
        return shown, None
    return shown, round(shown.wall_minutes / estimate_minutes, 2)


def calibration(
    samples: Sequence[tuple[Sequence[Span], int | None]], reader_member_id: uuid.UUID | None
) -> tuple[Figure, float | None]:
    """R28.9 under D21: the median ratio of actual to estimated time of the samples (a kind of work's last
    finished steps), shown only when the samples together cover at least 3 people or are the reader's alone."""
    spans = [span for sample, _ in samples for span in sample]
    shown = figure(spans, reader_member_id)
    people = {span.member_id for span in spans if span.member_id is not None}
    ratios = [_union(sample).total_seconds() / 60 / estimate for sample, estimate in samples if estimate and sample]
    if not (len(people) >= MINIMUM_PEOPLE or people <= {reader_member_id}) or not ratios:
        return shown, None
    return shown, round(statistics.median(ratios), 2)


def zone(name: str | None) -> ZoneInfo:
    """The organization's IANA time zone for months and days (EC-33); UTC when it names none."""
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError, OSError) as error:  # OSError: a name too long for a file name
        raise ValidationFailed(f"{name} is not an IANA time zone.", errors=[("/tz", "unknown time zone")]) from error


def _midnight(day: dt.date, tz: ZoneInfo) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(0), tzinfo=tz).astimezone(dt.UTC)


def _next_month(day: dt.date) -> dt.date:
    return dt.date(day.year + day.month // 12, day.month % 12 + 1, 1)


@dataclass(frozen=True, slots=True)
class CalendarMonth(ValueObject):
    """One month of a time zone's calendar, ``[start, end)`` in UTC: the only period the accounting reads take."""

    key: str
    start: dt.datetime
    end: dt.datetime
    zone: ZoneInfo

    @property
    def final_from(self) -> dt.datetime:
        """When its figures can no longer change: its end plus the replay bound (OQ-172)."""
        return self.end + REPLAY_BOUND

    def is_final(self, now: dt.datetime) -> bool:
        return now >= self.final_from

    def ended_through(self, now: dt.datetime) -> dt.datetime:
        """The end of its last ended day at ``now``: its end once it is over, its start on its first day."""
        today = _midnight(now.astimezone(self.zone).date(), self.zone)
        return min(self.end, max(self.start, today))

    def final_through(self, now: dt.datetime) -> dt.datetime:
        """The end of its last day whose end is at least the replay bound before ``now`` (D1019): no replayed event
        can add time to a day before it any more."""
        return self.ended_through(now - REPLAY_BOUND)


def calendar_month(value: str | None, tz: ZoneInfo, now: dt.datetime) -> CalendarMonth:
    """``YYYY-MM`` in ``tz``; 422 at ``/month`` for none, another form, a month whose start or end no date holds (year
    0, December 9999, January of year 1 east of UTC), or a month that has not started (D986)."""
    if value is None:
        raise ValidationFailed("The accounting reads take one month.", errors=[("/month", "required")])
    found = _MONTH.match(value)
    if found is None:
        raise ValidationFailed("A month is YYYY-MM.", errors=[("/month", "not YYYY-MM")])
    try:
        first = dt.date(int(found.group(1)), int(found.group(2)), 1)
        month = CalendarMonth(value, _midnight(first, tz), _midnight(_next_month(first), tz), tz)
    except (ValueError, OverflowError):
        raise ValidationFailed(
            "The month starts or ends outside the years 1 to 9999.", errors=[("/month", "out of range")]
        ) from None
    if month.start > now:
        raise ValidationFailed("The month has not started.", errors=[("/month", "not started")])
    return month


def retained(month: CalendarMonth, cutoff: dt.datetime | None) -> CalendarMonth:
    """The month, unless the organization's retention is removing its activity: 422 at ``/month``, "past retention",
    for a month that starts before ``cutoff`` or less than ``ACTIVE_TAIL`` after it.

    Retention removes an ended session's intervals whole once the session ended before the cutoff (now less the
    organization's ``retention_months``), and an interval runs up to ``ACTIVE_TAIL`` past its last event, so such a
    month loses its time one session at a time, and two reads of it a day apart would differ by one person's time.
    A month that starts later keeps all of its own time. ``cutoff`` is never earlier than the furthest one retention
    applied, so a longer retention or a legal hold set later never brings a month back; None when retention never
    applied one and a legal hold stops it."""
    if cutoff is not None and month.start < cutoff + ACTIVE_TAIL:
        raise ValidationFailed(
            "The organization's retention is removing the month's activity.", errors=[("/month", PAST_RETENTION)]
        )
    return month


def retained_from(cutoff: dt.datetime | None, tz: ZoneInfo) -> dt.datetime | None:
    """The start of the first month of ``tz`` that retention has not begun removing, by ``retained``'s rule: the first
    that starts at least ``ACTIVE_TAIL`` after ``cutoff``. A read over all time starts there, so it never sums a month
    that loses its time one session at a time. None when no cutoff applies."""
    if cutoff is None:
        return None
    bound = cutoff + ACTIVE_TAIL
    first = bound.astimezone(tz).date().replace(day=1)
    start = _midnight(first, tz)
    return start if start >= bound else _midnight(_next_month(first), tz)


def past_retention(run_starts: Iterable[dt.datetime | None], first: dt.datetime) -> bool:
    """Whether an estimates row may hold time retention is removing: one of its runs started before ``first``, the
    first month the reads answer (``retained_from``). No time of a run's steps precedes the run's start, so a row whose
    runs all started from ``first`` holds none of it, and two reads of its month give the same figures however
    retention moves; any other row carries no number and no share of the reader's, which shrinks with it."""
    return any(start is not None and start < first for start in run_starts)


def month_parts(spans: Iterable[Span], tz: ZoneInfo) -> dict[str, list[Span]]:
    """The spans cut at the month boundaries of ``tz``, by month (``2026-12``)."""
    parts: dict[str, list[Span]] = {}
    for span in spans:
        lower = span.start
        while lower < span.end:
            local = lower.astimezone(tz).date().replace(day=1)
            upper = min(span.end, _midnight(_next_month(local), tz))
            whole = lower == span.start and upper == span.end  # most spans lie in one month: no copy
            parts.setdefault(f"{local:%Y-%m}", []).append(span if whole else replace(span, start=lower, end=upper))
            lower = upper
    return parts


def settled(spans: Iterable[Span], final_end: dt.datetime, reader_member_id: uuid.UUID | None) -> list[Span]:
    """The time a read may count (D1019): everyone's before ``final_end``, and after it only the reader's own, since a
    replay can still add to those days and two reads would differ by one person's late time."""
    found: list[Span] = []
    for span in spans:
        if span.start < final_end:
            found.append(replace(span, end=min(span.end, final_end)))
        if span.end > final_end and reader_member_id is not None and span.member_id == reader_member_id:
            found.append(replace(span, start=max(span.start, final_end)))
    return found


def calendar_days(start: dt.datetime, end: dt.datetime, tz: ZoneInfo) -> list[tuple[str, dt.datetime, dt.datetime]]:
    """Local days (``2026-12-21``) overlapping ``[start, end)``, as UTC bounds; a day with a daylight saving change is
    23 or 25 hours long (EC-33)."""
    local = start.astimezone(tz).date()
    windows: list[tuple[str, dt.datetime, dt.datetime]] = []
    while (lower := _midnight(local, tz)) < end:
        upper = _midnight(local + dt.timedelta(days=1), tz)
        windows.append((local.isoformat(), max(lower, start), min(upper, end)))
        local += dt.timedelta(days=1)
    return windows


def _within(spans: Iterable[Span], lower: dt.datetime, upper: dt.datetime) -> list[Span]:
    return [
        replace(span, start=max(span.start, lower), end=min(span.end, upper))
        for span in spans
        if span.start < upper and span.end > lower
    ]


def day_parts(
    spans: Sequence[Span], windows: Sequence[tuple[str, dt.datetime, dt.datetime]]
) -> list[tuple[str, list[Span]]]:
    """The spans of each day that has any, in day order."""
    parts = [(key, _within(spans, lower, upper)) for key, lower, upper in windows]
    return [(key, inside) for key, inside in parts if inside]


@dataclass(frozen=True, slots=True)
class Cell:
    """A month's time on one day, item, project and kind of work: the finest part the groupings of a time report
    share, so the total and every group of any grouping is a union of cells. ``spans`` is the part a read's scope
    holds of it; ``rest`` is everyone else's time in it, outside the scope (none for a project, an item or the
    reader's own time, which hold whole cells)."""

    day: str
    item: str
    project: str
    kind_of_work: str
    spans: tuple[Span, ...]
    rest: tuple[Span, ...] = ()

    def key(self, by: GroupBy) -> str:
        match by:
            case GroupBy.DAY:
                return self.day
            case GroupBy.ITEM:
                return self.item
            case GroupBy.PROJECT:
                return self.project
            case GroupBy.KIND_OF_WORK:
                return self.kind_of_work
            case GroupBy.AGENT_KIND:
                raise ValueError("An agent kind splits a cell; it keys no cell.")


def month_cells(
    spans: Sequence[Span],
    days: Sequence[tuple[str, dt.datetime, dt.datetime]],
    labels: Mapping[GroupBy, Callable[[Span], str]],
    rest: Sequence[Span] = (),
) -> list[Cell]:
    """The spans cut at the days' bounds and put in the cell of their day and of the item, project and kind of work
    ``labels`` names for each, ordered by day, item, project and kind of work; ``rest``, everyone else's time outside
    the read's scope, is cut the same way into the rest of those cells. A cell exists only where ``spans`` has time,
    so the rest alone adds no group."""

    def bucketed(found: Sequence[Span]) -> dict[tuple[str, str, str, str], list[Span]]:
        buckets: dict[tuple[str, str, str, str], list[Span]] = {}
        for day, inside in day_parts(found, days):
            for span in inside:
                names = (labels[GroupBy.ITEM](span), labels[GroupBy.PROJECT](span), labels[GroupBy.KIND_OF_WORK](span))
                buckets.setdefault((day, *names), []).append(span)
        return buckets

    parts, others = bucketed(spans), bucketed(rest)
    return [
        Cell(*key, tuple(members), tuple(others.get(key, ())))
        for key, members in sorted(parts.items(), key=lambda bucket: bucket[0])
    ]


def whole_cells(
    part: Sequence[Span],
    rest: Sequence[Span],
    days: Sequence[tuple[str, dt.datetime, dt.datetime]],
    labels: Mapping[GroupBy, Callable[[Span], str]],
    reader_member_id: uuid.UUID | None,
) -> bool:
    """Whether time narrower than a cell (an estimates row's steps or item, up to its close) may be numbered beside
    the time report's cells (ADR 0058): in each cell of ``days`` it touches, its part is the reader's own, or covers
    at least 3 people while ``rest``, everyone else's time there, holds no one's time but the reader's. The time
    report decides each cell of a narrowed read the same way."""
    return all(
        _part_may_show(cell.spans, cell.rest, reader_member_id) for cell in month_cells(part, days, labels, rest=rest)
    )


def remainder(spans: Iterable[Span], taken: Iterable[Span]) -> list[Span]:
    """The time of ``spans`` that ``taken`` does not hold, session by session: a session's intervals never overlap,
    so a taken span is a stretch of one of them, such as an estimates row's step up to its close."""
    held: dict[uuid.UUID, list[tuple[dt.datetime, dt.datetime]]] = {}
    for span in taken:
        held.setdefault(span.session_id, []).append((span.start, span.end))
    found: list[Span] = []
    for span in spans:
        pieces = [(span.start, span.end)]
        for lower, upper in held.get(span.session_id, ()):
            pieces = [cut for a, b in pieces for cut in ((a, min(b, lower)), (max(a, upper), b)) if cut[0] < cut[1]]
        found += [replace(span, start=a, end=b) for a, b in pieces]
    return found


type _CellKey = tuple[str, str, str, str]
"""A cell's day, item, project and kind of work, as :class:`Cell` names them."""


class CellsAround:
    """Everyone's time around an estimates report's rows, or on an item, cut once at the days' bounds into the time
    report's cells and kept by cell, so each row is decided in the cells it touches alone (ADR 0058).

    ``whole(part, reader)`` answers what ``whole_cells(part, remainder(around, part), days, labels, reader)``
    answers: a row's rest in a cell is the cell's time less the row's own, session by session, and a session's time
    on one day lies only in that day's cells, so it is the cell's time of other sessions and, of the row's sessions,
    what the row's time on that day does not hold. Reading every day of all of ``around`` again for each row cost
    rows times spans times days; this reads ``around`` once and then each row's own time and its cells."""

    def __init__(
        self,
        around: Iterable[Span],
        days: Sequence[tuple[str, dt.datetime, dt.datetime]],
        labels: Mapping[GroupBy, Callable[[Span], str]],
    ) -> None:
        self._days = days
        self._lowers = [lower for _, lower, _ in days]
        self._labels = labels
        self._names: dict[tuple[uuid.UUID | None, uuid.UUID | None, uuid.UUID | None], tuple[str, str, str]] = {}
        self._cells: dict[_CellKey, list[Span]] = {}
        for span in around:
            for key, piece in self._pieces(span):
                self._cells.setdefault(key, []).append(piece)

    def _pieces(self, span: Span) -> Iterator[tuple[_CellKey, Span]]:
        """The span cut at the bounds of the days it overlaps, as ``day_parts`` cuts it, each in its cell."""
        names = self._name(span)
        index = max(bisect_right(self._lowers, span.start) - 1, 0)
        while index < len(self._days):
            day, lower, upper = self._days[index]
            if lower >= span.end:
                break
            if span.start < upper and span.end > lower:
                inside = span.start >= lower and span.end <= upper  # most spans lie in one day: no copy
                yield (
                    (day, *names),
                    span if inside else replace(span, start=max(span.start, lower), end=min(span.end, upper)),
                )
            index += 1

    def _name(self, span: Span) -> tuple[str, str, str]:
        """The item, project and kind of work ``labels`` names for the span, read once per combination."""
        key = (span.item_id, span.project_id, span.step_id)
        found = self._names.get(key)
        if found is None:
            labels = self._labels
            found = (labels[GroupBy.ITEM](span), labels[GroupBy.PROJECT](span), labels[GroupBy.KIND_OF_WORK](span))
            self._names[key] = found
        return found

    def _rest(
        self, key: _CellKey, held: Mapping[tuple[uuid.UUID, str], list[tuple[dt.datetime, dt.datetime]]]
    ) -> Iterator[Span]:
        """The cell's time outside the row: other sessions' whole, and of the row's sessions what its time on the
        cell's day does not hold, cut as ``remainder`` cuts it."""
        day = key[0]
        for span in self._cells.get(key, ()):
            taken = held.get((span.session_id, day))
            if taken is None:
                yield span
                continue
            pieces = [(span.start, span.end)]
            for lower, upper in taken:
                pieces = [cut for a, b in pieces for cut in ((a, min(b, lower)), (max(a, upper), b)) if cut[0] < cut[1]]
            for a, b in pieces:
                yield replace(span, start=a, end=b)

    def cells(self) -> Iterable[Sequence[Span]]:
        """The time of each cell, as :func:`month_cells` cuts it with no rest: an item's spent time decides each."""
        return self._cells.values()

    def whole(self, part: Iterable[Span], reader_member_id: uuid.UUID | None) -> bool:
        """Whether ``part`` may be numbered beside the time report's cells, by :func:`whole_cells`' rule over
        :func:`remainder`'s rest: in each cell of the days it touches, its part is the reader's own, or covers at
        least 3 people while the rest holds no one's time but the reader's."""
        cells: dict[_CellKey, list[Span]] = {}
        held: dict[tuple[uuid.UUID, str], list[tuple[dt.datetime, dt.datetime]]] = {}
        for span in part:
            for key, piece in self._pieces(span):
                cells.setdefault(key, []).append(piece)
                held.setdefault((span.session_id, key[0]), []).append((piece.start, piece.end))
        return all(_part_may_show(inside, self._rest(key, held), reader_member_id) for key, inside in cells.items())


def spent(
    spans: Sequence[Span],
    days: Sequence[tuple[str, dt.datetime, dt.datetime]],
    labels: Mapping[GroupBy, Callable[[Span], str]],
    reader_member_id: uuid.UUID | None,
    final_end: dt.datetime,
) -> float | None:
    """An item's spent time in wall minutes (ADR 0058): the time of its cells that may be shown, counting others' time
    only before ``final_end`` (:func:`settled`), plus the reader's own time in every other cell, so a value is whole
    cells and the reader's own time, as every number of the time report, and two reads differ by no withheld cell. An
    item holds whole cells, so a cell has no rest. None when none of its time is the reader's or in such a cell."""
    chosen = [
        span
        for inside in CellsAround(settled(spans, final_end, reader_member_id), days, labels).cells()
        for span in (
            inside
            if _part_may_show(inside, (), reader_member_id)
            else [own for own in inside if reader_member_id is not None and own.member_id == reader_member_id]
        )
    ]
    return figure(chosen, reader_member_id).wall_minutes


def day_start(at: dt.datetime, tz: ZoneInfo) -> dt.datetime:
    """The start of ``at``'s day in ``tz``, in UTC."""
    return _midnight(at.astimezone(tz).date(), tz)


@dataclass(frozen=True, slots=True)
class Group:
    key: str
    figure: Figure


def withheld(spans: Sequence[Span], reader_member_id: uuid.UUID | None, reason: str = SUPPRESSED) -> Figure:
    """A figure without the number of its whole: the reason, and the reader's own share when they have one."""
    own = [span for span in spans if reader_member_id is not None and span.member_id == reader_member_id]
    if not own:
        return Figure(None, None, None, reason)
    share = figure(own, reader_member_id)
    return Figure(share.wall_minutes, share.agent_minutes, share.contributors, reason)


def _by_agent_kind(spans: Iterable[Span], agent_kind: Callable[[Span], str]) -> dict[str, list[Span]]:
    parts: dict[str, list[Span]] = {}
    for span in spans:
        parts.setdefault(agent_kind(span), []).append(span)
    return parts


def time_report(
    cells: Sequence[Cell], reader_member_id: uuid.UUID | None, agent_kind: Callable[[Span], str] | None = None
) -> tuple[Figure, dict[GroupBy, list[Group]]]:
    """A month's total and its groups under every grouping the reads offer (C-SN-08), from its cells.

    A cell may be shown when it is the reader's alone or covers at least 3 people; a read narrower than a cell (a
    team, a step, a run, an activity, an agent, a session, another member) holds only part of it, which may be shown
    when it is the reader's alone, or covers at least 3 people while the rest of the cell holds no one's time but the
    reader's. The total, and a group of any grouping (day, item, project, kind of work), carries a number only when
    every cell it covers may be shown and the group covers at least 3 people or the reader alone, so every shown
    number is made of whole cells and the reader's own time: no sum or difference of shown numbers, of one read, of
    reads grouped differently or of reads of two scopes, gives the time of fewer than 3 people. Since the cells are
    days, a group of the running month also grows from one day's read to the next only by cells that may be shown.
    Anything else is withheld: "fewer than 3 people" and the reader's own share.

    With ``agent_kind``, the host kind of a span's agent, the groups of agent kind (R36.2) split each cell's part by
    kind: an agent's kind is fixed when it registers, so the kinds part every cell for good. A kind's group carries
    a number only when, in every cell it touches, the cell's part may be shown and so may each kind's part of it on
    its own, so the total, or a day, less the shown kinds gives only parts that may be shown: never a kind's part
    of fewer than 3 people beside a kind of 3."""

    def shown(members: Sequence[tuple[Sequence[Span], bool]]) -> Figure:
        part = [span for spans, _ in members for span in spans]
        if _may_show(part, reader_member_id) and all(may for _, may in members):
            return figure(part, reader_member_id)
        return withheld(part, reader_member_id)

    def grouped(buckets: Mapping[str, Sequence[tuple[Sequence[Span], bool]]]) -> list[Group]:
        return [Group(key, shown(members)) for key, members in sorted(buckets.items(), key=lambda b: b[0])]

    decided = [(cell, _part_may_show(cell.spans, cell.rest, reader_member_id)) for cell in cells]
    groups: dict[GroupBy, list[Group]] = {}
    for by in CELL_GROUPINGS:
        buckets: dict[str, list[tuple[Sequence[Span], bool]]] = {}
        for cell, may in decided:
            buckets.setdefault(cell.key(by), []).append((cell.spans, may))
        groups[by] = grouped(buckets)
    if agent_kind is not None:
        kinds: dict[str, list[tuple[Sequence[Span], bool]]] = {}
        for cell, may in decided:
            parts = _by_agent_kind(cell.spans, agent_kind)
            split = may and all(_may_show(part, reader_member_id) for part in parts.values())
            for kind, part in parts.items():
                kinds.setdefault(kind, []).append((part, split))
        groups[GroupBy.AGENT_KIND] = grouped(kinds)
    return shown([(cell.spans, may) for cell, may in decided]), groups
