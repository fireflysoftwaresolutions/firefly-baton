"""``access.refused`` for a refused replay (EC-15, AB-09; contracts/events.md, the organization chain).

A replay can be refused in two places: by the replay itself, when the calling device is not the batch's installation
or no longer active, and at sign-in, when the device was marked lost and its tokens were revoked with it. Both are
journaled with the device as the target, in a unit of their own, because the refusal rolls its own unit back (or
never opened one). A credential that names no device writes nothing, so an unknown token cannot fill the journal.
"""

from __future__ import annotations

import uuid

from pyfly.container import component
from pyfly.data.transaction import Isolation, TransactionTemplate

from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.principal import RefusedCaller, RefusedCallRecorder
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings

DETAIL_LIMIT = 60


def replay_refusal(target: uuid.UUID, detail: str, *, reason: str = "forbidden") -> EntryDraft:
    """The ``access.refused`` entry of a refused ``replaySession``; ``detail`` says why in a few words."""
    payload = {"operation": "replaySession", "reason": reason, "target_type": "device", "detail": detail[:DETAIL_LIMIT]}
    return EntryDraft("access.refused", "device", target, payload)


@component
class SignInRefusals(RefusedCallRecorder):
    """Journals a replay the authentication filter refused for a credential that still names its device."""

    def __init__(self, journal: Journal) -> None:
        self._journal = journal

    async def refused(self, caller: RefusedCaller, operation: str, slug: str, request_id: str) -> None:
        if operation != "replaySession" or caller.device_id is None:
            return
        device_id = caller.device_id
        reason = "surface_disabled" if slug == ProblemType.SURFACE_DISABLED.value else "forbidden"
        attribution = Attribution(
            org_id=caller.org_id, trust=TrustLevel.SYSTEM, member_id=caller.member_id, device_id=device_id
        )

        async def record() -> None:
            await self._journal.record(
                caller.org_id,
                ChainRef.organization(caller.org_id),
                [replay_refusal(device_id, slug, reason=reason)],
                attribution,
            )

        with bind_transaction_settings(TransactionSettings.system(caller.org_id, request_id)):
            await TransactionTemplate(isolation=Isolation.READ_COMMITTED).execute(record)
