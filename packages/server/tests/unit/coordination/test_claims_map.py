"""The claims map's tree (getClaimsMap, OQ-8, ADR 0046): claimed and journaled paths of one source below a root, to a
depth, in path order, each node with the claims that sit on it, its last touch and how many children it has."""

import datetime as dt
import uuid
from typing import cast

import pytest

from baton_server.coordination.application.claims_map import TOUCHED_LIMIT, ClaimsMap, MapRequest
from baton_server.coordination.application.ports import TouchedPaths
from baton_server.coordination.application.views import ClaimViews
from baton_server.coordination.domain.claims import ClaimState
from baton_server.coordination.domain.claims_map import (
    MapNode,
    TouchedPath,
    build_map,
    cut_touched,
    node_cursor,
)
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.pagination import PageRequest
from packages.server.tests.unit.coordination.builders import ORG, PROJECT, SOURCE, START, path_claim, session
from packages.server.tests.unit.coordination.fakes import MemoryClaimHistory, MemoryClaims, MemoryItems
from packages.server.tests.unit.coordination.test_claim_service import ANA as ANA_IN_SESSION
from packages.server.tests.unit.shared.clock import FixedClock
from packages.server.tests.web.support import FakeReferences

ANA, BEN = session("ana"), session("ben")
LEA_TOUCH = Attribution(ORG, TrustLevel.DEVICE_HOOK, member_id=uuid.uuid5(uuid.NAMESPACE_URL, "member:lea"))


def touched(
    path: str, minutes_ago: int, *, deeper: bool = False, recent: Attribution | None = None, key: str | None = None
) -> TouchedPath:
    at = START - dt.timedelta(minutes=minutes_ago)
    return TouchedPath(
        key=key or path.lower(),
        path=path,
        last_at=at,
        deeper=deeper,
        recent_at=at if recent else None,
        recent_by=recent,
    )


def shape(nodes: list[MapNode] | tuple[MapNode, ...]) -> list[tuple[str, str, int, int]]:
    return [(node.path, node.kind.value, len(node.claims), node.children) for node in nodes]


def test_claimed_and_touched_paths_make_one_tree_in_path_order() -> None:
    claims = [path_claim(ANA, "src/api/**"), path_claim(BEN, "src/api/users.py")]
    page = build_map(
        root=(),
        depth=3,
        claims=claims,
        touched=[touched("src/api/users.py", 5), touched("docs/guide.md", 60)],
        now=START,
        after=None,
        limit=50,
    )
    assert shape(page.nodes) == [
        ("docs", "dir", 0, 1),
        ("docs/guide.md", "file", 0, 0),
        ("src", "dir", 0, 1),
        ("src/api", "dir", 1, 1),
        ("src/api/users.py", "file", 1, 0),
    ]
    assert page.next_after is None


def test_a_pattern_that_is_not_a_directory_is_its_own_node_under_its_deepest_literal_directory() -> None:
    claim = path_claim(ANA, "src/**/*.sql")
    page = build_map(root=(), depth=3, claims=[claim], touched=[], now=START, after=None, limit=50)
    assert shape(page.nodes) == [("src", "dir", 0, 1), ("src/**/*.sql", "pattern", 1, 0)]
    assert page.nodes[1].claims == (claim,)


def test_nodes_stop_at_the_depth_and_the_deepest_ones_count_their_children() -> None:
    page = build_map(
        root=(),
        depth=1,
        claims=[path_claim(ANA, "src/api/users.py")],
        touched=[touched("src/a.py", 1), touched("src/lib", 2, deeper=True)],
        now=START,
        after=None,
        limit=50,
    )
    assert shape(page.nodes) == [("src", "dir", 0, 3)]


