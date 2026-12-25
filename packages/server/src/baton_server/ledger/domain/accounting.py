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
month through its last ended day, and its total, and each group, carries a number only when what the same read
withholds cannot be subtracted from it. An estimates report numbers a month only once it is final: ended, and the
longest replay the server accepts for activity (7 days) past, so its figures never change between two reads.
"""

from __future__ import annotations

import datetime as dt
import re
import statistics
import uuid
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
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
REPLAY_BOUND: Final = dt.timedelta(days=7)
"""The oldest activity the server accepts, the outage buffer's limit (R8.12, D643): a month is final this long after it
ends (OQ-172)."""
BLOCK: Final = 20
"""A kind of work's samples are counted in fixed blocks of this many, by first close (C-SN-07, OQ-171)."""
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


def _may_show(spans: Iterable[Span], reader_member_id: uuid.UUID | None) -> bool:
    people = {span.member_id for span in spans if span.member_id is not None}
    return len(people) >= MINIMUM_PEOPLE or people <= {reader_member_id}


def numbered_rows(
    rows: Sequence[EstimateScope], reader_member_id: uuid.UUID | None, tz: ZoneInfo | None = None
) -> list[bool]:
    """Whether each row of an estimates report carries a number (R36.2, ADR 0055), decided in the report's order,
    innermost first (steps, runs, items, kinds of work): its time is the reader's alone or covers at least 3 people,
    and so is the part of it outside every earlier row inside it (whose steps it holds) that carries a number, so
    that no difference between rows shows the time of fewer than 3 other people. With ``tz``, a row whose time falls
    in more than one month of that zone is numbered only when its time in each month is so too (C-SN-07), so a time
    report of one month cannot be subtracted from it."""
    shown: list[bool] = []
    for index, row in enumerate(rows):
        numbered = _may_show(row.spans, reader_member_id)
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
    """``YYYY-MM`` in ``tz``; 422 at ``/month`` for none, another form, or a month that has not started (D986)."""
    if value is None:
        raise ValidationFailed("The accounting reads take one month.", errors=[("/month", "required")])
    found = _MONTH.match(value)
    if found is None:
        raise ValidationFailed("A month is YYYY-MM.", errors=[("/month", "not YYYY-MM")])
    first = dt.date(int(found.group(1)), int(found.group(2)), 1)
    month = CalendarMonth(value, _midnight(first, tz), _midnight(_next_month(first), tz), tz)
    if month.start > now:
        raise ValidationFailed("The month has not started.", errors=[("/month", "not started")])
    return month


def month_parts(spans: Iterable[Span], tz: ZoneInfo) -> dict[str, list[Span]]:
    """The spans cut at the month boundaries of ``tz``, by month (``2026-12``)."""
    parts: dict[str, list[Span]] = {}
    for span in spans:
        lower = span.start
        while lower < span.end:
            local = lower.astimezone(tz).date().replace(day=1)
            upper = min(span.end, _midnight(_next_month(local), tz))
            parts.setdefault(f"{local:%Y-%m}", []).append(replace(span, start=lower, end=upper))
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


def key_parts[K: Hashable](
    spans: Sequence[Span], key_of: Callable[[Span], K], label: Callable[[K], str]
) -> list[tuple[str, list[Span]]]:
    """The spans by a key of each (an item, a project, a kind of work), ordered by their label."""
    buckets: dict[K, list[Span]] = {}
    for span in spans:
        buckets.setdefault(key_of(span), []).append(span)
    return sorted(((label(key), members) for key, members in buckets.items()), key=lambda part: part[0])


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


def time_report(
    spans: Sequence[Span],
    partitions: Mapping[GroupBy, Sequence[tuple[str, Sequence[Span]]]],
    running: Sequence[tuple[dt.datetime, dt.datetime]] | None,
    reader_member_id: uuid.UUID | None,
) -> tuple[Figure, dict[GroupBy, list[Group]]]:
    """A month's total and its groups under every partition the reads offer (C-SN-08). ``running``: the ended days of
    a month still running, whose reads on two days differ by a day's time; None for a month that has ended.

    A part, the total or a group, is whole when its time and, in a running month, each ended day's part of it are the
    reader's alone or cover at least 3 people. The total carries a number only when it is whole and, under each
    partition, the groups that are not whole together are none, the reader's own, or cover at least 3 people, so the
    total minus the shown groups of any read shows no one's time; it is decided the same whatever the read groups by.
    While the total is withheld, a partition whose groups are all whole would add up to it, so they are withheld too.
    A part under 3 people shows the reader only their own share, as every figure does."""

    def whole(part: Sequence[Span]) -> bool:
        if not _may_show(part, reader_member_id):
            return False
        return running is None or all(
            _may_show(_within(part, lower, upper), reader_member_id) for lower, upper in running
        )

    def shown(part: Sequence[Span], numbered: bool) -> Figure:
        if not _may_show(part, reader_member_id):
            return figure(part, reader_member_id)
        return figure(part, reader_member_id) if numbered else withheld(part, reader_member_id)

    wholes = {by: [whole(part) for _, part in parts] for by, parts in partitions.items()}
    total_whole = whole(spans) and all(
        _may_show(
            [span for (_, part), ok in zip(parts, wholes[by], strict=True) if not ok for span in part], reader_member_id
        )
        for by, parts in partitions.items()
    )
    groups = {
        by: [
            Group(key, shown(part, ok and (total_whole or not all(wholes[by]))))
            for (key, part), ok in zip(parts, wholes[by], strict=True)
        ]
        for by, parts in partitions.items()
    }
    return shown(spans, total_whole), groups
