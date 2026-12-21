"""The claim timers (claims.md P7, R4.4, R4.6, R38.24, ADR 0028 "Jobs").

``sweep`` runs every second on every replica without a job lock: it reads the organizations with something due
in a resolver unit, then each organization's due scopes (``FOR UPDATE SKIP LOCKED``, so replicas take different
rows), and expires and promotes each scope in a unit of its own (P7, P8). A claim is therefore expired no later
than a few seconds after its end (NFR-2), and lazy expiry inside every grant covers the moment in between.

``warn`` runs once a minute on one replica (pyfly's PostgreSQL lock): the claims whose maximum hold or connector
lease ends in ten minutes are warned once, as holder notices. A failure in one organization or scope is logged and
the next one goes on.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from pyfly.container import service
from pyfly.data import Isolation, transactional
from pyfly.logging import get_logger
from pyfly.scheduling import scheduled

from baton_server.coordination.application.claims import ClaimService
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.retryable import retry_transient

SWEEP_REQUEST_ID = "claim-sweep"
WARN_REQUEST_ID = "claim-warnings"
SCOPES_PER_PASS = 500
WARNING_TICK = timedelta(minutes=1)
_log = get_logger(__name__)


@service
class ClaimSweeper:
    def __init__(self, claims: ClaimService, clock: DatabaseClock) -> None:
        self._claims = claims
        self._clock = clock

    @scheduled(fixed_delay=timedelta(seconds=1))
    async def sweep(self) -> int:
        """One pass over every organization with something due; returns the journal entries written."""
        with bind_transaction_settings(TransactionSettings.resolver(SWEEP_REQUEST_ID)):
            organizations = await self._due_organizations()
        written = 0
        for org_id in organizations:
            with bind_transaction_settings(TransactionSettings.system(org_id, SWEEP_REQUEST_ID)):
                try:
                    scopes = await self._due_scopes(org_id)
                except Exception:
                    _log.exception("claim sweep failed", org_id=str(org_id))
                    continue
                for scope in scopes:
                    try:
                        written += await self._sweep_scope(org_id, scope)
                    except Exception:
                        _log.exception("claim sweep of a scope failed", org_id=str(org_id))
        return written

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

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _due_scopes(self, org_id: uuid.UUID) -> list[str]:
        return await self._claims.due_scopes(org_id, SCOPES_PER_PASS)

    @retry_transient
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _sweep_scope(self, org_id: uuid.UUID, scope: str) -> int:
        return await self._claims.sweep_scope(org_id, scope, Attribution.system(org_id))

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _warn(self, org_id: uuid.UUID) -> int:
        return await self._claims.warn_ending(org_id, await self._clock.now(), WARNING_TICK)
