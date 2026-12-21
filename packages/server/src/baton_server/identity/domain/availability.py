"""A person's capacity, capabilities and away periods, and who may set and see them (ADR 0045 decisions 8 and 9;
R59.5, R59.7, R46.8, D152, D158, H1, F11).

- **Capacity** is the number of open items and steps a person and their agents take on at once (1 to 50, default 5);
  an agent has its own (1 to 20, default 3). The person sets theirs; a lead of a team the person belongs to may set
  it too, and the person is told. An agent's capacity is its person's to set, never a token an agent holds.
- **Capabilities** use the agents' vocabulary. Only the person sets them; the person and the leads of their teams
  read them.
- **Away periods** are calendar days in the person's time zone (a daylight saving change moves no boundary, EC-105),
  up to one year ahead and at most 20 that have not ended. Only the person and an admin set them. Their dates reach
  only readers who share a team or a project with the person; the note only the person and the leads of their teams.
  Journal entries carry the period's id and dates, never the note, which lives in ``texts`` so erasure scrubs it.

Load is never stored: it is counted when read, over the projects the reader may see (``Load``), and nothing is
ordered by it.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from pyfly.domain import AggregateRoot, ValueObject

from baton_server.shared.kernel.errors import Forbidden, ValidationFailed
from baton_server.shared.kernel.events import EntryDraft, TextField

CAPABILITIES_MAX: Final = 20
NOTE_MAX: Final = 200
UPCOMING_MAX: Final = 20

_CAPABILITY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def capabilities_of(values: Iterable[str]) -> tuple[str, ...]:
    """The agents' vocabulary: lowercase words of up to 40 characters, at most 20, no repeats; sorted (D158)."""
    listed = list(values)
    if len(listed) > CAPABILITIES_MAX:
        raise ValidationFailed(
            f"A person lists at most {CAPABILITIES_MAX} capabilities.", errors=[("/capabilities", "too many")]
        )
    if len(set(listed)) != len(listed):
        raise ValidationFailed("Each capability is listed once.", errors=[("/capabilities", "repeated")])
    for index, value in enumerate(listed):
        if not _CAPABILITY.match(value):
            raise ValidationFailed(
                "A capability is a lowercase word: a letter, then letters, digits or underscores (40 at most).",
                errors=[(f"/capabilities/{index}", "pattern")],
            )
    return tuple(sorted(listed))


@dataclass(frozen=True, slots=True)
class ProfileRights(ValueObject):
    """What the caller is to the person whose capacity or capabilities change: the person themself, or a lead of a
    team the person belongs to. The caller resolved both; an agent-held token never reaches here (F11)."""

    is_person: bool
    leads_their_team: bool


def require_capacity_rights(rights: ProfileRights) -> None:
    """The person sets their own capacity; a lead of one of their teams may too, and the person is told (R59.5)."""
    if not (rights.is_person or rights.leads_their_team):
        raise Forbidden("Only the person or a lead of a team they belong to sets their capacity.")


def require_capabilities_rights(rights: ProfileRights) -> None:
    """Capabilities are the person's own: a lead reads them and never sets them (H1, D158)."""
    if not rights.is_person:
        raise Forbidden("Only the person sets their own capabilities.")


def capacity_event(member_id: uuid.UUID, capacity: int, rights: ProfileRights) -> EntryDraft:
    """``member.capacity_changed``; ``by_lead`` when a lead set it, not the person."""
    return EntryDraft(
        "member.capacity_changed", "member", member_id, {"capacity": capacity, "by_lead": not rights.is_person}
    )


def capabilities_event(member_id: uuid.UUID, capabilities: Sequence[str]) -> EntryDraft:
    return EntryDraft("member.capabilities_changed", "member", member_id, {"capabilities": sorted(capabilities)})


@dataclass(frozen=True, slots=True)
class Viewer(ValueObject):
    """Who reads a person's availability, as the service resolved it (D152). ``shares`` covers a team or a project
    in common; ``leads_their_team`` is a lead of one of the person's teams."""

    is_person: bool = False
    leads_their_team: bool = False
    shares: bool = False

    @property
    def sees_dates(self) -> bool:
        return self.is_person or self.leads_their_team or self.shares

    @property
    def sees_note(self) -> bool:
        return self.is_person or self.leads_their_team

    @property
    def sees_capabilities(self) -> bool:
        return self.is_person or self.leads_their_team


