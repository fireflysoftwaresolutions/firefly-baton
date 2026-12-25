"""Properties 1 to 7 of docs/architecture/claims.md ("Properties to test"), against a brute-force oracle.

The oracle enumerates every path up to depth 4 over a witness alphabet and matches it with an independent
recursive matcher (fnmatch per segment). The witness alphabet holds a string for every glob of the segment
alphabet and for every pair of those globs that overlap, so a common path exists in it whenever one exists at
all; a common path needs at most one segment per non-wildcard segment of the two patterns, so pairs with at most
four such segments together are decided exactly by paths of depth 4.
"""

import fnmatch
import itertools
import unicodedata
from functools import cache

from hypothesis import given, settings
from hypothesis import strategies as st

from baton_protocol.paths import ancestor_keys, covers, glob_matches, keys_overlap, parse_pattern, path_key

SEGMENTS = ("a", "b", "*", "a*", "*b", "*.py", "**", "x.py", "ab", "*a*")
WITNESSES = ("a", "b", "ab", ".py", "x.py", "a.py")
PATHS = tuple(path for depth in range(1, 5) for path in itertools.product(WITNESSES, repeat=depth))


def oracle_matches(pattern: tuple[str, ...], path: tuple[str, ...]) -> bool:
    """True when the path matches the segment pattern ('**' = any number of whole segments)."""
    if not pattern:
        return not path
    head, rest = pattern[0], pattern[1:]
    if head == "**":
        return any(oracle_matches(rest, path[cut:]) for cut in range(len(path) + 1))
    return bool(path) and fnmatch.fnmatchcase(path[0], head) and oracle_matches(rest, path[1:])


@cache
def oracle_cover(pattern: tuple[str, ...]) -> frozenset[int]:
    """Indexes of the oracle paths the pattern covers (its matches and everything under them)."""
    closed = pattern if pattern[-1] == "**" else (*pattern, "**")
    return frozenset(index for index, path in enumerate(PATHS) if oracle_matches(closed, path))


def non_wildcard(pattern: tuple[str, ...]) -> int:
    return sum(1 for segment in pattern if segment != "**")


patterns = st.lists(st.sampled_from(SEGMENTS), min_size=1, max_size=3).map(tuple)
pairs = st.tuples(patterns, patterns).filter(lambda pair: non_wildcard(pair[0]) + non_wildcard(pair[1]) <= 4)


def to_key(segments: tuple[str, ...]) -> tuple[str, ...]:
    return parse_pattern("/".join(segments)).key


def test_every_pair_of_short_patterns_agrees_with_the_oracle() -> None:
    short = [p for size in (1, 2) for p in itertools.product(SEGMENTS, repeat=size)]
    for a, b in itertools.product(short, repeat=2):
        expected = bool(oracle_cover(a) & oracle_cover(b))
        assert keys_overlap(to_key(a), to_key(b)) is expected, (a, b)


@settings(max_examples=400, deadline=None)
@given(pairs)
def test_soundness_and_completeness_of_overlap(pair: tuple[tuple[str, ...], tuple[str, ...]]) -> None:
    a, b = pair
    assert keys_overlap(to_key(a), to_key(b)) is bool(oracle_cover(a) & oracle_cover(b))


@settings(max_examples=300, deadline=None)
@given(pairs)
def test_branch_patterns_overlap_exactly_without_the_coverage_closure(
    pair: tuple[tuple[str, ...], tuple[str, ...]],
) -> None:
    a, b = pair
    common = any(oracle_matches(a, path) and oracle_matches(b, path) for path in PATHS)
    branch_a = parse_pattern("/".join(a), branch=True).key
    branch_b = parse_pattern("/".join(b), branch=True).key
    assert keys_overlap(branch_a, branch_b) is common


@given(patterns, patterns)
def test_overlap_is_symmetric(a: tuple[str, ...], b: tuple[str, ...]) -> None:
    assert keys_overlap(to_key(a), to_key(b)) == keys_overlap(to_key(b), to_key(a))


@given(patterns)
def test_every_pattern_overlaps_itself(a: tuple[str, ...]) -> None:
    assert keys_overlap(to_key(a), to_key(a))


