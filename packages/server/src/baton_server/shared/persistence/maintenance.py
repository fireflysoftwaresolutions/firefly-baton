"""Scheduled maintenance of the database: short-lived rows past their retention, and the journal's partitions.

Retention of short-lived rows (data-model.md, "Retention, partitions and erasure") runs as the runtime role under
row-level security, so organization tables are cleaned once per organization from ``baton_organizations()``, each
batch of at most ``batch_size`` rows in its own short transaction, through the index on the age column. Active
intervals follow the organization's journal retention and are kept under a legal hold, as the journal is. The rows
that exist before an organization is known (device authorizations, console sign-in attempts) are cleaned globally.

Only rows no ``as_of`` read needs are removed here. Ended claims are tracked state: removing them is a journaled
change (``retention.state_removed``, one entry per batch, ADR 0036), so ``as_of`` before the cleanup still finds them
in ``claims_history``; the coordination context runs that cleanup with its journal entry.

Journal partitions are created three months ahead and dropped once retention left them empty, through the
security-definer functions; the journal's own retention (a checkpoint, then ``baton_journal_apply_retention`` per
chain) is the journal context's job, through its ``RetentionGateway``. History rows and journal positions follow each
organization's own retention (``baton_history_apply_retention``, ADR 0036): history partitions hold every
organization's month, so the daily job removes one organization's ended versions in batches, and the month is dropped
once every organization emptied it; nothing is removed under a legal hold.

The methods carry their schedules (pyfly ``@scheduled`` with a cluster lock, so one replica runs each tick), and
:class:`MaintenanceJobs` is a ``@service`` bean; each batch is one pyfly unit (``TransactionTemplate``) with the
organization bound, so the tenant customizer sets it after ``BEGIN``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta

from pyfly.container import service
from pyfly.data.transaction import TransactionTemplate
from pyfly.scheduling import scheduled
from sqlalchemy import text

from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.statements import unit_session

JOURNAL_RETENTION = None
"""The retention of a cleanup that follows the organization's journal retention (``retention_months``)."""


@dataclass(frozen=True, slots=True)
class Cleanup:
    table: str
    age_column: str
    keep: timedelta | None  # None: the organization's journal retention, and nothing under a legal hold
    per_organization: bool = True


CLEANUPS: tuple[Cleanup, ...] = (
    Cleanup("live_events", "created_at", timedelta(hours=2)),
    Cleanup("session_notices", "created_at", timedelta(days=7)),
    Cleanup("idempotency_keys", "created_at", timedelta(hours=24)),
    Cleanup("client_events", "received_at", timedelta(days=30)),
    Cleanup("watch_client_events", "received_at", timedelta(days=30)),
    Cleanup("runner_token_uses", "used_until", timedelta(0)),
    Cleanup("active_intervals", "last_event_at", JOURNAL_RETENTION),
    Cleanup("device_authorizations", "expires_at", timedelta(days=1), per_organization=False),
    Cleanup("console_login_attempts", "created_at", timedelta(minutes=10), per_organization=False),
    Cleanup("console_pending_sign_ins", "expires_at", timedelta(0), per_organization=False),
    Cleanup("person_confirmations", "expires_at", timedelta(days=1)),
)

_ORGANIZATIONS = text("SELECT baton.baton_organizations()")
_JOURNAL_CUTOFF = text(
    "SELECT CASE WHEN o.legal_hold THEN NULL ELSE now() - make_interval(months => o.retention_months) END "
    "FROM baton.organizations o WHERE o.id = :org_id"
)
_ENSURE_PARTITIONS = text("SELECT baton.baton_journal_ensure_partitions(:months_ahead)")
_LEGAL_HOLD = text("SELECT o.legal_hold FROM baton.organizations o WHERE o.id = :org_id")
_HISTORY_RETENTION = text("SELECT baton.baton_history_apply_retention(:org_id, :batch_size)")
_DROP_EMPTY_PARTITIONS = text("SELECT baton.baton_journal_drop_empty_partitions()")


def _delete_batch(cleanup: Cleanup) -> str:
    # The table and column names come from CLEANUPS above, never from input.
    return (
        f"DELETE FROM baton.{cleanup.table} WHERE ctid = ANY (ARRAY("  # noqa: S608
        f"SELECT ctid FROM baton.{cleanup.table} WHERE {cleanup.age_column} < :cutoff "
        f"ORDER BY {cleanup.age_column} LIMIT :batch_size))"
    )


async def _in_unit[T](settings: TransactionSettings, work: Callable[[], Awaitable[T]], *, read_only: bool = False) -> T:
    with bind_transaction_settings(settings):
        async with TransactionTemplate().transaction(read_only=read_only):
            return await work()


