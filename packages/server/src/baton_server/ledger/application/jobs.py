"""The recorder of pushed commits (contracts/hooks.md "Pushed commits", ADR 0028 "Jobs").

``record`` runs every second on every worker of every replica without a job lock, as the claim sweep does: it reads
the organizations with a queued commit in a resolver unit, then records each organization's queued commits in units of
at most 500 (``PushedCommits.record_queued``). Each unit first takes the organization's recorder lock, so two
workers, of one replica or of two, record one organization's commits one unit after the other, and a run ends once a
unit finds fewer than 500 commits left: every commit queued before that unit began is recorded by then, by this run or
another. A unit that fails or stops is rolled back whole and its commits stay queued for the next run; a failure in one
organization is logged and the next one goes on.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from pyfly.container import service
from pyfly.data import Isolation, transactional
from pyfly.logging import get_logger
from pyfly.scheduling import scheduled

from baton_server.ledger.application.pushed import PushedCommits
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.retryable import retry_transient

RECORD_REQUEST_ID = "pushed-commits"
INTERVAL = timedelta(seconds=1)
UNIT = 500
"""Queued commits per unit: one insert of their results, their journal entries and their edges."""
UNITS_PER_RUN = 200
"""At most 100,000 commits of one organization per run, so a run that others keep queueing for still ends."""
_log = get_logger(__name__)


@service
class PushedCommitRecorder:
    def __init__(self, pushed: PushedCommits) -> None:
        self._pushed = pushed

    @scheduled(fixed_delay=INTERVAL)
    async def record(self) -> int:
        """One pass over every organization with a queued commit; returns how many queued commits it took."""
        with bind_transaction_settings(TransactionSettings.resolver(RECORD_REQUEST_ID)):
            organizations = await self._organizations()
        taken = 0
        for org_id in organizations:
            with bind_transaction_settings(TransactionSettings.system(org_id, RECORD_REQUEST_ID)):
                for _ in range(UNITS_PER_RUN):
                    try:
                        unit = await self._record(org_id)
                    except Exception:
                        _log.exception("pushed commit recording failed", org_id=str(org_id))
                        break
                    taken += unit
                    if unit < UNIT:
                        break
        return taken

    @transactional(read_only=True)
    async def _organizations(self) -> list[uuid.UUID]:
        return await self._pushed.organizations()

    @retry_transient
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _record(self, org_id: uuid.UUID) -> int:
        return await self._pushed.record_queued(org_id, UNIT)
