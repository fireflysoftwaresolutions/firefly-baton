"""The board's pure rules (ADR 0045): ranks between neighbors in byte order, lanes that group cards in rank order,
the neighbors of a move, and WIP limits that warn once a column is at its limit."""

import uuid

import pytest
from hypothesis import given
from hypothesis import strategies as st

from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.work.domain.board import (
    DIGITS,
    LaneBy,
    Placed,
    group,
    neighbors,
    rank_between,
    wip_after_move,
    wip_warning,
)
from baton_server.work.domain.items import ItemState, Priority

ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
keys = st.text(alphabet=DIGITS, min_size=1, max_size=12).filter(lambda key: not key.endswith("0"))


def test_a_rank_falls_between_the_database_keys_of_two_neighbors() -> None:
    low, high = "a0000000011", "a0000000012"
    key = rank_between(low, high)
    assert low < key < high
    assert rank_between(None, "a0000000001") < "a0000000001"
    assert rank_between("a000000000z", None) > "a000000000z"


@given(keys, keys)
def test_any_two_distinct_ranks_have_one_between_them(first: str, second: str) -> None:
    low, high = sorted((first, second))
    if low == high:
        return
    key = rank_between(low, high)
    assert low < key < high
    assert set(key) <= set(DIGITS)


def test_neighbors_out_of_order_are_refused() -> None:
    with pytest.raises(ValidationFailed):
        rank_between("b", "a")


def card(n: int, state: ItemState, rank: str, *, member: uuid.UUID | None = None) -> Placed:
    return Placed(uuid.UUID(int=n), state, rank, member_id=member, priority=Priority.HIGH if n % 2 else Priority.LOW)


def test_lanes_group_cards_per_person_in_rank_order_and_columns_are_states() -> None:
    cards = [
        card(1, ItemState.READY, "a3", member=ANA),
        card(2, ItemState.READY, "a1", member=ANA),
        card(3, ItemState.IN_PROGRESS, "a2"),
        card(4, ItemState.CANCELED, "a0"),
    ]
    lanes = group(cards, LaneBy.PERSON, [ItemState.READY, ItemState.IN_PROGRESS])
    by_key = {lane.key: lane for lane in lanes}
    assert set(by_key) == {str(ANA), "unassigned"}
    assert [c.id.int for c in by_key[str(ANA)].cells[ItemState.READY].cards] == [2, 1]
    assert [c.id.int for c in by_key["unassigned"].cells[ItemState.IN_PROGRESS].cards] == [3]
    assert by_key["unassigned"].count == 1
    by_priority = {lane.key: lane.count for lane in group(cards, LaneBy.PRIORITY, [ItemState.READY])}
    assert by_priority == {"high": 1, "low": 1}


def test_lanes_by_plan_milestone_or_priority_only_group_and_by_person_assigns() -> None:
    assert [by.assigns for by in LaneBy] == [False, True, True, True, False, False, False]


def test_an_empty_board_has_one_lane_with_empty_cells() -> None:
    [lane] = group([], LaneBy.NONE, [ItemState.READY])
    assert (lane.key, lane.cells[ItemState.READY].count) == ("all", 0)


def test_an_empty_board_by_priority_has_its_one_lane_and_no_lane_for_nobody() -> None:
    """Every card has a priority, so a board by priority never has an unassigned lane, empty or not."""
    [lane] = group([], LaneBy.PRIORITY, [ItemState.READY])
    assert (lane.key, lane.cells[ItemState.READY].count) == ("all", 0)


def test_a_move_after_or_before_a_card_takes_its_neighbors_ranks() -> None:
    """AC-315 (in part: shared readers, journal, version unchanged): A move in a column takes its neighbors' ranks."""
    column = [card(1, ItemState.READY, "a1"), card(2, ItemState.READY, "a2"), card(3, ItemState.READY, "a3")]
    moving = uuid.UUID(int=3)
    assert neighbors(column, moving, after=uuid.UUID(int=1), before=None) == ("a1", "a2")
    assert neighbors(column, moving, after=None, before=uuid.UUID(int=1)) == (None, "a1")
    assert neighbors(column, moving, after=uuid.UUID(int=2), before=None) == ("a2", None)
    with pytest.raises(ValidationFailed):
        neighbors(column, moving, after=uuid.UUID(int=9), before=None)


def test_a_column_at_its_limit_warns_with_the_count_including_the_moved_card() -> None:
    assert wip_after_move(3, 2) is None
    check = wip_after_move(3, 3)
    assert check is not None
    assert (check.limit, check.count) == (3, 4)
    assert wip_warning(ItemState.IN_PROGRESS, check) == "In progress is over its limit of 3."
    assert wip_after_move(None, 50) is None
