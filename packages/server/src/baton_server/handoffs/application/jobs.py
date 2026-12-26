"""The handoff timers: the expiry of unanswered handoffs (R35.3, R35.7) and their reminders (R35.4).

``sweep`` runs every second on every replica without a job lock, as the claim sweep does (claims.md P7, ADR 0028
"Jobs"): it reads the organizations with a due handoff or reminder in a resolver unit, then each organization's due
handoffs, and expires or reminds each in a unit of its own. Each handoff is decided under its row lock after its
claims' scope locks, so two replicas never both act on one: the second finds it answered, expired or reminded and
does nothing. A failure in one organization or handoff is logged and the next one goes on.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from pyfly.container import service
from pyfly.data import Isolation, transactional
from pyfly.logging import get_logger
from pyfly.scheduling import scheduled

from baton_server.handoffs.application.services import HandoffService
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.retryable import retry_transient

SWEEP_REQUEST_ID = "handoff-sweep"
_log = get_logger(__name__)


@service
class HandoffTimers:
    def __init__(self, handoffs: HandoffService) -> None:
        self._handoffs = handoffs

    @scheduled(fixed_delay=timedelta(seconds=1))
    async def sweep(self) -> int:
        """One pass over every organization with a due handoff or reminder; returns how many it expired or reminded."""
        with bind_transaction_settings(TransactionSettings.resolver(SWEEP_REQUEST_ID)):
            organizations = await self._due_organizations()
        done = 0
        for org_id in organizations:
            with bind_transaction_settings(TransactionSettings.system(org_id, SWEEP_REQUEST_ID)):
                try:
                    expiring, reminding = await self._due(org_id)
                except Exception:
                    _log.exception("handoff sweep failed", org_id=str(org_id))
                    continue
                for handoff_id in expiring:
                    try:
                        done += await self._expire(org_id, handoff_id)
                    except Exception:
                        _log.exception("handoff expiry failed", org_id=str(org_id), handoff_id=str(handoff_id))
                for handoff_id in reminding:
                    try:
                        done += await self._remind(org_id, handoff_id)
                    except Exception:
                        _log.exception("handoff reminder failed", org_id=str(org_id), handoff_id=str(handoff_id))
        return done

    @transactional(read_only=True)
    async def _due_organizations(self) -> list[uuid.UUID]:
        return await self._handoffs.due_organizations()

    @transactional(read_only=True)
    async def _due(self, org_id: uuid.UUID) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
        return await self._handoffs.due(org_id)

    @retry_transient
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _expire(self, org_id: uuid.UUID, handoff_id: uuid.UUID) -> int:
        return int(await self._handoffs.expire(org_id, handoff_id))

    @retry_transient
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _remind(self, org_id: uuid.UUID, handoff_id: uuid.UUID) -> int:
        return int(await self._handoffs.remind(org_id, handoff_id))
