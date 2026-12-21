"""claims.md "Properties to test" 18 to 20: part overlap is symmetric and decided by address only, range overlap
matches a cell oracle, and partitions overlap exactly when no shared key disagrees."""

from __future__ import annotations

import itertools
import string

from hypothesis import given
from hypothesis import strategies as st

from baton_server.coordination.domain.resources import (
    DatasetRef,
    Overlap,
    PartSelector,
    datasets_overlap,
    parse_dataset,
    parse_part,
    parts_overlap,
)

COLUMNS = string.ascii_uppercase


def _column_letters(number: int) -> str:
    letters = ""
    while number:
        number, rest = divmod(number - 1, 26)
        letters = COLUMNS[rest] + letters
    return letters


cells = st.tuples(st.integers(1, 30), st.integers(1, 30))
ranges = st.tuples(st.sampled_from(["Summary", "Detail"]), cells, cells)


def range_part(sheet: str, first: tuple[int, int], last: tuple[int, int]) -> PartSelector:
    a1 = f"{_column_letters(first[0])}{first[1]}:{_column_letters(last[0])}{last[1]}"
    return parse_part("range", sheet=sheet, range=a1)


def oracle_cells(sheet: str, first: tuple[int, int], last: tuple[int, int]) -> set[tuple[str, int, int]]:
    columns = range(min(first[0], last[0]), max(first[0], last[0]) + 1)
    rows = range(min(first[1], last[1]), max(first[1], last[1]) + 1)
    return {(sheet, column, row) for column, row in itertools.product(columns, rows)}


parts = st.one_of(
    st.builds(lambda r: range_part(*r), ranges),
    st.builds(lambda s: parse_part("sheet", sheet=s), st.sampled_from(["Summary", "Detail"])),
    st.builds(lambda i: parse_part("heading", id=i), st.sampled_from(["h.1", "h.2"])),
    st.builds(
        lambda p: parse_part("heading", path=p),
        st.lists(st.sampled_from(["Intro", "Europe", "Asia"]), min_size=1, max_size=3),
    ),
    st.builds(lambda p: parse_part("page", pages=p), st.sampled_from(["1", "2-4", "3-9", "10"])),
    st.builds(lambda i: parse_part("slide", id=i), st.sampled_from(["s1", "s2"])),
)


@given(parts, parts)
def test_part_overlap_is_symmetric_and_the_whole_document_overlaps_both(a: PartSelector, b: PartSelector) -> None:
    assert parts_overlap(a, b) is parts_overlap(b, a)
    assert parts_overlap(None, a) is Overlap.CERTAIN
    assert parts_overlap(b, None) is Overlap.CERTAIN


@given(ranges, ranges)
def test_two_ranges_overlap_exactly_when_the_cell_oracle_finds_a_shared_cell(
    a: tuple[str, tuple[int, int], tuple[int, int]], b: tuple[str, tuple[int, int], tuple[int, int]]
) -> None:
    shared = bool(oracle_cells(*a) & oracle_cells(*b))
    assert (parts_overlap(range_part(*a), range_part(*b)) is Overlap.CERTAIN) is shared


pairs = st.dictionaries(st.sampled_from(["region", "date", "tier"]), st.sampled_from(["eu", "us", "x"]), max_size=3)


def dataset(partition: dict[str, str]) -> DatasetRef:
    return parse_dataset("s3://acme", "orders", [{"key": key, "value": value} for key, value in partition.items()])


@given(pairs, pairs, st.sampled_from(["region", "date", "tier"]), st.sampled_from(["eu", "us", "x"]))
def test_partitions_overlap_unless_a_shared_key_disagrees_and_a_new_pair_never_adds_an_overlap(
    a: dict[str, str], b: dict[str, str], key: str, value: str
) -> None:
    disagree = any(a[shared] != b[shared] for shared in a.keys() & b.keys())
    assert datasets_overlap(dataset(a), dataset(b)) is not disagree
    if key not in a and not datasets_overlap(dataset(a), dataset(b)):
        assert not datasets_overlap(dataset({**a, key: value}), dataset(b))
