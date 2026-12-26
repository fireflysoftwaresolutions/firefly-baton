"""A viewer of a project reads it and never claims in it (D200, D206, ADR 0048): a claim answers 403, a check
answers without claiming, and an edit intent (a check with auto_claim) claims nothing and answers as a refused
claim does, denied where the policy enforces and warned where it advises."""

from __future__ import annotations

import uuid

import pytest

from baton_server.coordination.application.claims import VIEWER_REFUSAL, ClaimSpec
from baton_server.coordination.application.views import ClaimViews
from baton_server.coordination.domain.claims import ResourceKind
from baton_server.coordination.domain.policy import CoordinationPolicy, Enforcement
from baton_server.coordination.domain.scope import PathAnswer
from baton_server.shared.kernel.errors import Forbidden
from baton_server.shared.kernel.principal import ProjectRole
from packages.server.tests.unit.coordination.builders import PROJECT, SOURCE
from packages.server.tests.unit.coordination.fakes import MemoryClaimHistory, MemoryItems
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, World
from packages.server.tests.web.support import FakeReferences


def _viewer(world: World) -> None:
    assert ANA.member_id is not None
    world.store.roles[ANA.member_id] = ProjectRole.VIEWER


def _views(world: World) -> ClaimViews:
    return ClaimViews(
        FakeReferences(),
        world.store,
        MemoryItems(),
        world.clock,
        MemoryClaimHistory(world.store),
        projects=world.store,
    )


async def test_a_viewer_of_the_project_never_claims_in_it() -> None:
    """AC-357 (in part: board read, session, Members page): A viewer never claims."""
    world = World()
    _viewer(world)

    with pytest.raises(Forbidden) as refused:
        await world.claim(ANA, "src/api/**")

    assert refused.value.detail == VIEWER_REFUSAL
    assert world.store.rows == {}
    assert (await world.claim(BEN, "src/api/**")).claim.holder.member_id == BEN.member_id


async def test_a_viewer_cannot_lock_a_work_item_either() -> None:
    world = World()
    _viewer(world)
    spec = ClaimSpec(kind=ResourceKind.ITEM, item_id=uuid.uuid4(), project_id=PROJECT)

    with pytest.raises(Forbidden) as refused:
        await world.service.request(ANA, spec)

    assert refused.value.detail == VIEWER_REFUSAL


async def test_a_viewer_checks_paths_without_claiming() -> None:
    world = World()
    _viewer(world)
    await world.claim(BEN, "docs/**")

    result = await world.service.check(ANA, source_id=SOURCE, branch=None, paths=["docs/a.md", "src/a.py"])

    assert [answer.answer for answer in result.paths] == [PathAnswer.CONFLICT, PathAnswer.OK]
    assert not result.viewer_refused


async def test_a_viewers_edit_intent_claims_nothing_and_is_marked_refused() -> None:
    world = World()
    _viewer(world)

    result = await world.service.check(ANA, source_id=SOURCE, branch=None, paths=["src/a.py"], auto_claim=True)

    assert result.claimed == ()
    assert result.viewer_refused
    assert world.store.rows == {}


@pytest.mark.parametrize(("enforcement", "decision"), [(Enforcement.ENFORCE, "deny"), (Enforcement.ADVISE, "warn")])
async def test_a_viewers_edit_intent_is_denied_where_enforced_and_warned_where_advised(
    enforcement: Enforcement, decision: str
) -> None:
    world = World()
    world.store.policy = CoordinationPolicy(enforcement=enforcement)
    _viewer(world)

    result = await world.service.check(ANA, source_id=SOURCE, branch=None, paths=["src/a.py"], auto_claim=True)
    view = await _views(world).check(ANA, result)

    assert view.decision == decision
    assert view.text.startswith(f"baton: {VIEWER_REFUSAL}")


async def test_a_contributors_edit_intent_still_claims_and_is_allowed() -> None:
    world = World()

    result = await world.service.check(ANA, source_id=SOURCE, branch=None, paths=["src/a.py"], auto_claim=True)
    view = await _views(world).check(ANA, result)

    assert len(result.claimed) == 1
    assert (view.decision, result.viewer_refused) == ("allow", False)
