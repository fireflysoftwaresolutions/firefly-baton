"""A conflict on a claim a pending handoff carries (claims.md "Carry"): its sending session proposed the handoff and
the claim waits for the handoff's receiver, so the conflict names the handoff and its receiver
(``Conflict.carried_by``), never "your other session", and suggests no handoff of a claim already being handed
over."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping

from baton_protocol.ids import encode
from baton_server.coordination.application.bodies import conflict_body
from baton_server.coordination.application.views import ClaimViews
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.coordination.fakes import MemoryClaimHistory, MemoryItems
from packages.server.tests.unit.coordination.test_claim_service import World, principal
from packages.server.tests.unit.coordination.test_handoff_claims import carried, path_spec
from packages.server.tests.web.support import FakeReferences

BEN_ELSEWHERE = principal("ben-elsewhere", member="ben")
"""Ben's other session, which meets the claim his first session's handoff carries."""


class Receivers:
    """``HandoffReceivers``: each handoff's receiver by name, None for one the reader may not see."""

    def __init__(self, names: Mapping[uuid.UUID, str | None]) -> None:
        self.names = names

    async def receivers(
        self, principal: Principal, handoff_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, str | None]:
        return {handoff: self.names[handoff] for handoff in handoff_ids if handoff in self.names}


def views(world: World, receivers: Receivers) -> ClaimViews:
    return ClaimViews(
        FakeReferences(),
        world.store,
        MemoryItems(),
        world.clock,
        MemoryClaimHistory(world.store),
        projects=world.store,
        handoffs=receivers,
    )


async def test_a_conflict_on_a_carried_claim_names_the_handoff_and_its_receiver() -> None:
    world = World()
    handoff, _ = await carried(world, path_spec("docs/**"))
    denied = await world.service.request(BEN_ELSEWHERE, path_spec("docs/guide.md"))

    outcome = await views(world, Receivers({handoff: "Ana Ruiz"})).outcome(BEN_ELSEWHERE, denied)

    (conflict,) = outcome.conflicts
    assert conflict_body(conflict)["carried_by"] == {"handoff": encode("hof", handoff), "receiver": "Ana Ruiz"}
    assert outcome.text.startswith(
        f"baton: docs/guide.md waits in handoff {encode('hof', handoff)} to Ana Ruiz, until "
    )
    assert outcome.text.endswith(" Options: wait (you would be 1st) or pick other work.")
    assert "your other session" not in outcome.text


async def test_a_carried_claim_whose_receiver_the_reader_may_not_see_names_only_the_handoff() -> None:
    world = World()
    handoff, _ = await carried(world, path_spec("docs/**"))
    denied = await world.service.request(BEN_ELSEWHERE, path_spec("docs/guide.md"))

    outcome = await views(world, Receivers({handoff: None})).outcome(BEN_ELSEWHERE, denied)

    (conflict,) = outcome.conflicts
    assert conflict_body(conflict)["carried_by"] == {"handoff": encode("hof", handoff), "receiver": None}
    assert outcome.text.startswith(f"baton: docs/guide.md waits in handoff {encode('hof', handoff)}, until ")


async def test_a_claim_no_handoff_carries_has_no_carried_by() -> None:
    world = World()
    await world.service.request(principal("ben"), path_spec("docs/**"))
    denied = await world.service.request(BEN_ELSEWHERE, path_spec("docs/guide.md"))

    outcome = await views(world, Receivers({})).outcome(BEN_ELSEWHERE, denied)

    (conflict,) = outcome.conflicts
    assert conflict_body(conflict)["carried_by"] is None
    assert "your other session" in outcome.text