@given(patterns, st.lists(st.sampled_from(WITNESSES), min_size=1, max_size=3), st.sampled_from(WITNESSES))
def test_coverage_is_monotonic(pattern: tuple[str, ...], path: list[str], child: str) -> None:
    key = to_key(pattern)
    if covers(key, tuple(path)):
        assert covers(key, (*path, child))


@given(patterns, st.lists(st.sampled_from(WITNESSES), min_size=1, max_size=4))
def test_covers_agrees_with_the_oracle(pattern: tuple[str, ...], path: list[str]) -> None:
    closed = pattern if pattern[-1] == "**" else (*pattern, "**")
    assert covers(to_key(pattern), tuple(path)) is oracle_matches(closed, tuple(path))


raw_globs = st.text(alphabet="ab*.", min_size=1, max_size=6).filter(lambda glob: glob != "**")
raw_keys = st.lists(st.one_of(st.just("**"), raw_globs), min_size=0, max_size=6).map(tuple)
"""Stored keys as ``covers`` meets them: with or without the closure, ``**`` anywhere and repeated, globs with
several ``*``: path keys and branch keys alike."""
literal_segments = st.text(alphabet="ab*.", min_size=0, max_size=6)
"""Segments of a path or branch key: literal text, so a ``*`` in it is a character, never a wildcard."""


@settings(max_examples=2000, deadline=None)
@given(raw_keys, st.lists(literal_segments, min_size=0, max_size=6).map(tuple))
def test_covers_agrees_with_the_oracle_on_any_stored_key(key: tuple[str, ...], path: tuple[str, ...]) -> None:
    assert covers(key, path) is oracle_matches(key, path)


@settings(max_examples=2000, deadline=None)
@given(
    st.lists(st.sampled_from(("**", "a", "b", "*", "a*")), min_size=0, max_size=6).map(tuple),
    st.lists(st.sampled_from(("a", "b", "ab")), min_size=0, max_size=6).map(tuple),
)
def test_covers_agrees_with_the_oracle_where_segments_often_match(key: tuple[str, ...], path: tuple[str, ...]) -> None:
    """Few segment values, so a group of a key matches some segment of a path often, before and after another."""
    assert covers(key, path) is oracle_matches(key, path)


def test_a_group_after_a_segment_wildcard_is_found_after_the_head_never_in_it() -> None:
    assert covers(("a", "**", "a", "**"), ("a", "a")) is True
    assert covers(("a", "**", "a", "**"), ("a", "b")) is False


@settings(max_examples=2000, deadline=None)
@given(st.text(alphabet="ab*", min_size=1, max_size=10), st.text(alphabet="ab*", min_size=0, max_size=10))
def test_a_glob_matches_a_literal_segment_as_fnmatch_does(glob: str, text: str) -> None:
    assert glob_matches(glob, text) is fnmatch.fnmatchcase(text, glob)


@given(patterns, st.lists(st.sampled_from(WITNESSES), min_size=1, max_size=4))
def test_the_prefix_key_of_a_covering_pattern_is_an_ancestor_of_the_path(
    pattern: tuple[str, ...], path: list[str]
) -> None:
    parsed = parse_pattern("/".join(pattern))
    if covers(parsed.key, tuple(path)):
        assert parsed.prefix_key in ancestor_keys(tuple(path))


# Dotless i (U+0131) is left out: its upper case I folds to i, a different letter, under any full case folding.
case_letters = st.sampled_from("aAbBßẞéÉöÖIİǅǆǄΣσς")  # noqa: RUF001 (Greek sigmas on purpose)
words = st.text(case_letters, min_size=1, max_size=6)


@given(st.lists(words, min_size=1, max_size=3))
def test_normalization_is_idempotent(segments: list[str]) -> None:
    once = parse_pattern("/".join(segments))
    twice = parse_pattern(once.pattern)
    assert twice.pattern == once.pattern
    assert twice.pattern_key == once.pattern_key


@given(st.lists(words, min_size=1, max_size=3))
def test_case_and_unicode_variants_share_a_key(segments: list[str]) -> None:
    written = "/".join(segments)
    variants = [
        written,
        written.upper(),
        written.lower(),
        written.swapcase(),
        unicodedata.normalize("NFD", written),
        unicodedata.normalize("NFD", written.upper()),
    ]
    keys = {parse_pattern(variant).pattern_key for variant in variants}
    assert len(keys) == 1, keys
    assert path_key(unicodedata.normalize("NFC", written)) == parse_pattern(written).key[:-1]
