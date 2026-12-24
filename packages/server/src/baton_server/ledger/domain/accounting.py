"""Active time (R36.1, R36.2, D21): intervals of activity per session, and the figures shown from them.

A session's active time is the union of its intervals; each interval runs from an event to 5 minutes after the
session's last event in it. An event before that bound extends the interval; a later event, or one that changes the
activity, step, item or project, starts the next one, so a session's intervals never overlap.

Figures: wall time counts a moment once however many sessions were active in it; agent time adds the sessions
(three agents for an hour are 60 wall minutes and 180 agent minutes, EC-27). A figure shown to a reader covers at
least 3 people; under that, the reader sees only their own share, and anyone else sees "fewer than 3 people" and no
number (D21, PO-4). Figures are never ranked or compared between people.
"""

from __future__ import annotations

import datetime as dt
import statistics
import uuid
from collections.abc import Callable, Hashable, Iterable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pyfly.domain import Entity, ValueObject

from baton_server.shared.kernel.errors import ValidationFailed

ACTIVE_TAIL: Final = dt.timedelta(minutes=5)
MINIMUM_PEOPLE: Final = 3
SUPPRESSED: Final = "fewer than 3 people"
DEFAULT_PERIOD: Final = dt.timedelta(days=7)
LONGEST_PERIOD: Final = dt.timedelta(days=366)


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
    WEEK = "week"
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


def numbered_rows(rows: Sequence[EstimateScope], reader_member_id: uuid.UUID | None) -> list[bool]:
    """Whether each row of an estimates report carries a number (R36.2, ADR 0055), decided in the report's order,
    innermost first (steps, runs, items, kinds of work): its time is the reader's alone or covers at least 3 people,
    and so is the part of it outside every earlier row inside it (whose steps it holds) that carries a number, so
    that no difference between rows shows the time of fewer than 3 other people."""
    shown: list[bool] = []
    for index, row in enumerate(rows):
        numbered = _may_show(row.spans, reader_member_id)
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
    """The reader's IANA time zone for day and week boundaries (EC-33); UTC when none is named."""
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError, OSError) as error:  # OSError: a name too long for a file name
        raise ValidationFailed(f"{name} is not an IANA time zone.", errors=[("/tz", "unknown time zone")]) from error


def period(start: dt.datetime | None, end: dt.datetime | None, now: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    """``[from, to)``: the last 7 days up to now when neither is given, at most 366 days."""
    upper = end or (start + DEFAULT_PERIOD if start is not None else now)
    lower = start or upper - DEFAULT_PERIOD
    for name, value in (("/from", lower), ("/to", upper)):
        if value.tzinfo is None:
            raise ValidationFailed("Times carry their offset.", errors=[(name, "no offset")])
    if lower >= upper:
        raise ValidationFailed("from is before to.", errors=[("/from", "not before to")])
    if upper - lower > LONGEST_PERIOD:
        raise ValidationFailed("A period is at most 366 days.", errors=[("/to", "too long")])
    return lower, upper


def calendar_windows(
    start: dt.datetime, end: dt.datetime, tz: ZoneInfo, unit: GroupBy
) -> list[tuple[str, dt.datetime, dt.datetime]]:
    """Local days (``2026-12-21``) or ISO weeks (``2026-W52``) overlapping ``[start, end)``, as UTC bounds; a day
    with a daylight saving change is 23 or 25 hours long (EC-33)."""
    local = start.astimezone(tz).date()
    if unit is GroupBy.WEEK:
        local -= dt.timedelta(days=local.weekday())
    step = dt.timedelta(days=7 if unit is GroupBy.WEEK else 1)
    windows: list[tuple[str, dt.datetime, dt.datetime]] = []
    while True:
        lower = dt.datetime.combine(local, dt.time(0), tzinfo=tz).astimezone(dt.UTC)
        upper = dt.datetime.combine(local + step, dt.time(0), tzinfo=tz).astimezone(dt.UTC)
        if lower >= end:
            break
        if unit is GroupBy.WEEK:
            year, week, _ = local.isocalendar()
            key = f"{year}-W{week:02d}"
        else:
            key = local.isoformat()
        windows.append((key, max(lower, start), min(upper, end)))
        local += step
    return windows


@dataclass(frozen=True, slots=True)
class Group:
    key: str
    figure: Figure


def by_calendar(
    spans: Sequence[Span], windows: Sequence[tuple[str, dt.datetime, dt.datetime]], reader_member_id: uuid.UUID | None
) -> list[Group]:
    groups: list[Group] = []
    for key, lower, upper in windows:
        inside = [
            replace(span, start=max(span.start, lower), end=min(span.end, upper))
            for span in spans
            if span.start < upper and span.end > lower
        ]
        groups.append(Group(key, figure(inside, reader_member_id)))
    return groups


def by_key[K: Hashable](
    spans: Sequence[Span], key_of: Callable[[Span], K], label: Callable[[K], str], reader_member_id: uuid.UUID | None
) -> list[Group]:
    """Groups by a key of each span (an item, a project, a kind of work), ordered by their label."""
    buckets: dict[K, list[Span]] = {}
    for span in spans:
        buckets.setdefault(key_of(span), []).append(span)
    groups = [Group(label(key), figure(members, reader_member_id)) for key, members in buckets.items()]
    return sorted(groups, key=lambda group: group.key)
