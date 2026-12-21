"""The claims map's tree (getClaimsMap, OQ-8, ADR 0046): claimed and journaled paths of one source below a root, to a
depth, in path order, each node with the claims that sit on it, its last touch and how many children it has."""

import datetime as dt
import uuid

import pytest

from baton_server.coordination.domain.claims import ClaimState
from baton_server.coordination.domain.claims_map import (
    MapNode,
    TouchedPath,
    build_map,
    node_cursor,
)
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from packages.server.tests.unit.coordination.builders import ORG, START, path_claim, session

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
