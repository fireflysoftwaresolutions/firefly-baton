"""The work board's pure rules (ADR 0045): the shared card order, the columns, the lanes that only group, and the WIP
limits that warn.

A card's rank is a fractional key over the base-62 digits ``0-9A-Za-z`` compared byte by byte (``COLLATE "C"``): a
new item ranks last (``a`` and ten digits of a counter, from the database), and a move takes a key between its
neighbors' keys, so a reorder writes one row (D150). Columns are the item states, never more (R57.2); lanes by
person, agent or team change the responsible when a card moves between them, lanes by plan, milestone or priority
only group (H5).
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.work.domain.items import ItemState, Priority

DIGITS: Final = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
COLUMNS: Final = (
    ItemState.BACKLOG,
    ItemState.READY,
    ItemState.IN_PROGRESS,
    ItemState.BLOCKED,
    ItemState.IN_REVIEW,
    ItemState.DONE,
    ItemState.CANCELED,
)
COLUMN_LABELS: Final[Mapping[ItemState, str]] = {
    ItemState.BACKLOG: "Backlog",
    ItemState.READY: "Ready",
    ItemState.IN_PROGRESS: "In progress",
    ItemState.BLOCKED: "Blocked",
    ItemState.IN_REVIEW: "In review",
    ItemState.DONE: "Done",
    ItemState.CANCELED: "Canceled",
}
UNKNOWN_PLAN: Final = "unknown"
"""The one lane of a board by plan for every plan the reader may not see and every plan that no longer exists
(D666): its key names no plan, so the lanes show neither how many such plans there are nor when they were made."""


def _midpoint(low: str, high: str | None) -> str:
    """A key strictly between ``low`` and ``high`` (``None``: past every key), as short as it can be."""
    zero = DIGITS[0]
    if high is not None:
        shared = 0
        while shared < len(high) and (low[shared] if shared < len(low) else zero) == high[shared]:
            shared += 1
        if shared > 0:
            return high[:shared] + _midpoint(low[shared:], high[shared:])
    digit_low = DIGITS.index(low[0]) if low else 0
    digit_high = DIGITS.index(high[0]) if high else len(DIGITS)
    if digit_high - digit_low > 1:
        return DIGITS[(digit_low + digit_high + 1) // 2]
    if high is not None and len(high) > 1:
        return high[:1]
    return DIGITS[digit_low] + _midpoint(low[1:], None)


def rank_between(low: str | None, high: str | None) -> str:
    """The rank of a card placed between two neighbors (``None``: no neighbor on that side)."""
    if low is not None and high is not None and not low < high:
        raise ValidationFailed("The neighbors of a move are out of order.", errors=[("/after", "out of order")])
    if any(c not in DIGITS for c in (low or "") + (high or "")):
        raise ValueError("a board rank is made of base-62 digits")
    key = _midpoint(low or "", high)
    if (low is not None and not low < key) or (high is not None and not key < high):
        raise ValidationFailed("No rank fits between these neighbors.", errors=[("/after", "no room")])
    return key


class LaneBy(StrEnum):
    NONE = "none"
    PERSON = "person"
    AGENT = "agent"
    TEAM = "team"
    PLAN = "plan"
    MILESTONE = "milestone"
    PRIORITY = "priority"

    @property
    def assigns(self) -> bool:
        """A move between these lanes changes the responsible (R57.7); the others only group (H5)."""
        return self in (LaneBy.PERSON, LaneBy.AGENT, LaneBy.TEAM)


@dataclass(frozen=True, slots=True)
class Placed:
    """What the board knows of a card to place it: its column, rank and the keys of its lanes."""

    id: uuid.UUID
    state: ItemState
    rank: str
    member_id: uuid.UUID | None = None
    agent_id: uuid.UUID | None = None
    team_id: uuid.UUID | None = None
    plan_id: uuid.UUID | None = None
    milestone_id: uuid.UUID | None = None
    priority: Priority = Priority.NORMAL


def lane_key(card: Placed, by: LaneBy, seen_plans: Collection[uuid.UUID] = frozenset()) -> str:
    """The lane a card falls in: ``all``, ``unassigned``, or the id (a priority's name) of what groups it; by plan,
    a plan outside ``seen_plans`` (hidden from the reader, or gone) falls in the ``unknown`` lane."""
    match by:
        case LaneBy.NONE:
            return "all"
        case LaneBy.PERSON:
            return str(card.member_id) if card.member_id is not None else "unassigned"
        case LaneBy.AGENT:
            return str(card.agent_id) if card.agent_id is not None else "unassigned"
        case LaneBy.TEAM:
            return str(card.team_id) if card.team_id is not None else "unassigned"
        case LaneBy.PLAN:
            if card.plan_id is None:
                return "unassigned"
            return str(card.plan_id) if card.plan_id in seen_plans else UNKNOWN_PLAN
        case LaneBy.MILESTONE:
            return str(card.milestone_id) if card.milestone_id is not None else "unassigned"
        case LaneBy.PRIORITY:
            return card.priority.value


@dataclass(slots=True)
class Cell:
    state: ItemState
    cards: list[Placed] = field(default_factory=list[Placed])

    @property
    def count(self) -> int:
        return len(self.cards)


@dataclass(slots=True)
class Lane:
    key: str
    cells: dict[ItemState, Cell]

    @property
    def count(self) -> int:
        return sum(cell.count for cell in self.cells.values())


def group(
    cards: Iterable[Placed],
    by: LaneBy,
    columns: Sequence[ItemState],
    *,
    seen_plans: Collection[uuid.UUID] = frozenset(),
) -> list[Lane]:
    """The board's lanes with their cells, cards in rank order then id; lane order is the caller's (by name). By
    plan, only the plans in ``seen_plans`` get their own lane: the cards of every other plan share the ``unknown``
    lane."""
    lanes: dict[str, Lane] = {}
    for card in sorted(cards, key=lambda c: (c.rank, c.id)):
        if card.state not in columns:
            continue
        key = lane_key(card, by, seen_plans)
        lane = lanes.get(key)
        if lane is None:
            lane = lanes[key] = Lane(key, {state: Cell(state) for state in columns})
        lane.cells[card.state].cards.append(card)
    if not lanes:
        # Every card has a priority, so a board by priority, like one in no lanes, has no lane for nobody.
        key = "all" if by in (LaneBy.NONE, LaneBy.PRIORITY) else "unassigned"
        lanes[key] = Lane(key, {state: Cell(state) for state in columns})
    return list(lanes.values())


@dataclass(frozen=True, slots=True)
class WipCheck:
    limit: int
    count: int

    @property
    def over(self) -> bool:
        return self.count > self.limit


def wip_after_move(limit: int | None, count_before: int) -> WipCheck | None:
    """A move into a column at or over its limit still moves (D140): the warning names the count with the card."""
    if limit is None:
        return None
    check = WipCheck(limit, count_before + 1)
    return check if check.count > limit else None


def wip_warning(state: ItemState, check: WipCheck) -> str:
    return f"{COLUMN_LABELS[state]} is over its limit of {check.limit}."


def neighbors(
    column: Sequence[Placed], moving: uuid.UUID, *, after: uuid.UUID | None, before: uuid.UUID | None
) -> tuple[str | None, str | None]:
    """The ranks a card moved ``after`` or ``before`` another of the column sits between."""
    others = [card for card in sorted(column, key=lambda c: (c.rank, c.id)) if card.id != moving]
    ids = [card.id for card in others]
    if after is not None:
        if after not in ids:
            raise ValidationFailed("after names a card of the column.", errors=[("/after", "not in the column")])
        at = ids.index(after)
        return others[at].rank, others[at + 1].rank if at + 1 < len(others) else None
    if before is not None:
        if before not in ids:
            raise ValidationFailed("before names a card of the column.", errors=[("/before", "not in the column")])
        at = ids.index(before)
        return (others[at - 1].rank if at > 0 else None), others[at].rank
    return None, None
