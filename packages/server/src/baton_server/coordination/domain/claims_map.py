"""The claims map of one source (getClaimsMap, OQ-8, ADR 0046), built from records only: the live claims of the
source and the paths the journal names as edited, committed or moved in the last 30 days. baton never reads the
files.

The tree starts below a root (``under``; the source's root by default) and goes ``depth`` levels down. A claim sits
on the node its pattern names:

- a literal pattern (``src/api/users.py``) on that path, a file unless something lies below it;
- a pattern that is a directory and everything under it (``src/api/**``) on that directory;
- any other pattern (``src/**/*.sql``, ``src/*/x.py``) on a node of its own, of kind ``pattern``, under its deepest
  literal directory.

A claim with several patterns sits on each of their nodes. Nodes come in path order (by key segments, so a
directory's children come before a sibling that sorts after it as text), a page at a time; each node counts its
direct children, loaded or not, so the deepest nodes say how much lies below them. A directory's last touch is the
latest touch below it; who touched it comes from the last day only (ADR 0046).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from baton_protocol.paths import SEGMENT_WILDCARD, keys_overlap
from baton_server.coordination.domain.claims import Claim, ClaimState, ResourceKind
from baton_server.shared.kernel.attribution import Attribution

MAX_DEPTH = 10
DEFAULT_DEPTH = 3
WINDOW = dt.timedelta(days=30)
"""How far back journaled paths count (``ClaimsMap.built_from``)."""
RECENT = dt.timedelta(hours=24)
"""How far back ``recently_touched_by`` looks."""
BUILT_FROM = "claims and journaled paths of the last 30 days"

type Key = tuple[str, ...]


class NodeKind(StrEnum):
    DIR = "dir"
    FILE = "file"
    PATTERN = "pattern"


@dataclass(frozen=True, slots=True)
class TouchedPath:
    """Journaled paths of the source grouped under one key, truncated some levels below the root: ``key`` and
    ``path`` are the group's comparison key and display path (segments joined by ``/``), ``last_at`` its latest
    touch, ``deeper`` whether some path of the group continues below ``key``, and ``recent_at`` and ``recent_by``
    the latest touch of the last day and who made it."""

    key: str
    path: str
    last_at: dt.datetime
    deeper: bool = False
    recent_at: dt.datetime | None = None
    recent_by: Attribution | None = None


@dataclass(frozen=True, slots=True)
class MapNode:
    key: Key
    path: str
    kind: NodeKind
    claims: tuple[Claim, ...]
    children: int
    touched_at: dt.datetime | None = None
    recent_at: dt.datetime | None = None
    recent_by: Attribution | None = None


@dataclass(frozen=True, slots=True)
class MapPage:
    nodes: tuple[MapNode, ...]
    next_after: str | None
    """The cursor key of the page's last node when more follow (:func:`node_cursor`)."""
    root_claims: tuple[Claim, ...] = ()
    """The live claims whose pattern covers the root or overlaps it from above, which no node under the root shows
    (D188), in the order of ``claims``."""


@dataclass(slots=True)
class _Node:
    path: str
    pattern: bool = False
    directory: bool = False
    claims: list[Claim] = field(default_factory=list[Claim])


def node_cursor(node: MapNode) -> str:
    """The cursor key of a node: its key segments joined by ``/`` (no segment holds a ``/``)."""
    return "/".join(node.key)


def _place(written: str, key: Key) -> tuple[Key, list[str], NodeKind | None]:
    """Where one pattern of a claim sits: its node's key, display segments and kind (None: file or directory, as
    the tree decides)."""
    segments = written.split("/")
    keyed = key[: len(segments)]
    literal = not any("*" in segment for segment in segments)
    if literal:
        return keyed, segments, None
    if segments[-1] == "**" and not any("*" in segment for segment in segments[:-1]) and len(segments) > 1:
        return keyed[:-1], segments[:-1], NodeKind.DIR
    return keyed, segments, NodeKind.PATTERN


def _parent(key: Key, pattern: bool) -> Key:
    if pattern:
        literal: list[str] = []
        for segment in key:
            if "*" in segment:
                break
            literal.append(segment)
        return tuple(literal)
    return key[:-1]


def _level(key: Key, pattern: bool, root: Key) -> int:
    """How many levels below the root the node is; 0 or less when it is not below it."""
    parent = _parent(key, pattern)
    if parent[: len(root)] != root:
        return 0
    return len(parent) + 1 - len(root)


def _live(claim: Claim, now: dt.datetime) -> bool:
    if claim.state is ClaimState.WAITING:
        return claim.wait_until is None or claim.wait_until > now
    return claim.live(now)


