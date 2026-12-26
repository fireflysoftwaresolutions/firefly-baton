"""How many claims each person holds now, for the team view (reportTeam's ``now.claims_held``, R31.6): their
sessions' and connector claims, their work item locks and their parked claims; never waiting requests."""

from typing import cast

from pyfly.container import Provider

from baton_server.coordination.application.api import CoordinationApi
from baton_server.coordination.application.views import ClaimViews
from packages.server.tests.unit.coordination.builders import ORG
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, CAI, World


def api(world: World) -> CoordinationApi:
    return CoordinationApi(
        world.service, world.store, world.clock, views=cast("Provider[ClaimViews]", None), counts=world.store
    )


async def test_held_claims_count_per_person_and_waiting_requests_do_not() -> None:
    world = World()
    await world.claim(ANA, "src/api/**")
    await world.claim(ANA, "docs/guide.md")
    await world.claim(BEN, "src/api/users.py", wait=True)
    assert ANA.member_id is not None
    assert BEN.member_id is not None
    assert CAI.member_id is not None

    held = await api(world).claims_held(ORG, [ANA.member_id, BEN.member_id, CAI.member_id])

    assert held == {ANA.member_id: 2, BEN.member_id: 0, CAI.member_id: 0}
