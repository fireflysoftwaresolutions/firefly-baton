"""Coordination's counted and limited reads of live claims, on the real schema: others' claims in a source for a
briefing (the newest few in one limited read, and how many there are on each branch key in one narrow count), the
project's live claims counted in SQL, the live claims of many sessions in one read, the waiting claims that can
overlap some patterns, and how long the oldest claim past its end has waited for the sweeper.

Liveness is decided in SQL as ``Claim.effective_end`` decides it: a connector claim lives by its own lease, not by
its session's (ADR 0040).
"""

from __future__ import annotations

import datetime as dt
import itertools
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_protocol.paths import glob_matches, parse_pattern
from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.test_coordination_reads import as_of, last_position
from packages.server.tests.integration.test_inbox_order_pages import captured
from packages.server.tests.integration.units import in_unit, slice_of

claims = ClaimRepository()


@pytest.fixture
async def coordination(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, ClaimRepository, pool_size=3) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "claim-reads")


async def session_in(baton: Any, org: Any, *, lease: dt.timedelta = dt.timedelta(minutes=10)) -> uuid.UUID:
    session_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id, "
            "source_id, project_id, branch, state) VALUES ($1, $2, $3, 'claude-code', 'calls', 'device_hook', "
            "now() + $4::interval, $5, $6, $7, 'main', 'active')",
            org.id,
            session_id,
            org.agent_id,
            lease,
            org.member_id,
            org.source_id,
            org.project_id,
        )
    return session_id


