"""A claim on the whole of a source (a root pattern such as ``**``) in a project that enforces claims needs a
maintainer of the project or an organization admin (R8.9): the refusal names the source as its kind calls it, who
may claim it, why, and what to do instead."""

from __future__ import annotations

import pytest

from baton_protocol.problems import ProblemType
from baton_server.coordination.domain.policy import CoordinationPolicy, Enforcement
from baton_server.shared.kernel.errors import Forbidden
from baton_server.shared.kernel.principal import ProjectRole
from packages.server.tests.unit.coordination.builders import PROJECT
from packages.server.tests.unit.coordination.test_claim_service import ANA, World


def enforcing(source_kind: str) -> World:
    world = World()
    world.store.policy = CoordinationPolicy(enforcement=Enforcement.ENFORCE)
    world.store.source_kind = source_kind
    return world


@pytest.mark.parametrize(("source_kind", "whole"), [("folder", "folder"), ("git", "repository"), ("drive", "source")])
async def test_a_contributors_root_claim_is_refused_with_who_may_claim_it_why_and_what_to_do(
    source_kind: str, whole: str
) -> None:
    """AC-21 (in part: brace syntax 422 not here): The pattern language and the root are guarded."""
    world = enforcing(source_kind)

    with pytest.raises(Forbidden) as refused:
        await world.claim(ANA, "**")

    assert refused.value.slug is ProblemType.ROOT_CLAIM_NEEDS_MAINTAINER
    assert refused.value.detail == (
        f"Claiming the whole {whole} needs a maintainer of Payments or an admin, because Payments stops conflicting "
        "edits. Claim the part you work on, or ask a maintainer."
    )
    assert world.store.rows == {}


async def test_a_project_whose_name_is_not_known_reads_as_this_project() -> None:
    world = enforcing("git")
    world.store.project_names.pop(PROJECT)

    with pytest.raises(Forbidden) as refused:
        await world.claim(ANA, "**")

    assert refused.value.detail == (
        "Claiming the whole repository needs a maintainer of this project or an admin, because this project stops "
        "conflicting edits. Claim the part you work on, or ask a maintainer."
    )


async def test_a_maintainer_claims_the_whole_repository() -> None:
    world = enforcing("git")
    assert ANA.member_id is not None
    world.store.roles[ANA.member_id] = ProjectRole.MAINTAINER

    claimed = await world.claim(ANA, "**")

    assert claimed.claim.holder.member_id == ANA.member_id