def test_under_names_the_subtree_and_nothing_above_it_shows() -> None:
    page = build_map(
        root=("src", "api"),
        depth=2,
        claims=[path_claim(ANA, "src/api/users.py"), path_claim(BEN, "docs/**")],
        touched=[touched("src/api/v2/routes.py", 3), touched("lib/old/api/notes.md", 4)],
        now=START,
        after=None,
        limit=50,
    )
    assert shape(page.nodes) == [
        ("src/api/users.py", "file", 1, 0),
        ("src/api/v2", "dir", 0, 1),
        ("src/api/v2/routes.py", "file", 0, 0),
    ]


@pytest.mark.parametrize("pattern", ["src/**", "src/api/**", "src/**/*.sql", "**", "src/api"])
def test_a_claim_over_the_root_is_one_of_its_root_claims(pattern: str) -> None:
    over = path_claim(ANA, pattern)
    page = build_map(
        root=("src", "api"),
        depth=2,
        claims=[over, path_claim(BEN, "src/api/users.py"), path_claim(BEN, "docs/**")],
        touched=[touched("src/api/x.sql", 3)],
        now=START,
        after=None,
        limit=50,
    )
    assert page.root_claims == (over,)
    assert all(over not in node.claims for node in page.nodes)


def test_without_a_root_every_claim_sits_on_a_node_and_none_is_a_root_claim() -> None:
    page = build_map(root=(), depth=2, claims=[path_claim(ANA, "**")], touched=[], now=START, after=None, limit=50)
    assert page.root_claims == ()


def test_the_last_touch_of_a_directory_is_the_latest_below_it_and_who_touched_it_comes_from_the_last_day() -> None:
    page = build_map(
        root=(),
        depth=2,
        claims=[],
        touched=[
            touched("src/a.py", 120),
            touched("src/b.py", 30, recent=LEA_TOUCH),
            touched("src/c.py", 10),
        ],
        now=START,
        after=None,
        limit=50,
    )
    src = page.nodes[0]
    assert (src.path, src.touched_at, src.recent_by) == ("src", START - dt.timedelta(minutes=10), LEA_TOUCH)
    assert page.nodes[1].recent_by is None


def test_a_page_ends_at_the_limit_and_the_next_one_starts_right_after_it() -> None:
    rows = [touched(f"d{index}/f.txt", index) for index in range(3)]
    first = build_map(root=(), depth=2, claims=[], touched=rows, now=START, after=None, limit=4)
    assert [node.path for node in first.nodes] == ["d0", "d0/f.txt", "d1", "d1/f.txt"]
    assert first.next_after == node_cursor(first.nodes[-1])
    second = build_map(root=(), depth=2, claims=[], touched=rows, now=START, after=first.next_after, limit=4)
    assert [node.path for node in second.nodes] == ["d2", "d2/f.txt"]
    assert second.next_after is None


def test_path_order_puts_a_directorys_children_before_a_sibling_that_sorts_after_it_as_text() -> None:
    page = build_map(
        root=(), depth=2, claims=[], touched=[touched("a-b/x", 1), touched("a/y", 2)], now=START, after=None, limit=50
    )
    assert [node.path for node in page.nodes] == ["a", "a/y", "a-b", "a-b/x"]


def test_case_variants_of_one_key_are_one_node() -> None:
    claim = path_claim(ANA, "Docs/Guide.md")
    page = build_map(
        root=(), depth=2, claims=[claim], touched=[touched("docs/guide.md", 4)], now=START, after=None, limit=50
    )
    assert shape(page.nodes) == [("Docs", "dir", 0, 1), ("Docs/Guide.md", "file", 1, 0)]


def test_ended_claims_are_not_on_the_map_and_waiting_ones_are() -> None:
    released = path_claim(ANA, "src/a.py", state=ClaimState.RELEASED)
    waiting = path_claim(BEN, "src/a.py", state=ClaimState.WAITING)
    page = build_map(root=(), depth=2, claims=[released, waiting], touched=[], now=START, after=None, limit=50)
    assert page.nodes[1].claims == (waiting,)


