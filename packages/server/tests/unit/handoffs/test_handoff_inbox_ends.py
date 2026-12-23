"""A pending handoff in its receivers' inboxes ends when the handoff expires (``InboxItem.ends_at``, D196), so the
inbox puts it among what ends first; the notices about a handoff end nowhere."""

import datetime as dt

from baton_server.handoffs.domain.handoffs import ReceiverKind
from packages.server.tests.unit.handoffs.world import ANA, BEN, CAI, World, member
from packages.server.tests.unit.shared.clock import START


async def test_a_handoff_ends_in_its_receivers_inbox_when_it_expires() -> None:
    world = World()
    held = await world.claim(ANA, "src/api/**")
    handoff = await world.hand(ANA, to=BEN, claims=(held.claim.id,))
    (delivered,) = world.inbox.of(member(BEN))
    assert (delivered.kind, delivered.ends_at) == ("handoff", handoff.expires_at)
    assert delivered.ends_at == START + dt.timedelta(hours=16)  # the default window


async def test_every_copy_of_a_team_handoff_ends_when_it_expires() -> None:
    world = World()
    world.live(BEN, "claude-code")
    world.live(CAI, "codex")
    handoff = await world.hand(ANA, kind=ReceiverKind.TEAM)
    assert {(item.member_id, item.ends_at) for item in world.inbox.items} == {
        (member(BEN), handoff.expires_at),
        (member(CAI), handoff.expires_at),
    }
