"""An admin's forced stop of another person's session tells that person in her inbox (R17.9, UC-7, AC-457): one
entry about the session, in baton's words with the admin named in a slot, the admin's reason kept beside it as her
own text (D258). A person who ends her own session hears nothing."""

from collections.abc import Iterator

import pytest

from baton_protocol.ids import encode
from baton_server.execution.domain.sessions import EndReason
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.execution.world import ANA, BEN, World, device_principal
from packages.server.tests.unit.shared.transactions import MemoryTransactionManager, memory_transactions

REASON = "Ana's laptop was reported stolen this morning"


@pytest.fixture(autouse=True)
def transactions() -> Iterator[MemoryTransactionManager]:
    with memory_transactions() as manager:
        yield manager


async def test_the_person_an_admin_stops_hears_of_it_once_in_her_inbox_with_the_reason() -> None:
    world = World()
    world.identity.names[BEN] = "Ben Okafor"
    laptop = (await world.start()).session
    admin = await world.console(BEN, OrgRole.ADMIN)

    await world.sessions.end(admin, laptop.id, reason=EndReason.ADMIN, admin_reason=REASON)

    handle = encode("ses", laptop.id)
    assert world.inbox.told == [(ANA, "session_ended", handle, f"Ben Okafor, an admin, ended your session {handle}.")]
    assert world.inbox.reasons == [(ANA, REASON, BEN)]


async def test_a_person_ending_her_own_session_gets_no_inbox_entry() -> None:
    world = World()
    laptop = (await world.start()).session

    await world.sessions.end(device_principal(), laptop.id, reason=EndReason.CLI)

    assert world.inbox.told == []


async def test_an_admin_stopping_her_own_session_with_the_admin_reason_gets_no_inbox_entry() -> None:
    world = World()
    laptop = (await world.start()).session
    admin = await world.console(ANA, OrgRole.ADMIN)

    await world.sessions.end(admin, laptop.id, reason=EndReason.ADMIN, admin_reason=REASON)

    assert world.inbox.told == []
