"""The briefing's claims (R29.4, R41.6): the newest few of the others' live claims in the session's source whose
branch scope covers the session's branch, and the member's own claims held elsewhere, each with how many there are,
read at once rather than page after page, and rendered together so the waiting claims behind them are read once and
only near them."""

from __future__ import annotations

from typing import cast

from pyfly.container import Provider

from baton_server.coordination.application.api import BriefingClaims, CoordinationApi
from baton_server.coordination.application.claims import ClaimSpec
from baton_server.coordination.application.views import ClaimViews
from baton_server.coordination.domain.claims import Mode, ResourceKind
from packages.server.tests.unit.coordination.builders import PROJECT, SOURCE
from packages.server.tests.unit.coordination.fakes import MemoryClaims, MemoryItems
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, CAI, World, principal
from packages.server.tests.unit.coordination.test_queue_lengths import CountingClaims, Views
from packages.server.tests.web.support import FakeReferences

DIA = principal("dia")
ANA_ELSEWHERE = principal("ana-desktop", "ana")
"""Ana in another session: her claims there are her own claims elsewhere, and someone else's for this session."""


async def _claim(world: World, who: object, pattern: str, branch: str = "**", *, wait: bool = False) -> None:
    spec = ClaimSpec(
        kind=ResourceKind.PATH,
        mode=Mode.EXCLUSIVE,
        source_id=SOURCE,
        patterns=(pattern,),
        branch_scope=branch,
        wait=wait,
    )
    await world.service.request(who, spec)  # type: ignore[arg-type]


async def briefing(
    world: World, store: MemoryClaims | None = None, *, branch: str | None = None, limit: int = 5
) -> BriefingClaims:
    reader = store or world.store
    views = ClaimViews(FakeReferences(), reader, MemoryItems(), world.clock, projects=world.store)
    api = CoordinationApi(
        world.service, reader, world.clock, views=cast("Provider[ClaimViews]", Views(views)), member_claims=reader
    )
    return await api.briefing_claims(
        ANA, project_id=PROJECT, source_id=SOURCE, branch=branch, besides_session=ANA.session_id, limit=limit
    )


async def test_the_briefing_shows_the_newest_claims_of_others_and_counts_them_all() -> None:
    world = World()
    for index in range(7):
        world.clock.advance(seconds=1)
        await _claim(world, BEN, f"chapters/{index:02}.md")
    await _claim(world, ANA, "notes/**")  # the caller's own
    found = await briefing(world, limit=3)
    assert [body["patterns"] for body in found.others] == [["chapters/06.md"], ["chapters/05.md"], ["chapters/04.md"]]
    assert found.others_total == 7


async def test_a_branch_sees_the_claims_on_every_branch_its_own_and_the_patterns_that_cover_it() -> None:
    """AC-10 (in part: the check's conflict): The default branch scope covers every branch."""
    world = World()
    await _claim(world, BEN, "a/**")
    await _claim(world, CAI, "b/**", branch="feat/*")
    await _claim(world, DIA, "c/**", branch="main")
    await _claim(world, BEN, "d/**", branch="release/*")
    await _claim(world, CAI, "e/**", branch="feat/x")
    found = await briefing(world, branch="feat/x", limit=10)
    assert sorted(pattern for body in found.others for pattern in body["patterns"]) == ["a/**", "b/**", "e/**"]
    assert found.others_total == 3


async def test_the_count_of_others_claims_covers_the_ones_the_limit_leaves_out_on_every_branch_that_matches() -> None:
    world = World()
    for index in range(3):
        await _claim(world, BEN, f"a{index}/**", branch="feat/*")
        await _claim(world, CAI, f"b{index}/**", branch="release/*")
    found = await briefing(world, branch="feat/x", limit=1)
    assert (len(found.others), found.others_total) == (1, 3)


