"""The waiting claims near a claim view's pattern prefixes, on the real schema: the prefixes are bound as arrays, so
the read sends one statement whose text does not grow with them (a 10,000-path check behind thousands of claims
planned a 418 KB statement for 2.3 s at NFR-6 scale), and it reads exactly the waiters the narrowing rule names:
a pattern on a prefix's line to the root or under the prefix."""

from __future__ import annotations

import itertools
import uuid
from collections.abc import AsyncIterator, Collection
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_protocol.paths import ancestor_keys, parse_pattern
from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from packages.server.tests.integration.test_claim_reads_live import claims, path_claim, session_in, settings
from packages.server.tests.integration.test_inbox_order_pages import captured
from packages.server.tests.integration.units import in_unit, slice_of

WAITERS = (
    "**",
    "*.md",
    "chapters/**",
    "chapters/01.md",
    "chapters/appendix/**",
    "chapter/**",
    "chapters-old/**",
    "chapters0/**",
    "data/**",
    "data/2026/*.csv",
)
"""Waiting patterns around the edges of a prefix's range: ``chapters-old`` and ``chapters0`` sort right before and
right after everything under ``chapters/``, and ``chapter`` is a shorter sibling, not an ancestor."""

PREFIXES = ("", "chapters", "chapters/01.md", "chapters/appendix", "chapter", "data", "data/2026", "notes", "chapters0")


@pytest.fixture
async def coordination(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, ClaimRepository, pool_size=3) as context:
        yield context


def near_by_rule(pattern: str, prefixes: Collection[str]) -> bool:
    """The narrowing rule: the pattern's literal prefix is on a prefix's line to the root, or under a prefix."""
    key = parse_pattern(pattern).prefix_key
    for prefix in prefixes:
        if key in ancestor_keys(tuple(prefix.split("/")) if prefix else ()):
            return True
        if (prefix == "" and key != "") or key.startswith(prefix + "/"):
            return True
    return False


async def test_the_waiting_read_sends_the_same_statement_for_two_prefixes_and_for_two_thousand(
    baton: Any, coordination: Any, organization: Any
) -> None:
    ben = await session_in(baton, organization)
    chapters = await path_claim(baton, organization, ben, "chapters/**", state="waiting")
    await path_claim(baton, organization, ben, "data/**", state="waiting")
    scope = [f"path:{organization.source_id}"]
    many = [f"notes/{index:04}" for index in range(2000)]

    async def waiting(prefixes: list[str]) -> tuple[set[uuid.UUID], str]:
        with captured() as sent:
            found = await in_unit(
                settings(organization),
                lambda: claims.waiting_in_scopes(organization.id, scope, near={organization.source_id: prefixes}),
            )
        (statement,) = [sql for sql, _ in sent if "'waiting'" in sql]
        return {claim.id for claim in found}, statement

    few, few_sql = await waiting(["chapters", "notes/0001"])
    lots, lots_sql = await waiting(["chapters", *many])

    assert few == lots == {chapters}
    assert len(lots_sql) == len(few_sql), "the prefixes travel as parameters, not as SQL text"


async def test_the_waiting_claims_near_any_prefixes_are_exactly_those_the_narrowing_rule_names(
    baton: Any, coordination: Any, organization: Any
) -> None:
    ben = await session_in(baton, organization)
    waiting = {await path_claim(baton, organization, ben, pattern, state="waiting"): pattern for pattern in WAITERS}
    scope = [f"path:{organization.source_id}"]

    for size in (1, 2):
        for prefixes in itertools.combinations(PREFIXES, size):
            near = {organization.source_id: prefixes}
            found = await in_unit(
                settings(organization), lambda near=near: claims.waiting_in_scopes(organization.id, scope, near=near)
            )
            named = sorted(waiting[claim.id] for claim in found)
            expected = sorted(pattern for pattern in WAITERS if near_by_rule(pattern, prefixes))
            assert named == expected, prefixes
