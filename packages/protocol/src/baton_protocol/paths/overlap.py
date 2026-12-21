"""The overlap decision procedure of docs/architecture/claims.md.

Keys are tuples of segments. A segment is ``**`` (zero or more whole segments) or a glob of literal characters
and ``*`` (zero or more characters other than ``/``). Both programs are the memoized dynamic programs of the claims
document, computed bottom up so that no input can exhaust the interpreter's recursion limit, and the segment
program asks the character program only for pairs whose remainder already overlaps.
"""

from __future__ import annotations

SEGMENT_WILDCARD = "**"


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
    if "*" not in glob:
        return glob == text
    n, m = len(glob), len(text)
    below = [False] * (m + 1)
    below[m] = True
    for i in range(n - 1, -1, -1):
        current = [False] * (m + 1)
        star = glob[i] == "*"
        current[m] = star and below[m]
        for j in range(m - 1, -1, -1):
            current[j] = (below[j] or current[j + 1]) if star else (glob[i] == text[j] and below[j + 1])
        below = current
    return below[0]


def covers(pattern_key: tuple[str, ...], path_key: tuple[str, ...]) -> bool:
    """True when the concrete path is covered by the pattern key.

    A pattern key ends with ``**`` (the coverage closure), so a pattern that covers a path also covers every path
    under it. The path's segments are literal text: a file named ``a*b`` or ``**`` is not a wildcard.
    """
    n, m = len(pattern_key), len(path_key)
    below = [False] * (m + 1)
    below[m] = True
    for i in range(n - 1, -1, -1):
        current = [False] * (m + 1)
        wild = pattern_key[i] == SEGMENT_WILDCARD
        current[m] = wild and below[m]
        for j in range(m - 1, -1, -1):
            if wild:
                current[j] = below[j] or current[j + 1]
            else:
                current[j] = below[j + 1] and glob_matches(pattern_key[i], path_key[j])
        below = current
    return below[0]
