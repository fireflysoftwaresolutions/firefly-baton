"""The session timers (R27, D28, claims.md P13): every second, on every replica, without a job lock.

Each run reads the organizations with a due session in a resolver unit (``baton_due_organizations()``), then sweeps
each organization in a unit of its own with its tenant setting bound: idle after the idle time, stale after 90
seconds without a heartbeat (the lease time without a call for a connector), ended after the stale timeout. An
active session is due only once the organization's idle time has passed since its last activity. Due sessions are
locked ``FOR NO KEY UPDATE SKIP LOCKED``, so replicas sweep different sessions and never wait on each other, and a
claim's foreign key check on a session being swept does not wait for the sweep; a failure in one organization is
logged and the next one is swept.

Ended sessions follow the organization's journal retention (D548, D573): every night, on one replica, after the
journal's own retention (02:20) and before the night's state verification (03:40), each organization's sessions that
ended before its cutoff go in batches of 1,000, one unit each: ``EndedSessions`` runs the batch's SQL (revision 0057)
and the unit journals it as ``retention.state_removed`` with its cutoff. An organization under a legal hold keeps
them; one whose batch fails keeps them for the next night while the others run, and the run then ends failed
(``SessionRetentionError``).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import timedelta

from pyfly.container import service
from pyfly.data import Isolation, transactional
from pyfly.logging import get_logger
from pyfly.scheduling import scheduled

from baton_server.execution.application.sessions import SessionService
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.maintenance import EndedSessions
from baton_server.shared.persistence.retryable import retry_transient

SWEEP_REQUEST_ID = "session-sweep"
RETENTION_REQUEST_ID = "session-retention"
RETENTION_BATCH = 1000
RETENTION_BATCHES_PER_RUN = 1000
"""At most a million sessions a night per organization; a backlog past it goes on the next night."""
_log = get_logger(__name__)


class SessionRetentionError(RuntimeError):
    """The night's session retention failed for some organizations: each kept its ended sessions for the next night,
    the others' past their retention were removed. Raised once every organization ran, so the scheduler logs the run
    as failed."""

    def __init__(self, failed: Sequence[uuid.UUID], organizations: int, removed: int) -> None:
        super().__init__(
            f"session retention failed for {len(failed)} of {organizations} organizations "
            f"({removed} sessions removed from the others): {', '.join(str(org_id) for org_id in failed)}"
        )
        self.failed = tuple(failed)
        self.removed = removed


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


@service
class SessionRetention:
    def __init__(self, sessions: EndedSessions, journal: Journal) -> None:
        self._sessions = sessions
        self._journal = journal

    @scheduled(cron="5 3 * * *", lock="baton.session-retention", lock_ttl=timedelta(minutes=30))
    async def remove_past_retention(self) -> int:
        """The night's removal of ended sessions past each organization's retention; returns the sessions removed.

        A backlog of 67,776 sessions past a three-month retention on the NFR-6 data set took 9.2 s, every statement
        of a batch (47,040 with the checks of its deletes) on an index; the ttl leaves room for slower disks and a
        cold cache, and stays inside the night's slot before the state verification.

        An organization whose batch fails is logged and keeps its sessions for the next night while the others run;
        once they all ran, :class:`SessionRetentionError` names the organizations that failed, so the scheduler
        reports the run as failed and a night where every organization failed never reads as a success."""
        with bind_transaction_settings(TransactionSettings.resolver(RETENTION_REQUEST_ID)):
            organizations = await self._organizations()
        removed = 0
        failed: list[uuid.UUID] = []
        for org_id in organizations:
            with bind_transaction_settings(TransactionSettings.system(org_id, RETENTION_REQUEST_ID)):
                try:
                    for _ in range(RETENTION_BATCHES_PER_RUN):
                        batch = await self._batch(org_id)
                        removed += batch
                        if batch < RETENTION_BATCH:
                            break
                except Exception:
                    _log.exception("session retention failed", org_id=str(org_id))
                    failed.append(org_id)
        if failed:
            raise SessionRetentionError(failed, len(organizations), removed)
        return removed

    @transactional(read_only=True)
    async def _organizations(self) -> list[uuid.UUID]:
        return await self._sessions.organizations()

    @retry_transient
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _batch(self, org_id: uuid.UUID) -> int:
        """One batch and its journal entry, committed together."""
        removed, cutoff = await self._sessions.remove_past_retention(org_id, RETENTION_BATCH)
        if removed:
            entry = EntryDraft(
                "retention.state_removed", "org", org_id, {"table": "sessions", "rows": removed, "cutoff": cutoff}
            )
            await self._journal.record(org_id, ChainRef.organization(org_id), [entry], Attribution.system(org_id))
        return removed
