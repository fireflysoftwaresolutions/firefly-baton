"""The session timers (R27, D28, claims.md P13): every second, on every replica, without a job lock.

Each run reads the organizations with a due session in a resolver unit (``baton_due_organizations()``), then sweeps
each organization in a unit of its own with its tenant setting bound: idle after the idle time, stale after 90
seconds without a heartbeat (the lease time without a call for a connector), ended after the stale timeout. Due
sessions are locked ``FOR UPDATE SKIP LOCKED``, so replicas sweep different sessions and never wait on each other;
a failure in one organization is logged and the next one is swept.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from pyfly.container import service
from pyfly.data import Isolation, transactional
from pyfly.logging import get_logger
from pyfly.scheduling import scheduled

from baton_server.execution.application.sessions import SessionService
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.retryable import retry_transient

SWEEP_REQUEST_ID = "session-sweep"
_log = get_logger(__name__)


@service
class SessionSweeper:
    def __init__(self, sessions: SessionService) -> None:
        self._sessions = sessions

    @scheduled(fixed_delay=timedelta(seconds=1))
    async def sweep(self) -> int:
        """One pass over every organization with a due session; returns how many sessions changed."""
        with bind_transaction_settings(TransactionSettings.resolver(SWEEP_REQUEST_ID)):
            organizations = await self._organizations()
        changed = 0
        for org_id in organizations:
            try:
                with bind_transaction_settings(TransactionSettings.system(org_id, SWEEP_REQUEST_ID)):
                    changed += await self._sweep(org_id)
            except Exception:
                _log.exception("session sweep failed", org_id=str(org_id))
        return changed

    @transactional(read_only=True)
    async def _organizations(self) -> list[uuid.UUID]:
        return await self._sessions.due_organizations()

    @retry_transient
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _sweep(self, org_id: uuid.UUID) -> int:
        return await self._sessions.sweep(org_id)
