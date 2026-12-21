"""Scheduled maintenance of the database: short-lived rows past their retention, and the journal's partitions.

Retention of short-lived rows (data-model.md, "Retention, partitions and erasure") runs as the runtime role under
row-level security, so organization tables are cleaned once per organization from ``baton_organizations()``, each
batch of at most ``batch_size`` rows in its own short transaction, through the index on the age column. Active
intervals follow the organization's journal retention and are kept under a legal hold, as the journal is. The rows
that exist before an organization is known (device authorizations, console sign-in attempts) are cleaned globally.

Journal partitions are created three months ahead and dropped once retention left them empty, through the
security-definer functions; the journal's own retention (a checkpoint, then ``baton_journal_apply_retention`` per
chain) is the journal context's job, through its ``RetentionGateway``.

The methods carry their schedules (pyfly ``@scheduled`` with a cluster lock, so one replica runs each tick); the
application registers :class:`MaintenanceJobs` as a bean for them to run.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from datetime import timedelta

from pyfly.scheduling import scheduled
from sqlalchemy import text

from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.session import ambient_session
from baton_server.shared.persistence.unit_of_work import PostgresUnitOfWork

JOURNAL_RETENTION = None
"""The retention of a cleanup that follows the organization's journal retention (``retention_months``)."""


@dataclass(frozen=True, slots=True)
class Cleanup:
    table: str
    age_column: str
    keep: timedelta | None  # None: the organization's journal retention, and nothing under a legal hold
    per_organization: bool = True


CLEANUPS: tuple[Cleanup, ...] = (
    Cleanup("claims", "ended_at", timedelta(days=30)),  # claim_patterns cascade
    Cleanup("live_events", "created_at", timedelta(hours=2)),
    Cleanup("session_notices", "created_at", timedelta(days=7)),
    Cleanup("idempotency_keys", "created_at", timedelta(hours=24)),
    Cleanup("client_events", "received_at", timedelta(days=30)),
    Cleanup("runner_token_uses", "used_until", timedelta(0)),
    Cleanup("active_intervals", "last_event_at", JOURNAL_RETENTION),
    Cleanup("device_authorizations", "expires_at", timedelta(days=1), per_organization=False),
    Cleanup("console_login_attempts", "created_at", timedelta(minutes=10), per_organization=False),
)

_ORGANIZATIONS = text("SELECT baton.baton_organizations()")
_JOURNAL_CUTOFF = text(
    "SELECT CASE WHEN o.legal_hold THEN NULL ELSE now() - make_interval(months => o.retention_months) END "
    "FROM baton.organizations o WHERE o.id = :org_id"
)
_ENSURE_PARTITIONS = text("SELECT baton.baton_journal_ensure_partitions(:months_ahead)")
_DROP_EMPTY_PARTITIONS = text("SELECT baton.baton_journal_drop_empty_partitions()")


def _delete_batch(cleanup: Cleanup) -> str:
    # The table and column names come from CLEANUPS above, never from input.
    return (
        f"DELETE FROM baton.{cleanup.table} WHERE ctid = ANY (ARRAY("  # noqa: S608
        f"SELECT ctid FROM baton.{cleanup.table} WHERE {cleanup.age_column} < :cutoff "
        f"ORDER BY {cleanup.age_column} LIMIT :batch_size))"
    )


class MaintenanceJobs:
    def __init__(self, unit_of_work: PostgresUnitOfWork, *, batch_size: int = 5000) -> None:
        self._unit_of_work = unit_of_work
        self._batch_size = batch_size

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
            return int(
                (await ambient_session().execute(_ENSURE_PARTITIONS, {"months_ahead": months_ahead})).scalar_one()
            )

        async def drop() -> int:
            return int((await ambient_session().execute(_DROP_EMPTY_PARTITIONS)).scalar_one())

        system = TransactionSettings.resolver("journal-partitions")
        created = await self._unit_of_work.run(system, ensure)
        dropped = await self._unit_of_work.run(system, drop)
        return created, dropped

    async def _clean(self, cleanups: list[Cleanup]) -> int:
        removed = 0
        global_settings = TransactionSettings.resolver("cleanup")
        for cleanup in (c for c in cleanups if not c.per_organization):
            removed += await self._clean_table(global_settings, cleanup, None)
        organizations = await self._unit_of_work.run(global_settings, self._organizations, read_only=True)
        for org_id in organizations:
            settings = TransactionSettings.system(org_id, "cleanup")
            for cleanup in (c for c in cleanups if c.per_organization):
                removed += await self._clean_table(settings, cleanup, org_id)
        return removed

    async def _organizations(self) -> list[uuid.UUID]:
        return [row[0] for row in await ambient_session().execute(_ORGANIZATIONS)]

    async def _clean_table(self, settings: TransactionSettings, cleanup: Cleanup, org_id: uuid.UUID | None) -> int:
        statement = text(_delete_batch(cleanup))
        removed = 0
        while True:

            async def batch() -> int:
                session = ambient_session()
                cutoff = await self._cutoff(cleanup, org_id)
                if cutoff is None:
                    return 0
                result = await session.execute(statement, {"cutoff": cutoff, "batch_size": self._batch_size})
                return int(result.rowcount)  # type: ignore[attr-defined]

            deleted = await self._unit_of_work.run(settings, batch)
            removed += deleted
            if deleted < self._batch_size:
                return removed

    async def _cutoff(self, cleanup: Cleanup, org_id: uuid.UUID | None) -> dt.datetime | None:
        session = ambient_session()
        if cleanup.keep is None:
            return (await session.execute(_JOURNAL_CUTOFF, {"org_id": org_id})).scalar_one_or_none()
        now: dt.datetime = (await session.execute(text("SELECT now()"))).scalar_one()
        return now - cleanup.keep
