"""A revoked device keeps no claim a pending handoff carries (claims.md P13, D323), even for a session that ends on
its own during the revocation. Execution's ``DeviceRevoked`` listener ends the device's live sessions, and
coordination's releases what pending handoffs carry for its ended ones: coordination must read the ended sessions
after execution read the live ones, or a session that ends between the two reads is in neither. pyfly runs one
event's listeners in the ``@order`` of their beans, whatever order its scan registered them in."""

from pyfly.context.events import ApplicationEventBus

from baton_server.coordination.application.revocations import DeviceRevocations
from baton_server.coordination.domain.claims import ClaimState
from baton_server.execution.application.api import ExecutionApi
from baton_server.identity.domain.events import DeviceRevoked
from packages.server.tests.unit.coordination.builders import ORG
from packages.server.tests.unit.coordination.test_claim_service import BEN, World
from packages.server.tests.unit.coordination.test_handoff_claims import BENS_LAPTOP, SYSTEM, carried, path_spec


async def test_a_session_that_ends_on_its_own_while_its_device_is_revoked_keeps_no_carried_claim() -> None:
    world = World()
    _, (claim,) = await carried(world, path_spec("src/api/**"))  # Ben's live session proposed a handoff of it
    assert BEN.session_id is not None
    world.store.session_devices[BEN.session_id] = BENS_LAPTOP
    session = BEN.session_id
    coordination = DeviceRevocations(world.service)

    async def ends_after_execution_read_the_live_sessions(fact: DeviceRevoked) -> None:
        """Execution found Ben's session live; it ends on its own before execution ends it. A normal end leaves the
        carried claim with its handoff (P13)."""
        await world.service.end_session(ORG, session, reason="session_end", attribution=SYSTEM)

    bus = ApplicationEventBus()  # subscribed as pyfly's context does: each listener with its bean's class
    bus.subscribe(DeviceRevoked, coordination.on_device_revoked, owner_cls=DeviceRevocations, owner=coordination)
    bus.subscribe(DeviceRevoked, ends_after_execution_read_the_live_sessions, owner_cls=ExecutionApi)

    await bus.publish(DeviceRevoked(org_id=ORG, device_id=BENS_LAPTOP, lost=False))

    assert (world.store.rows[claim].state, world.store.rows[claim].ended_reason) == (ClaimState.RELEASED, "device_lost")