async def path_claim(
    baton: Any,
    org: Any,
    session_id: uuid.UUID,
    pattern: str,
    *,
    branch: str = "**",
    state: str = "granted",
    hold: dt.timedelta = dt.timedelta(hours=8),
    age: dt.timedelta = dt.timedelta(0),
    connector_lease: dt.timedelta | None = None,
    source_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """A path claim of the organization's source (or ``source_id``), requested ``age`` ago; a connector claim with
    ``connector_lease``."""
    claim_id = uuid.uuid4()
    source = source_id or org.source_id
    parsed = parse_pattern(pattern)
    branch_key = parse_pattern(branch, branch=True).pattern_key
    granted = state == "granted"
    lease_class = "connector" if connector_lease is not None else "session"
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO claims (org_id, id, kind, scope, scope_key, project_id, lease_class, enforcement, "
            "holder_session_id, holder_member_id, mode, state, source_id, branch_scope, branch_key, created_via, "
            "fencing_token, requested_at, granted_at, hold_until, lease_end, queued_at, wait_until, ended_at) "
            "VALUES ($1, $2, 'path', $3, hashtextextended('baton:claim-scope:' || $1::uuid::text || ':' || $3, 0), "
            "$4, $5, $6, $7, $8, 'exclusive', $9, $10, $11, $12, 'api', "
            "CASE WHEN $13 THEN nextval('baton.fencing_token_seq') END, now() - $14::interval, "
            "CASE WHEN $13 THEN now() END, CASE WHEN $13 THEN now() + $15::interval END, "
            "CASE WHEN $16::interval IS NOT NULL THEN now() + $16::interval END, "
            "CASE WHEN $9 = 'waiting' THEN now() END, CASE WHEN $9 = 'waiting' THEN now() + interval '1 hour' END, "
            "CASE WHEN $9 IN ('waiting', 'granted') THEN NULL ELSE now() END)",
            org.id,
            claim_id,
            f"path:{source}",
            org.project_id,
            lease_class,
            "advisory" if connector_lease is not None else "enforced",
            session_id,
            org.member_id,
            state,
            source,
            branch,
            branch_key,
            granted,
            age,
            hold,
            connector_lease,
        )
        await connection.execute(
            "INSERT INTO claim_patterns (org_id, claim_id, ord, source_id, pattern, pattern_key, prefix_key, "
            "is_literal) VALUES ($1, $2, 0, $3, $4, $5, $6, $7)",
            org.id,
            claim_id,
            source,
            parsed.pattern,
            parsed.pattern_key,
            parsed.prefix_key,
            parsed.is_literal,
        )
    return claim_id


async def others(org: Any, besides: uuid.UUID | None, *, limit: int, branch_keys: list[str] | None = None) -> list[Any]:
    """The newest ``limit`` of the others' live claims in the organization's source and project."""
    return await claims.others_in_source(
        org.id, org.source_id, besides_session=besides, branch_keys=branch_keys, limit=limit, project_id=org.project_id
    )


async def counted(org: Any, besides: uuid.UUID | None) -> dict[str, int]:
    """How many of the others' live claims in the organization's source and project there are on each branch key."""
    return await claims.others_by_branch(org.id, org.source_id, besides_session=besides, project_id=org.project_id)


async def test_others_claims_in_a_source_are_the_newest_live_ones_and_their_count(
    baton: Any, coordination: Any, organization: Any
) -> None:
    me = await session_in(baton, organization)
    ben = await session_in(baton, organization)
    gone = await session_in(baton, organization, lease=dt.timedelta(minutes=-1))
    oldest = await path_claim(baton, organization, ben, "chapters/01.md", age=dt.timedelta(minutes=3))
    older = await path_claim(baton, organization, ben, "chapters/02.md", age=dt.timedelta(minutes=2))
    newest = await path_claim(baton, organization, ben, "data/**", age=dt.timedelta(minutes=1))
    await path_claim(baton, organization, me, "notes/**")  # the caller's own
    await path_claim(baton, organization, ben, "slides/**", hold=dt.timedelta(minutes=-1))  # past its hold
    await path_claim(baton, organization, gone, "figures/**")  # its session's lease has passed
    await path_claim(baton, organization, ben, "drafts/**", state="waiting")
    await path_claim(baton, organization, ben, "old/**", state="released")

    shown = await in_unit(settings(organization), lambda: others(organization, me, limit=2))
    assert [claim.id for claim in shown] == [newest, older]
    assert await in_unit(settings(organization), lambda: counted(organization, me)) == {"**": 3}
    every = await in_unit(settings(organization), lambda: others(organization, None, limit=10))
    assert await in_unit(settings(organization), lambda: counted(organization, None)) == {"**": 4}, (
        "without a session of the caller, every live claim is someone else's"
    )
    assert oldest in [claim.id for claim in every]


async def test_others_claims_are_filtered_by_the_branch_keys_asked_for(
    baton: Any, coordination: Any, organization: Any
) -> None:
    me = await session_in(baton, organization)
    ben = await session_in(baton, organization)
    every = await path_claim(baton, organization, ben, "a/**")
    feature = await path_claim(baton, organization, ben, "b/**", branch="feat/*")
    await path_claim(baton, organization, ben, "c/**", branch="main")
    await path_claim(baton, organization, ben, "d/**", branch="release/*")
    keys = await in_unit(settings(organization), lambda: counted(organization, me))
    assert keys == {"**": 1, "feat/*": 1, "main": 1, "release/*": 1}
    shown = await in_unit(
        settings(organization), lambda: others(organization, me, limit=5, branch_keys=["**", "feat/x", "feat/*"])
    )
    assert sorted(claim.id for claim in shown) == sorted([every, feature])


async def test_others_claims_are_read_a_page_at_a_time_and_counted_without_loading_them(
    baton: Any, coordination: Any, organization: Any
) -> None:
    """The claims shown are one limited read and the rest one narrow count: a window over every live claim of the
    source with every column (the briefing's read of a busy source) spilled to disk at NFR-6 scale."""
    me = await session_in(baton, organization)
    ben = await session_in(baton, organization)
    for index in range(4):
        await path_claim(baton, organization, ben, f"chapters/{index:02}.md", age=dt.timedelta(minutes=index))
    await path_claim(baton, organization, ben, "drafts/**", branch="feat/*")

    with captured() as sent:
        shown = await in_unit(settings(organization), lambda: others(organization, me, limit=2))
        keys = await in_unit(settings(organization), lambda: counted(organization, me))

    assert len(shown) == 2
    assert keys == {"**": 4, "feat/*": 1}
    reads = [sql for sql, _ in sent if "FROM baton.claims" in sql]
    assert [sql for sql in reads if " OVER " in sql] == [], "no window over the claims a read loads"
    (count,) = [sql for sql in reads if "count(" in sql]
    selected = count[: count.index(" FROM ")]
    assert "baton.claims.id" not in selected, selected
    assert "baton.texts" not in count, "the count joins only what liveness reads"


async def test_the_waiting_claims_near_some_prefixes_are_those_that_can_overlap_them(
    baton: Any, coordination: Any, organization: Any
) -> None:
    """Two patterns overlap only when one's literal prefix is the other's or an ancestor of it: the waiting claims
    near some prefixes are those with a pattern on a prefix's line to the root or under the prefix, and no other."""
    ben = await session_in(baton, organization)
    waiting = {
        pattern: await path_claim(baton, organization, ben, pattern, state="waiting")
        for pattern in ("**", "chapters/**", "chapters/01.md", "chapters/appendix/**", "data/**", "chapter/**")
    }
    scope = [f"path:{organization.source_id}"]

    async def near(*prefixes: str) -> set[str]:
        found = await in_unit(
            settings(organization),
            lambda: claims.waiting_in_scopes(organization.id, scope, near={organization.source_id: prefixes}),
        )
        named = {claim_id: pattern for pattern, claim_id in waiting.items()}
        return {named[claim.id] for claim in found}

    assert await near("chapters") == {"**", "chapters/**", "chapters/01.md", "chapters/appendix/**"}
    assert await near("chapters/01.md") == {"**", "chapters/**", "chapters/01.md"}
    assert await near("data", "chapters/01.md") == {"**", "chapters/**", "chapters/01.md", "data/**"}
    assert await near("") == set(waiting), "a root-like claim can overlap every waiter"
    every = await in_unit(settings(organization), lambda: claims.waiting_in_scopes(organization.id, scope))
    assert {claim.id for claim in every} == set(waiting.values())


async def test_a_connector_claim_lives_by_its_own_lease_in_every_read(
    baton: Any, coordination: Any, organization: Any
) -> None:
    chat = await session_in(baton, organization, lease=dt.timedelta(minutes=-5))  # the chat's session lease lapsed
    kept = await path_claim(baton, organization, chat, "minutes/**", connector_lease=dt.timedelta(minutes=30))
    await path_claim(baton, organization, chat, "agenda/**", connector_lease=dt.timedelta(minutes=-1))
    await path_claim(baton, organization, chat, "budget/**")  # session-bound: ended with the session's lease
    count = await in_unit(settings(organization), lambda: claims.live_count(organization.id, organization.project_id))
    assert count == 1
    candidates = await in_unit(
        settings(organization),
        lambda: claims.check_candidates(organization.id, organization.source_id, ["", "minutes", "minutes/a.md"]),
    )
    assert [claim.id for claim in candidates] == [kept], "a check meets the connector claim its lease keeps"


async def test_the_projects_live_claims_are_counted_without_reading_them(
    baton: Any, coordination: Any, organization: Any
) -> None:
    ben = await session_in(baton, organization)
    for index in range(7):
        await path_claim(baton, organization, ben, f"t{index}/**")
    await path_claim(baton, organization, ben, "w/**", state="waiting")
    await path_claim(baton, organization, ben, "x/**", hold=dt.timedelta(minutes=-1))
    count = await in_unit(settings(organization), lambda: claims.live_count(organization.id, organization.project_id))
    assert count == 7


async def test_the_projects_live_claims_as_of_a_moment_are_those_live_at_its_commit_time(
    baton: Any, coordination: Any, organization: Any
) -> None:
    """Two granted claims before the moment, one of them past its hold by then though no sweep ended it yet, and a
    third granted after the moment: as of the moment the project held one live claim."""
    ben = await session_in(baton, organization)
    await path_claim(baton, organization, ben, "interviews/**")
    await path_claim(baton, organization, ben, "transcripts/**", hold=dt.timedelta(minutes=-1))  # still granted
    moment = await last_position(baton, organization)
    await path_claim(baton, organization, ben, "codebook/**")

    def count(moment: Any) -> Any:
        return claims.live_count(organization.id, organization.project_id, moment=moment)

    assert await as_of(organization, moment, count) == 1
    assert await as_of(organization, await last_position(baton, organization), count) == 2


async def test_the_live_claims_of_many_sessions_come_in_one_read_by_session_newest_first(
    baton: Any, coordination: Any, organization: Any
) -> None:
    first, second, other = sorted([await session_in(baton, organization) for _ in range(3)])
    a1 = await path_claim(baton, organization, first, "a1/**", age=dt.timedelta(minutes=2))
    a2 = await path_claim(baton, organization, first, "a2/**", age=dt.timedelta(minutes=1))
    b1 = await path_claim(baton, organization, second, "b1/**")
    await path_claim(baton, organization, second, "b2/**", state="waiting")
    await path_claim(baton, organization, other, "c1/**")
    found = await in_unit(settings(organization), lambda: claims.live_of_sessions(organization.id, [second, first]))
    assert [claim.id for claim in found] == [a2, a1, b1]


async def test_the_oldest_claim_past_its_end_tells_how_long_it_has_waited_for_the_sweeper(
    baton: Any, coordination: Any, organization: Any
) -> None:
    ben = await session_in(baton, organization)
    nothing = await in_unit(settings(organization), lambda: claims.oldest_due(organization.id))
    assert nothing == 0.0
    await path_claim(baton, organization, ben, "late/**", hold=dt.timedelta(seconds=-90))
    await path_claim(baton, organization, ben, "later/**", hold=dt.timedelta(seconds=-30))
    gone = await session_in(baton, organization, lease=dt.timedelta(seconds=-40))
    await path_claim(baton, organization, gone, "lapsed/**")
    waited = await in_unit(settings(organization), lambda: claims.oldest_due(organization.id))
    assert 90.0 <= waited < 120.0, "the claim whose hold ended 90 seconds ago is the oldest still due"


async def test_each_sessions_newest_claims_come_up_to_a_limit_with_every_sessions_count(
    baton: Any, coordination: Any, organization: Any
) -> None:
    first, second = sorted([await session_in(baton, organization) for _ in range(2)])
    oldest = await path_claim(baton, organization, first, "a1/**", age=dt.timedelta(minutes=3))
    middle = await path_claim(baton, organization, first, "a2/**", age=dt.timedelta(minutes=2))
    newest = await path_claim(baton, organization, first, "a3/**", age=dt.timedelta(minutes=1))
    only = await path_claim(baton, organization, second, "b1/**")
    await path_claim(baton, organization, second, "b2/**", hold=dt.timedelta(minutes=-1))  # not live
    limited = await in_unit(
        settings(organization), lambda: claims.live_of_sessions(organization.id, [first, second], limit=2)
    )
    assert [claim.id for claim in limited] == [newest, middle, only]
    counts = await in_unit(
        settings(organization), lambda: claims.live_counts_of_sessions(organization.id, [first, second])
    )
    assert counts == {first: 3, second: 1}
    assert oldest not in [claim.id for claim in limited]


async def test_a_connector_claim_past_its_own_lease_is_due_for_the_sweeper_while_its_session_lives(
    baton: Any, coordination: Any, organization: Any
) -> None:
    chat = await session_in(baton, organization)  # the chat's session is live: its own lease does not end the claim
    await path_claim(baton, organization, chat, "minutes/**", connector_lease=dt.timedelta(minutes=30))
    nothing = await in_unit(settings(organization), lambda: claims.due_scopes(organization.id, 10))
    assert nothing == []
    await path_claim(baton, organization, chat, "agenda/**", connector_lease=dt.timedelta(seconds=-90))
    due = await in_unit(settings(organization), lambda: claims.due_scopes(organization.id, 10))
    assert due == [f"path:{organization.source_id}"]
    waited = await in_unit(settings(organization), lambda: claims.oldest_due(organization.id))
    assert 90.0 <= waited < 120.0, "the connector claim whose lease ended 90 seconds ago has waited that long"


async def test_a_connector_claim_past_its_maximum_hold_is_due_while_its_lease_still_runs(
    baton: Any, coordination: Any, organization: Any
) -> None:
    chat = await session_in(baton, organization)
    await path_claim(
        baton,
        organization,
        chat,
        "agenda/**",
        hold=dt.timedelta(seconds=-60),
        connector_lease=dt.timedelta(minutes=30),
    )
    due = await in_unit(settings(organization), lambda: claims.due_scopes(organization.id, 10))
    assert due == [f"path:{organization.source_id}"]
    waited = await in_unit(settings(organization), lambda: claims.oldest_due(organization.id))
    assert 60.0 <= waited < 90.0, "the connector claim's maximum hold ended 60 seconds ago"


async def test_the_members_own_claims_are_a_limited_read_and_a_narrow_count(
    baton: Any, coordination: Any, organization: Any
) -> None:
    """The member's own live claims in the project other sessions hold: the newest few in one limited read, and how
    many there are in one count that loads no claim, never a window over every row the read could load."""
    laptop = await session_in(baton, organization)
    desktop = await session_in(baton, organization)
    claims_here = [
        await path_claim(baton, organization, desktop, f"chapters/{index:02}.md", age=dt.timedelta(minutes=index))
        for index in range(4)
    ]
    await path_claim(baton, organization, laptop, "notes/**")  # the asking session's own
    await path_claim(baton, organization, desktop, "slides/**", hold=dt.timedelta(minutes=-1))  # past its hold

    with captured() as sent:
        shown, total = await in_unit(
            settings(organization),
            lambda: claims.of_member_in_project(
                organization.id, organization.member_id, organization.project_id, besides_session=laptop, limit=2
            ),
        )

    every, counted = await in_unit(
        settings(organization),
        lambda: claims.of_member_in_project(
            organization.id, organization.member_id, organization.project_id, besides_session=laptop, limit=10
        ),
    )

    assert ([claim.id for claim in shown], total) == ([claims_here[0], claims_here[1]], 4)
    assert (len(every), counted) == (4, 4), "a read short of its limit is the whole count"
    reads = [sql for sql, _ in sent if "FROM baton.claims" in sql]
    assert [sql for sql in reads if " OVER " in sql] == [], "no window over the claims a read loads"
    (count,) = [sql for sql in reads if "count(" in sql]
    assert "baton.claims.id" not in count[: count.index(" FROM ")], count


ROOT_GLOBS = [
    "".join(characters)
    for size in (1, 2, 3)
    for characters in itertools.product("a%_*", repeat=size)
    if "*" in characters and "".join(characters) != "**"
]
"""Every root-level pattern's first segment up to 3 characters over a letter, the two characters LIKE treats as
wildcards (``%``, ``_``) and ``*``: the prefilter's translation into LIKE must keep them literal."""
FIRST_SEGMENTS = ["".join(characters) for size in (1, 2, 3) for characters in itertools.product("ab%_", repeat=size)]


async def test_a_check_reads_only_the_root_level_claims_whose_first_segment_can_match_one_of_its_paths(
    baton: Any, coordination: Any, organization: Any
) -> None:
    """A root-level pattern covers a path only when its first glob matches the path's first segment, or is ``**``:
    a check reads those root-level claims, and none of the others (a source's root-level claims are a candidate of
    every path, so reading them all made every check map them)."""
    ben = await session_in(baton, organization)
    claimed = {glob: await path_claim(baton, organization, ben, f"{glob}/x") for glob in ROOT_GLOBS}
    everywhere = await path_claim(baton, organization, ben, "**/x")

    for first in FIRST_SEGMENTS:
        ancestors = ["", first, f"{first}/x"]
        candidates = await in_unit(
            settings(organization),
            lambda ancestors=ancestors: claims.check_candidates(organization.id, organization.source_id, ancestors),
        )
        expected = {claimed[glob] for glob in ROOT_GLOBS if glob_matches(glob, first)} | {everywhere}
        assert {claim.id for claim in candidates} == expected, first