@pytest.mark.parametrize("depth", [0, 11])
def test_the_depth_is_one_to_ten(depth: int) -> None:
    with pytest.raises(ValueError, match="depth"):
        build_map(root=(), depth=depth, claims=[], touched=[], now=START, after=None, limit=50)


def _read_after(rows: list[TouchedPath], after: str | None, limit: int) -> list[TouchedPath]:
    """The journal read: groups in path segment order after the cursor, at most ``limit``."""
    start = tuple(after.split("/")) if after else None
    return [row for row in rows if start is None or tuple(row.key.split("/")) > start][:limit]


def test_a_folder_with_more_groups_than_one_read_holds_hides_none_of_the_folders_after_it() -> None:
    rows = [touched(f"a/f{index:05d}", 1) for index in range(6000)] + [touched(f"{name}/one", 1) for name in "bcde"]
    pages: list[list[tuple[str, int]]] = []
    after: str | None = None
    for _ in range(5):
        kept, cut = cut_touched(_read_after(rows, after, 5001), 5000)
        page = build_map(root=(), depth=1, claims=[], touched=kept, now=START, after=after, limit=500, cut_after=cut)
        pages.append([(node.path, node.children) for node in page.nodes])
        if page.next_after is None:
            break
        after = page.next_after
    assert pages == [[("a", 5000)], [("b", 1), ("c", 1), ("d", 1), ("e", 1)]]


def test_a_cut_read_stops_the_page_at_its_last_group_and_continues_from_it() -> None:
    rows = [touched("a/x", 1), touched("b/x", 1), touched("c/x", 1)]
    kept, cut = cut_touched(rows, 2)
    claim = path_claim(ANA, "z/claimed.txt")
    page = build_map(root=(), depth=1, claims=[claim], touched=kept, now=START, after=None, limit=50, cut_after=cut)
    assert (cut, [node.path for node in page.nodes], page.next_after) == ("b/x", ["a", "b"], "b/x")
    rest = build_map(root=(), depth=1, claims=[claim], touched=rows[2:], now=START, after=page.next_after, limit=50)
    assert ([node.path for node in rest.nodes], rest.next_after) == (["c", "z"], None)


def test_a_read_within_its_limit_is_not_cut() -> None:
    rows = [touched("a/x", 1), touched("b/x", 1)]
    assert cut_touched(rows, 2) == (rows, None)


class Journal:
    """The journal's grouped paths: every group in path segment order, after the cursor, at most ``limit``."""

    def __init__(self, rows: list[TouchedPath]) -> None:
        self.rows = rows
        self.limits: list[int] = []

    async def touched(self, *_: object, limit: int, after_key: str | None = None, **__: object) -> list[TouchedPath]:
        self.limits.append(limit)
        return _read_after(self.rows, after_key, limit)


async def test_the_map_reads_one_group_more_than_it_shows_and_pages_past_a_large_folder() -> None:
    clock = FixedClock(START)
    store = MemoryClaims(clock)
    big = [touched(f"a/f{index:05d}", 1) for index in range(TOUCHED_LIMIT + 1000)]
    journal = Journal([*big, touched("b/one", 1), touched("c/one", 1)])
    views = ClaimViews(FakeReferences(), store, MemoryItems(), clock, MemoryClaimHistory(store), projects=store)
    claims_map = ClaimsMap(store, store, views, FakeReferences(), clock, touched=cast("TouchedPaths", journal))
    seen: list[str] = []
    page = PageRequest(500)
    for _ in range(4):
        view = await claims_map.read(ANA_IN_SESSION, MapRequest(PROJECT, SOURCE, depth=1, page=page))
        seen += [node.path for node in view.nodes]
        if view.next_cursor is None:
            break
        page = PageRequest.of(500, view.next_cursor)
    assert seen == ["a", "b", "c"]
    assert set(journal.limits) == {TOUCHED_LIMIT + 1}
