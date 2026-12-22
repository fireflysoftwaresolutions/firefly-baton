"""The take request timer (R56.3): an open take request whose decider is away today or holds no role on the project
any more passes to the next decider of its item's chain.

``pass_on`` runs every quarter hour on one replica (pyfly's PostgreSQL lock, ADR 0028 "Jobs"): it reads the
organizations in a resolver unit, then passes each organization's requests on in a unit of its own. Who is away is
the identity context's answer for the database's day, never the replica's clock. Passing is idempotent: a request
already with a decider who can answer is left alone, so a second run, or a run that overlaps a decider's own
answer, changes nothing. A failure in one organization is logged and the next one goes on. Take requests of run
steps are the execution context's, which holds their chain.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from pyfly.container import service
from pyfly.data import Isolation, transactional
from pyfly.logging import get_logger
from pyfly.scheduling import scheduled

from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.retryable import retry_transient
from baton_server.work.application.ports import Organizations
from baton_server.work.application.services import WorkService

TIMER_REQUEST_ID = "take-pass-on"
_log = get_logger(__name__)


@service
class TakeRequestTimer:
    def __init__(self, work: WorkService, organizations: Organizations) -> None:
        self._work = work
        self._organizations = organizations

    @scheduled(cron="*/15 * * * *", lock="baton.take-pass-on", lock_ttl=timedelta(minutes=10))
    async def pass_on(self) -> int:
        """One pass over every organization; returns how many take requests went to their next decider."""
        with bind_transaction_settings(TransactionSettings.resolver(TIMER_REQUEST_ID)):
            organizations = await self._organization_ids()
        passed = 0
        for org_id in organizations:
            with bind_transaction_settings(TransactionSettings.system(org_id, TIMER_REQUEST_ID)):
                try:
                    passed += await self._pass_on(org_id)
                except Exception:
                    _log.exception("take request pass-on failed", org_id=str(org_id))
        return passed

    @transactional(read_only=True)
    async def _organization_ids(self) -> list[uuid.UUID]:
        return await self._organizations.organization_ids()

    @retry_transient
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _pass_on(self, org_id: uuid.UUID) -> int:
        return await self._work.pass_on_takes(org_id)