@dataclass(slots=True, eq=False)
class AwayPeriod(AggregateRoot[uuid.UUID]):
    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored period has its id
    member_id: uuid.UUID
    starts_on: dt.date
    ends_on: dt.date
    created_at: dt.datetime
    note_text_id: uuid.UUID | None = None

    @classmethod
    def mark(
        cls,
        *,
        org_id: uuid.UUID,
        period_id: uuid.UUID,
        member_id: uuid.UUID,
        starts_on: dt.date,
        ends_on: dt.date,
        today: dt.date,
        upcoming: int,
        now: dt.datetime,
        note: TextField | None = None,
    ) -> tuple[AwayPeriod, EntryDraft]:
        """A new period; ``today`` is the person's day, ``upcoming`` the periods of theirs that have not ended.

        The entry names the period and its dates; the note travels as a text field, so the entry holds its
        commitment and never its words."""
        if ends_on < starts_on:
            raise ValidationFailed("An away period ends on or after its first day.", errors=[("/ends_on", "before")])
        if ends_on < today:
            raise ValidationFailed("An away period that has ended is not marked.", errors=[("/ends_on", "past")])
        if not _within_a_year(today, ends_on):
            raise ValidationFailed("An away period ends within one year from today.", errors=[("/ends_on", "too far")])
        if upcoming >= UPCOMING_MAX:
            raise ValidationFailed(
                f"A person has at most {UPCOMING_MAX} away periods that have not ended.",
                errors=[("/starts_on", "too many")],
            )
        if note is not None and not 1 <= len(note.text) <= NOTE_MAX:
            raise ValidationFailed(f"A note is 1 to {NOTE_MAX} characters.", errors=[("/note", "length")])
        period = cls(
            org_id=org_id,
            id=period_id,
            member_id=member_id,
            starts_on=starts_on,
            ends_on=ends_on,
            created_at=now,
            note_text_id=note.text_id if note is not None else None,
        )
        return period, EntryDraft(
            "member.away_added",
            "member",
            member_id,
            period.payload(),
            (note,) if note is not None else (),
        )

    def payload(self) -> dict[str, object]:
        return {"period": str(self.id), "starts_on": self.starts_on.isoformat(), "ends_on": self.ends_on.isoformat()}

    def removed(self) -> EntryDraft:
        return EntryDraft("member.away_removed", "member", self.member_id, self.payload())


def _within_a_year(today: dt.date, day: dt.date) -> bool:
    """``day`` falls on or before the same calendar day next year (29 February moves to 28 February)."""
    try:
        limit = today.replace(year=today.year + 1)
    except ValueError:
        limit = today.replace(year=today.year + 1, day=28)
    return day <= limit


@dataclass(frozen=True, slots=True)
class Availability(ValueObject):
    """``Availability``: away now and until when, and the next period after it."""

    away: bool
    until: dt.date | None
    next: tuple[dt.date, dt.date] | None


def availability(periods: Iterable[AwayPeriod], today: dt.date) -> Availability:
    """Away when a period covers ``today``; ``until`` is the last day of the run of periods that covers it (periods
    that touch or overlap count as one absence), and ``next`` the first period that starts after that run."""
    ordered = sorted((p for p in periods if p.ends_on >= today), key=lambda p: (p.starts_on, p.ends_on, str(p.id)))
    until: dt.date | None = None
    for period in ordered:
        if until is None and period.starts_on <= today:
            until = period.ends_on
        elif until is not None and period.starts_on <= until + dt.timedelta(days=1):
            until = max(until, period.ends_on)
    after = until if until is not None else today - dt.timedelta(days=1)
    upcoming = next((p for p in ordered if p.starts_on > after), None)
    return Availability(
        away=until is not None,
        until=until,
        next=(upcoming.starts_on, upcoming.ends_on) if upcoming is not None else None,
    )
