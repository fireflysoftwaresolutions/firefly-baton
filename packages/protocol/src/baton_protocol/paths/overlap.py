"""The overlap decision procedure of docs/architecture/claims.md, and coverage of a concrete path.

Keys are tuples of segments. A segment is ``**`` (zero or more whole segments) or a glob of literal characters
and ``*`` (zero or more characters other than ``/``). The two overlap programs are the memoized dynamic programs of
the claims document, computed bottom up so that no input can exhaust the interpreter's recursion limit, and the
segment program asks the character program only for pairs whose remainder already overlaps.

Coverage tests one pattern against many concrete paths (every path of a check against the patterns filed under its
ancestors), so a pattern is compiled once into a test of a path (``_coverage``, kept for the most recent patterns).
The test is the greedy match of the glob languages: a pattern split at its ``**`` segments is a run of fixed-length
groups of segment globs, and a glob split at its ``*`` is a run of literal parts. The first group or part must start
the path or segment and the last must end it; each one between them is placed at its leftmost match after the one
before, which leaves the most room to those after it, so a match exists exactly when this placement succeeds. The
cost is linear in the path for each group, whatever the pattern.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache

SEGMENT_WILDCARD = "**"
COMPILED_PATTERNS = 4096
"""How many patterns keep their compiled coverage test (the most recently used ones)."""

SegmentTest = Callable[[str], bool]
PathTest = Callable[[tuple[str, ...]], bool]


def globs_overlap(s: str, t: str) -> bool:
    """True when some non-empty segment string matches both globs (``*`` = any run of characters)."""
    if "*" not in s and "*" not in t:
        return s == t
    n, m = len(s), len(t)
    # row[j] holds g(i + 1, j) while row i is computed; g(n, m) is True.
    below = [False] * (m + 1)
    below[m] = True
    for j in range(m - 1, -1, -1):
        below[j] = t[j] == "*" and below[j + 1]
    for i in range(n - 1, -1, -1):
        current = [False] * (m + 1)
        current[m] = s[i] == "*" and below[m]
        for j in range(m - 1, -1, -1):
            if s[i] == "*":
                value = below[j] or current[j + 1]
            elif t[j] == "*":
                value = current[j + 1] or below[j]
            else:
                value = s[i] == t[j] and below[j + 1]
            current[j] = value
        below = current
    return below[0]


def keys_overlap(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    """True when some path matches both segment patterns ``a`` and ``b`` (``**`` = any number of segments)."""
    n, m = len(a), len(b)
    glob_cache: dict[tuple[str, str], bool] = {}

    def segments_overlap(s: str, t: str) -> bool:
        pair = (s, t)
        known = glob_cache.get(pair)
        if known is None:
            known = globs_overlap(s, t)
            glob_cache[pair] = known
        return known

    below = [False] * (m + 1)
    below[m] = True
    for j in range(m - 1, -1, -1):
        below[j] = b[j] == SEGMENT_WILDCARD and below[j + 1]
    for i in range(n - 1, -1, -1):
        current = [False] * (m + 1)
        current[m] = a[i] == SEGMENT_WILDCARD and below[m]
        for j in range(m - 1, -1, -1):
            if a[i] == SEGMENT_WILDCARD or b[j] == SEGMENT_WILDCARD:
                current[j] = below[j] or current[j + 1]
            else:
                current[j] = below[j + 1] and segments_overlap(a[i], b[j])
        below = current
    return below[0]


def glob_matches(glob: str, text: str) -> bool:
    """True when the literal segment ``text`` matches ``glob``; characters of ``text`` are never wildcards."""
    return _segment_test(glob)(text)


def covers(pattern_key: tuple[str, ...], path_key: tuple[str, ...]) -> bool:
    """True when the concrete path is covered by the pattern key.

    A path pattern's key ends with ``**`` (the coverage closure), so a pattern that covers a path also covers every
    path under it; a branch pattern's key has no closure and covers only the branches it matches. The path's
    segments are literal text: a file named ``a*b`` or ``**`` is not a wildcard.
    """
    return _coverage(pattern_key)(path_key)


def _segment_test(glob: str) -> SegmentTest:
    """The test of one literal segment against ``glob``: its literal parts between the ``*`` found in order, the first
    at the start and the last at the end, each one between them at its leftmost place after the one before."""
    if "*" not in glob:
        return glob.__eq__
    parts = glob.split("*")
    first, last = parts[0], parts[-1]
    inner = tuple(part for part in parts[1:-1] if part)
    least = len(first) + len(last) + sum(len(part) for part in inner)
    if not inner:
        if least == 0:
            return _any_segment
        return lambda text: len(text) >= least and text.startswith(first) and text.endswith(last)
    start = len(first)
    end_cut = len(last)

    def test(text: str) -> bool:
        if len(text) < least or not text.startswith(first) or not text.endswith(last):
            return False
        position, end = start, len(text) - end_cut
        for part in inner:
            found = text.find(part, position, end)
            if found < 0:
                return False
            position = found + len(part)
        return True

    return test


def _any_segment(text: str) -> bool:
    return True


class _Group:
    """A run of segment globs between two ``**`` (or an end of the key): it matches as many segments as it has
    globs, each segment by its glob."""

    __slots__ = ("literal", "size", "tests")

    def __init__(self, globs: tuple[str, ...]) -> None:
        self.size = len(globs)
        self.literal: tuple[str, ...] | None = None if any("*" in glob for glob in globs) else globs
        self.tests = tuple(_segment_test(glob) for glob in globs)

    def at(self, path: tuple[str, ...], start: int) -> bool:
        """Whether the group matches the ``size`` segments of ``path`` from ``start`` (``path`` holds them)."""
        if self.literal is not None:
            return path[start : start + self.size] == self.literal
        if self.size == 1:
            return self.tests[0](path[start])
        return all(test(segment) for test, segment in zip(self.tests, path[start : start + self.size], strict=True))

    def find(self, path: tuple[str, ...], start: int, end: int) -> int:
        """The leftmost place at or after ``start`` where the group matches inside ``path[start:end]``; -1 when none."""
        if self.size == 1:
            if self.literal is not None:
                try:
                    return path.index(self.literal[0], start, end)
                except ValueError:
                    return -1
            test = self.tests[0]
            for place in range(start, end):
                if test(path[place]):
                    return place
            return -1
        for place in range(start, end - self.size + 1):
            if self.at(path, place):
                return place
        return -1


@lru_cache(maxsize=COMPILED_PATTERNS)
def _coverage(pattern_key: tuple[str, ...]) -> PathTest:
    """The compiled coverage test of a pattern key (module docstring): its head group starts the path, its tail
    group ends it, and each group between two ``**`` is placed at its leftmost match after the group before."""
    if SEGMENT_WILDCARD not in pattern_key:
        whole = _Group(pattern_key)
        if whole.literal is not None:
            return pattern_key.__eq__
        return lambda path: len(path) == whole.size and whole.at(path, 0)
    runs: list[list[str]] = [[]]
    for segment in pattern_key:
        if segment == SEGMENT_WILDCARD:
            runs.append([])
        else:
            runs[-1].append(segment)
    head, tail = _Group(tuple(runs[0])), _Group(tuple(runs[-1]))
    inner = tuple(_Group(tuple(run)) for run in runs[1:-1] if run)
    least = head.size + tail.size + sum(group.size for group in inner)
    if not inner and not tail.size:
        if head.literal is not None:
            prefix, size = head.literal, head.size
            return lambda path: path[:size] == prefix
        if head.size == 1:
            first = head.tests[0]
            return lambda path: len(path) >= 1 and first(path[0])
        return lambda path: len(path) >= least and head.at(path, 0)

    def test(path: tuple[str, ...]) -> bool:
        length = len(path)
        if length < least or not head.at(path, 0) or not tail.at(path, length - tail.size):
            return False
        position, end = head.size, length - tail.size
        for group in inner:
            found = group.find(path, position, end)
            if found < 0:
                return False
            position = found + group.size
        return True

    return test