async def test_the_briefing_never_pages_through_the_sources_claims() -> None:
    world = World()
    for index in range(30):
        await _claim(world, BEN, f"data/table-{index}/**")
    counting = CountingClaims(world)
    listed: list[object] = []
    original = counting.list

    async def list_counted(*args: object, **kwargs: object) -> object:
        listed.append(args)
        return await original(*args, **kwargs)  # type: ignore[arg-type]

    counting.list = list_counted  # type: ignore[method-assign]
    found = await briefing(world, counting)
    assert (len(found.others), found.others_total) == (5, 30)
    assert listed == [], "one limited read and a count, not the list of every claim"


async def test_a_branch_the_pattern_rules_refuse_is_compared_as_written() -> None:
    world = World()
    await _claim(world, BEN, "a/**")
    await _claim(world, CAI, "b/**", branch="feat/*")
    found = await briefing(world, branch="feat/{draft}", limit=10)
    assert sorted(pattern for body in found.others for pattern in body["patterns"]) == ["a/**", "b/**"]
    assert found.others_total == 2


async def test_the_members_own_claims_elsewhere_are_listed_with_their_count() -> None:
    world = World()
    await _claim(world, ANA, "notes/**")  # this session's own: neither list
    await _claim(world, ANA_ELSEWHERE, "slides/**")
    await _claim(world, ANA_ELSEWHERE, "figures/**")
    found = await briefing(world, limit=1)
    assert (len(found.own), found.own_total) == (1, 2)
    assert found.own[0]["resource"]["patterns"] in (["slides/**"], ["figures/**"])


async def test_a_briefing_read_from_another_session_never_lists_the_briefed_sessions_own_claim_as_others() -> None:
    """The briefing of Ana's session read with her other session's credentials: the briefed session's own claim is
    in neither list, Ben's is a claim of others."""
    world = World()
    await _claim(world, ANA, "docs/fees/germany.md")  # the briefed session's own
    await _claim(world, BEN, "docs/fees/france.md")
    views = ClaimViews(FakeReferences(), world.store, MemoryItems(), world.clock, projects=world.store)
    api = CoordinationApi(
        world.service,
        world.store,
        world.clock,
        views=cast("Provider[ClaimViews]", Views(views)),
        member_claims=world.store,
    )
    found = await api.briefing_claims(
        ANA_ELSEWHERE, project_id=PROJECT, source_id=SOURCE, branch=None, besides_session=ANA.session_id, limit=5
    )
    assert [body["patterns"] for body in found.others] == [["docs/fees/france.md"]]
    assert found.others_total == 1
    assert (found.own, found.own_total) == ([], 0)


async def test_the_others_and_own_claims_read_the_waiting_claims_behind_them_once() -> None:
    world = World()
    await _claim(world, BEN, "chapters/01.md")
    await _claim(world, ANA_ELSEWHERE, "slides/**")
    await _claim(world, CAI, "chapters/01.md", wait=True)
    counting = CountingClaims(world)
    found = await briefing(world, counting)
    assert (found.others_total, found.own_total) == (2, 1)
    assert counting.batch_reads == [[f"path:{SOURCE}"]], "one read of the queue for both lists"


async def test_the_queue_behind_the_shown_claims_is_read_near_them_and_counted_exactly() -> None:
    world = World()
    await _claim(world, BEN, "chapters/01.md")
    await _claim(world, ANA_ELSEWHERE, "slides/**")
    await _claim(world, CAI, "chapters/01.md", wait=True)  # behind Ben's
    await _claim(world, DIA, "chapters/**", wait=True)  # behind Ben's too
    await _claim(world, CAI, "slides/deck/**", wait=True)  # behind Ana's other session
    await _claim(world, ANA, "data/**")  # this session's own: in neither list
    await _claim(world, DIA, "data/table-1/**", wait=True)  # behind no claim shown: never read
    counting = CountingClaims(world)
    found = await briefing(world, counting)
    lengths = {body["patterns"][0]: body["queue_length"] for body in found.others}
    lengths |= {body["resource"]["patterns"][0]: body["queue_length"] for body in found.own}
    assert lengths == {"chapters/01.md": 2, "slides/**": 1}
    assert counting.near_reads == [{SOURCE: {"chapters/01.md", "slides"}}]
