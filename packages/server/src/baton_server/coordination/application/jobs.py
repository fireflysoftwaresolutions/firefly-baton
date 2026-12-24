"""The claim timers (claims.md P7, R4.4, R4.6, R38.24, ADR 0028 "Jobs").

``sweep`` runs every second on every replica without a job lock: it reads the organizations with something due
in a resolver unit, then each organization's due scopes (``FOR UPDATE SKIP LOCKED``, so replicas take different
rows), and expires and promotes each scope in a unit of its own (P7, P8). A claim is therefore expired no later
than a few seconds after its end (NFR-2), and lazy expiry inside every grant covers the moment in between. After
each pass the sweeper observes ``baton_claim_expiry_lag_seconds``: how long the oldest granted claim it left past its
end has waited (``ExpiryLag``), so the gauge grows while no pass runs.

``warn`` runs once a minute on one replica (pyfly's PostgreSQL lock): the claims whose maximum hold or connector
lease ends in ten minutes are warned once, as holder notices, and the holders of work item locks that run out in an
hour hear once (``lock_expiring``). A failure in one organization or scope is logged and the next one goes on.

``clean`` runs daily on one replica: terminal claims leave 30 days after they ended, in batches of 1,000, each batch
with its ``retention.state_removed`` entry in the same unit (data-model "Retention", ADR 0036). An organization whose
batch fails keeps its ended claims for the next day while the others run, and the run then ends failed
(``ClaimCleanupError``).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import timedelta

from pyfly.container import service
from pyfly.data import Isolation, transactional
from pyfly.logging import get_logger
from pyfly.scheduling import scheduled

from baton_server.coordination.application.claims import ClaimService
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.observability.metrics import ExpiryLag
from baton_server.shared.persistence.retryable import retry_transient

SWEEP_REQUEST_ID = "claim-sweep"
WARN_REQUEST_ID = "claim-warnings"
CLEAN_REQUEST_ID = "claim-cleanup"
SCOPES_PER_PASS = 500
WARNING_TICK = timedelta(minutes=1)
ENDED_CLAIMS_KEPT = timedelta(days=30)
CLEANUP_BATCH = 1000
CLEANUP_BATCHES_PER_RUN = 100
_log = get_logger(__name__)


class ClaimCleanupError(RuntimeError):
    """The day's cleanup of ended claims failed for some organizations: each kept its ended claims for the next day,
    the others' past the 30 days were removed. Raised once every organization ran, so the scheduler logs the run as
    failed."""

    def __init__(self, failed: Sequence[uuid.UUID], organizations: int, removed: int) -> None:
        super().__init__(
            f"claim cleanup failed for {len(failed)} of {organizations} organizations "
            f"({removed} claims removed from the others): {', '.join(str(org_id) for org_id in failed)}"
        )
        self.failed = tuple(failed)
        self.removed = removed


@service
class ClaimSweeper:
    def __init__(self, claims: ClaimService, clock: DatabaseClock, lag: ExpiryLag | None = None) -> None:
        self._claims = claims
        self._clock = clock
        self._lag = lag

    @scheduled(fixed_delay=timedelta(seconds=1))
    async def sweep(self) -> int:
        """One pass over every organization with something due; returns the journal entries written."""
        with bind_transaction_settings(TransactionSettings.resolver(SWEEP_REQUEST_ID)):
            organizations = await self._due_organizations()
        written = 0
        lag: float | None = 0.0
        for org_id in organizations:
            with bind_transaction_settings(TransactionSettings.system(org_id, SWEEP_REQUEST_ID)):
                try:
                    scopes = await self._due_scopes(org_id)
                except Exception:
                    _log.exception("claim sweep failed", org_id=str(org_id))
                    scopes = []
                for scope in scopes:
                    try:
                        written += await self._sweep_scope(org_id, scope)
                    except Exception:
                        _log.exception("claim sweep of a scope failed", org_id=str(org_id))
                lag = await self._lag_after(org_id, lag)
        if self._lag is not None and lag is not None:
            self._lag.observe(lag)
        return written

    async def _lag_after(self, org_id: uuid.UUID, lag: float | None) -> float | None:
        """The pass's lag so far with how long the organization's oldest claim still due has waited; None once one
        cannot be read, so the pass observes nothing and the gauge keeps growing as for a stopped sweeper."""
        if lag is None or self._lag is None:
            return lag
        try:
            return max(lag, await self._oldest_due(org_id))
        except Exception:
            _log.exception("claim expiry lag read failed", org_id=str(org_id))
            return None

    @scheduled(fixed_rate=WARNING_TICK, lock="baton.claim-warnings", lock_ttl=timedelta(seconds=50))
    async def warn(self) -> int:
        """The ten-minute warnings of this minute, on one replica; returns the notices published."""
        with bind_transaction_settings(TransactionSettings.resolver(WARN_REQUEST_ID)):
            organizations = await self._organizations()
        warned = 0
        for org_id in organizations:
            with bind_transaction_settings(TransactionSettings.system(org_id, WARN_REQUEST_ID)):
                try:
                    warned += await self._warn(org_id)
                except Exception:
                    _log.exception("claim warnings failed", org_id=str(org_id))
        return warned

    @transactional(read_only=True)
    async def _due_organizations(self) -> list[uuid.UUID]:
        return await self._claims.due_organizations()

    @transactional(read_only=True)
    async def _organizations(self) -> list[uuid.UUID]:
        return await self._claims.organizations()

    @transactional(read_only=True)
    async def _oldest_due(self, org_id: uuid.UUID) -> float:
        return await self._claims.oldest_due(org_id)

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _due_scopes(self, org_id: uuid.UUID) -> list[str]:
        return await self._claims.due_scopes(org_id, SCOPES_PER_PASS)

    @retry_transient
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _sweep_scope(self, org_id: uuid.UUID, scope: str) -> int:
        return await self._claims.sweep_scope(org_id, scope, Attribution.system(org_id))

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _warn(self, org_id: uuid.UUID) -> int:
        now = await self._clock.now()
        warned = await self._claims.warn_ending(org_id, now, WARNING_TICK)
        return warned + await self._claims.warn_expiring_locks(org_id, now, WARNING_TICK)

    @scheduled(fixed_rate=timedelta(days=1), lock="baton.claim-cleanup", lock_ttl=timedelta(hours=1))
    async def clean(self) -> int:
        """The day's cleanup of ended claims, on one replica; returns the claims removed.

        An organization whose batch fails is logged and keeps its ended claims for the next day while the others run;
        once they all ran, :class:`ClaimCleanupError` names the organizations that failed, so the scheduler reports
        the run as failed and a day where every organization failed never reads as a success."""
        with bind_transaction_settings(TransactionSettings.resolver(CLEAN_REQUEST_ID)):
            organizations = await self._organizations()
        removed = 0
        failed: list[uuid.UUID] = []
        for org_id in organizations:
            with bind_transaction_settings(TransactionSettings.system(org_id, CLEAN_REQUEST_ID)):
                try:
                    for _ in range(CLEANUP_BATCHES_PER_RUN):
                        batch = await self._clean_batch(org_id)
                        removed += batch
                        if batch < CLEANUP_BATCH:
                            break
                except Exception:
                    _log.exception("claim cleanup failed", org_id=str(org_id))
                    failed.append(org_id)
        if failed:
            raise ClaimCleanupError(failed, len(organizations), removed)
        return removed

    @retry_transient
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _clean_batch(self, org_id: uuid.UUID) -> int:
        """One batch and its journal entry, committed together; the cutoff is the database's time in that unit (the
        clock reads ``now()`` inside a unit of work)."""
        cutoff = await self._clock.now() - ENDED_CLAIMS_KEPT
        return await self._claims.remove_ended(org_id, cutoff=cutoff, limit=CLEANUP_BATCH)