def build_map(
    *,
    root: Key,
    depth: int,
    claims: Iterable[Claim],
    touched: Sequence[TouchedPath],
    now: dt.datetime,
    after: str | None,
    limit: int,
    cut_after: str | None = None,
) -> MapPage:
    """The page of nodes after ``after`` (a :func:`node_cursor` key), at most ``limit``. ``claims`` are the source's
    path claims (ended and due ones are left out here); ``touched`` comes truncated at least ``depth + 1`` levels
    below the root, so the deepest nodes can count their children. ``cut_after`` is the last group of a journal read
    that stopped at its limit (:func:`cut_touched`): the page shows nothing after it, since the read never reached
    there, and when it is not full the next page starts right after that group, so no folder is skipped."""
    if not 1 <= depth <= MAX_DEPTH:
        raise ValueError(f"the depth is 1 to {MAX_DEPTH}")
    nodes: dict[Key, _Node] = {}

    def node(key: Key, path: str) -> _Node:
        found = nodes.get(key)
        if found is None:
            found = nodes[key] = _Node(path)
        return found

    def ancestors(key: Key, segments: Sequence[str], pattern: bool) -> None:
        parent = _parent(key, pattern)
        for size in range(len(root) + 1, len(parent) + 1):
            if size - len(root) <= depth + 1:
                node(parent[:size], "/".join(segments[:size])).directory = True

    over_root: list[Claim] = []
    for claim in claims:
        if claim.kind is not ResourceKind.PATH or not _live(claim, now):
            continue
        placed = False
        above = False
        for claimed in claim.patterns:
            key, segments, kind = _place(claimed.text, claimed.key)
            pattern = kind is NodeKind.PATTERN
            level = _level(key, pattern, root)
            if level < 1:
                above = above or keys_overlap(claimed.key, (*root, SEGMENT_WILDCARD))
                continue
            placed = True
            ancestors(key, segments, pattern)
            if level > depth + 1:
                continue
            found = node(key, "/".join(segments))
            found.pattern = pattern
            found.directory = found.directory or kind is NodeKind.DIR
            if level <= depth and claim not in found.claims:
                found.claims.append(claim)
        if above and not placed:
            over_root.append(claim)
    rows: list[tuple[Key, TouchedPath]] = []
    for row in touched:
        key, segments = tuple(row.key.split("/")), row.path.split("/")
        if _level(key, False, root) < 1:
            continue
        rows.append((key, row))
        ancestors(key, segments, False)
        found = node(key, row.path)
        found.directory = found.directory or row.deeper
    children: dict[Key, int] = {}
    for key, found in nodes.items():
        parent = _parent(key, found.pattern)
        children[parent] = children.get(parent, 0) + 1
    shown = sorted((key, found) for key, found in nodes.items() if _level(key, found.pattern, root) <= depth)
    if after is not None:
        start = tuple(after.split("/"))
        shown = [(key, found) for key, found in shown if key > start]
    if cut_after is not None:
        end = tuple(cut_after.split("/"))
        shown = [(key, found) for key, found in shown if key <= end]
    page: list[MapNode] = []
    for key, found in shown[:limit]:
        below = [row for row_key, row in rows if not found.pattern and row_key[: len(key)] == key]
        recent = max(
            (row for row in below if row.recent_at is not None), key=lambda r: r.recent_at or now, default=None
        )
        kind = (
            NodeKind.PATTERN if found.pattern else NodeKind.DIR if found.directory or key in children else NodeKind.FILE
        )
        page.append(
            MapNode(
                key=key,
                path=found.path,
                kind=kind,
                claims=tuple(found.claims),
                children=children.get(key, 0),
                touched_at=max((row.last_at for row in below), default=None),
                recent_at=recent.recent_at if recent is not None else None,
                recent_by=recent.recent_by if recent is not None else None,
            )
        )
    if len(shown) > limit and page:
        next_after: str | None = node_cursor(page[-1])
    else:
        next_after = cut_after
    return MapPage(tuple(page), next_after, tuple(over_root))


def cut_touched(rows: Sequence[TouchedPath], limit: int) -> tuple[list[TouchedPath], str | None]:
    """A journal read asked for ``limit + 1`` groups: the first ``limit`` and, when more came back, the key of the
    last group kept, where the page stops (``build_map``'s ``cut_after``)."""
    if len(rows) <= limit:
        return list(rows), None
    kept = list(rows[:limit])
    return kept, kept[-1].key if kept else None
