"""Who pending handoffs go to, for coordination's conflicts on the claims they carry (``HandoffReceiverNames``): a
team by its name, a member by their display name, in one read of the handoffs however many a conflict list names."""

from __future__ import annotations

import uuid

from baton_server.handoffs.application.receivers import HandoffReceiverNames
from baton_server.handoffs.domain.handoffs import ReceiverKind
from packages.server.tests.unit.handoffs.world import ANA, BEN, CAI, World


async def test_the_receivers_of_several_handoffs_are_named_from_one_read_of_them() -> None:
    world = World()
    to_ben = await world.hand(ANA, to=BEN)
    to_the_team = await world.hand(ANA, kind=ReceiverKind.TEAM)
    to_cai = await world.hand(ANA, to=CAI)
    names = HandoffReceiverNames(world.handoffs, world.references, world.people, world.projects)
    world.handoffs.reads = 0

    found = await names.receivers(ANA, [to_ben.id, to_the_team.id, to_cai.id, uuid.uuid4()])

    assert found == {to_ben.id: "Ben", to_the_team.id: "Payments", to_cai.id: "Cai"}
    assert world.handoffs.reads == 1