@service
class MaintenanceJobs:
    BATCH_SIZE = 5000

    def __init__(self) -> None:
        self._batch_size = self.BATCH_SIZE

    @scheduled(fixed_delay=timedelta(minutes=1), lock=True)
    async def remove_expired_live_events(self) -> int:
        return await self._clean([cleanup for cleanup in CLEANUPS if cleanup.table == "live_events"])

    @scheduled(fixed_delay=timedelta(minutes=10), lock=True)
    async def remove_expired_idempotency_keys(self) -> int:
        return await self._clean([cleanup for cleanup in CLEANUPS if cleanup.table == "idempotency_keys"])

    @scheduled(fixed_delay=timedelta(hours=1), lock=True)
    async def remove_expired_rows(self) -> int:
        """Every cleanup of CLEANUPS (live events and idempotency keys also have their faster schedules above)."""
        return await self._clean(list(CLEANUPS))

    @scheduled(cron="17 3 * * *", lock=True)
    async def maintain_journal_partitions(self, months_ahead: int = 3) -> tuple[int, int]:
        """Create the coming months' partitions; drop the past months retention emptied (off-peak: DETACH and
        DROP take ACCESS EXCLUSIVE on the parent with a 500 ms lock timeout, and a busy month waits a day)."""

        async def ensure() -> int:
            async with unit_session() as session:
                return int((await session.execute(_ENSURE_PARTITIONS, {"months_ahead": months_ahead})).scalar_one())

        async def drop() -> int:
            async with unit_session() as session:
                return int((await session.execute(_DROP_EMPTY_PARTITIONS)).scalar_one())

        system = TransactionSettings.resolver("journal-partitions")
        created = await _in_unit(system, ensure)
        dropped = await _in_unit(system, drop)
        return created, dropped

    @scheduled(cron="47 3 * * *", lock=True)
    async def remove_expired_history(self) -> int:
        """Each organization's history rows and journal positions older than its retention, a batch per unit until
        a batch removes nothing; an organization under a legal hold keeps them (the definer function refuses)."""
        removed = 0
        organizations = await _in_unit(
            TransactionSettings.resolver("history-retention"), self._organizations, read_only=True
        )
        for org_id in organizations:
            settings = TransactionSettings.system(org_id, "history-retention")

            async def held(org_id: uuid.UUID = org_id) -> bool:
                async with unit_session() as session:
                    return bool((await session.execute(_LEGAL_HOLD, {"org_id": org_id})).scalar_one_or_none())

            if await _in_unit(settings, held, read_only=True):
                continue
            while True:

                async def batch(org_id: uuid.UUID = org_id) -> int:
                    async with unit_session() as session:
                        result = await session.execute(
                            _HISTORY_RETENTION, {"org_id": org_id, "batch_size": self._batch_size}
                        )
                        return int(result.scalar_one())

                deleted = await _in_unit(settings, batch)
                removed += deleted
                if deleted == 0:
                    break
        return removed

    async def _clean(self, cleanups: list[Cleanup]) -> int:
        removed = 0
        global_settings = TransactionSettings.resolver("cleanup")
        for cleanup in (c for c in cleanups if not c.per_organization):
            removed += await self._clean_table(global_settings, cleanup, None)
        organizations = await _in_unit(global_settings, self._organizations, read_only=True)
        for org_id in organizations:
            settings = TransactionSettings.system(org_id, "cleanup")
            for cleanup in (c for c in cleanups if c.per_organization):
                removed += await self._clean_table(settings, cleanup, org_id)
        return removed

    async def _organizations(self) -> list[uuid.UUID]:
        async with unit_session() as session:
            return [row[0] for row in await session.execute(_ORGANIZATIONS)]

    async def _clean_table(self, settings: TransactionSettings, cleanup: Cleanup, org_id: uuid.UUID | None) -> int:
        statement = text(_delete_batch(cleanup))
        removed = 0
        while True:

            async def batch() -> int:
                cutoff = await self._cutoff(cleanup, org_id)
                if cutoff is None:
                    return 0
                async with unit_session() as session:
                    result = await session.execute(statement, {"cutoff": cutoff, "batch_size": self._batch_size})
                return int(result.rowcount)  # type: ignore[attr-defined]

            deleted = await _in_unit(settings, batch)
            removed += deleted
            if deleted < self._batch_size:
                return removed

    async def _cutoff(self, cleanup: Cleanup, org_id: uuid.UUID | None) -> dt.datetime | None:
        async with unit_session() as session:
            if cleanup.keep is None:
                return (await session.execute(_JOURNAL_CUTOFF, {"org_id": org_id})).scalar_one_or_none()
            now: dt.datetime = (await session.execute(text("SELECT now()"))).scalar_one()
        return now - cleanup.keep
