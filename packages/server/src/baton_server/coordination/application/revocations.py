"""What coordination does in a device revocation's unit, after execution ended the device's live sessions.

Both contexts listen to identity's ``DeviceRevoked`` inline (ADR 0052 decision 1). Execution ends the device's live
sessions, and each session end releases every claim the session holds, the ones a pending handoff carries included
(claims.md P13). Coordination then releases the carried claims of the device's sessions that had ended before
(D323). Coordination reads the ended sessions after execution read the live ones, so a session that ends on its own
between the two reads is read as ended and keeps no carried claim; read the other way round, it would be in neither.

pyfly runs the listeners of one event in the ``@order`` of their beans, lowest first and 0 for a bean without one
(``ExecutionApi``'s), whatever order its scan registered them in. This listener has a bean of its own so that the
order holds for it alone.
"""

from __future__ import annotations

from typing import Final

from pyfly.container import service
from pyfly.container.ordering import order
from pyfly.context.events import app_event_listener

from baton_server.coordination.application.claims import ClaimService
from baton_server.identity.domain.events import DeviceRevoked
from baton_server.shared.kernel.attribution import Attribution

AFTER_LIVE_SESSIONS_END: Final = 100
"""After every ``DeviceRevoked`` listener of the default order, execution's end of the live sessions among them."""


@service
@order(AFTER_LIVE_SESSIONS_END)
class DeviceRevocations:
    def __init__(self, claims: ClaimService) -> None:
        self._claims = claims

    @app_event_listener
    async def on_device_revoked(self, fact: DeviceRevoked) -> None:
        """In the revocation's transaction: the claims pending handoffs carry for the device's ended sessions are
        released (D323) and counted for ``device.revoked``."""
        fact.ended.claims_released += await self._claims.release_carried_of_device(
            fact.org_id, fact.device_id, lost=fact.lost, attribution=Attribution.system(fact.org_id)
        )
