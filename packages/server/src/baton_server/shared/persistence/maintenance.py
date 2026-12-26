"""Scheduled maintenance of the database: short-lived rows past their retention, and the journal's partitions.

Retention of short-lived rows (data-model.md, "Retention, partitions and erasure") runs as the runtime role under
row-level security, so organization tables are cleaned once per organization from ``baton_organizations()``, each
batch of at most ``batch_size`` rows in its own short transaction, through the index on the age column. Active
intervals and inbox items follow the organization's journal retention and are kept under a legal hold, as the journal
is; each batch of active intervals first raises the organization's activity retention floor to its cutoff (revision
0086). An inbox item goes once it was created before the cutoff, open or done, as the export and the processing notice
state, except an open standing ask (D493, D560: lessons that wait for a project's contributors, a placeholder that
waits to be merged), which is current state dated when the wait began and goes once it closes. Each batch reads its
cutoff in its own unit with the organization ``FOR SHARE``, so a legal hold an admin sets meanwhile waits for the batch
to commit and the next batch keeps everything. No index of ``inbox_items`` leads with ``created_at``, so its cleanup
walks each member's range of ``inbox_items_member_ix`` (``per_member``): a batch reads the rows past the cutoff and
the members, never the organization's newer items. A device's replay counts are kept by their UTC day of database
time (``utc_day``): the days before yesterday go, on the key that leads with the organization and the day. The rows
that exist before an organization is known (device authorizations, console sign-in attempts, the broker's codes) are
cleaned globally. A person confirmation's summary names the people the change concerns, so the batch that deletes the
confirmation erases its summary text in the same statement (``erases``). A provider test holds the claims of the
admin who ran it and goes with them; its pass lets an admin turn the provider on until 24 hours after it, so a test
goes a day after it ended (``kept`` while it ended inside the day), and one whose sign-in never came back a day after
it started; the provider's ``passed_test_id`` goes to null with it, through its foreign key.

Only rows no ``as_of`` read needs are removed here. Ended claims are tracked state: removing them is a journaled
change (``retention.state_removed``, one entry per batch, ADR 0036), so ``as_of`` before the cleanup still finds them
in ``claims_history``; the coordination context runs that cleanup with its journal entry. Ended sessions past the
journal retention go the same way, journaled by the execution context's ``SessionRetention``: :class:`EndedSessions`
runs each batch's SQL (``baton_sessions_apply_retention``, revision 0057) in the job's unit. So do identity links
whose 7 days ended before the cutoff, journaled by the identity context's ``IdentityLinkRetention`` with the batches
of :class:`EndedIdentityLinks`, each erasing the reasons of the links it deletes.

Journal partitions are created three months ahead and dropped once retention left them empty, through the
security-definer functions; the journal's own retention (a checkpoint, then ``baton_journal_apply_retention`` per
chain) is the journal context's job, through its ``RetentionGateway``. History rows and journal positions follow each
organization's own retention (``baton_history_apply_retention``, ADR 0036): history partitions hold every
organization's month, so the daily job removes one organization's ended versions in batches, each from where the
organization's mark says the last one stopped, and the month is dropped once every organization emptied it; nothing
is removed under a legal hold.

The methods carry their schedules (pyfly ``@scheduled`` with a cluster lock, so one replica runs each tick; each lock
is the method's name under ``baton.``, the namespace of every lock of the server's jobs, so no two jobs share one) and
their locks' ttls: pyfly cancels a run still going at its ttl, which then counts as failed (``BatonScheduledJobStale``
fires after two), so each ttl sits well above the run measured on a backlog of the NFR-6 data set
(test_maintenance_nfr6.py, PostgreSQL 17 on an Apple M-series laptop) and below the job's own period.
:class:`MaintenanceJobs` is a ``@service`` bean; each batch is one pyfly unit (``TransactionTemplate``) with the
organization bound, so the tenant customizer sets it after ``BEGIN``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta

from pyfly.container import service
from pyfly.data.transaction import TransactionTemplate
from pyfly.logging import get_logger
from pyfly.scheduling import scheduled
from sqlalchemy import text

from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.statements import unit_session

_log = get_logger(__name__)

JOURNAL_RETENTION = None
"""The retention of a cleanup that follows the organization's journal retention (``retention_months``)."""


class HistoryRetentionError(RuntimeError):
    """The night's history retention failed for some organizations: each kept its history for the next night, the
    others' was removed. Raised once every organization ran, so the scheduler logs the run as failed."""

    def __init__(self, failed: Sequence[uuid.UUID], organizations: int, removed: int) -> None:
        super().__init__(
            f"history retention failed for {len(failed)} of {organizations} organizations "
            f"({removed} rows removed from the others): {', '.join(str(org_id) for org_id in failed)}"
        )
        self.failed = tuple(failed)
        self.removed = removed


@dataclass(frozen=True, slots=True)
class Cleanup:
    table: str
    age_column: str
    keep: timedelta | None  # None: the organization's journal retention, and nothing under a legal hold
    per_organization: bool = True
    per_member: bool = False  # walk each member's rows on the index that leads with (org_id, member_id, age_column)
    kept: str | None = None  # rows past the cutoff that stay, as a condition on the row ``x``
    only: str | None = None  # the only rows it removes, as a condition on ``x``: its index's partial predicate
    erases: str | None = None  # a column naming a text of the row's that goes with it (on the age column's index)
    floor: bool = False  # raises the organization's activity retention floor to its cutoff in each batch's unit
    utc_day: bool = False  # the age column is a UTC day (date): the days before the cutoff's UTC day go


STANDING_ASKS = "x.done_at IS NULL AND x.kind = 'notice' AND x.ref_type IN ('lessons', 'placeholder')"
"""Open standing asks (inbox ``StandingAsks``): the knowledge context's ``lessons:<prj_ id>`` and the inbox's
``placeholder:<mbr_ id>``, the only ref types that keep one."""

CLEANUPS: tuple[Cleanup, ...] = (
    Cleanup("live_events", "created_at", timedelta(hours=2)),
    Cleanup("session_notices", "created_at", timedelta(days=7)),
    Cleanup("idempotency_keys", "created_at", timedelta(hours=24)),
    Cleanup("client_events", "received_at", timedelta(days=30)),
    Cleanup("watch_client_events", "received_at", timedelta(days=30)),
    # a device's replays count to its UTC day of database time: today's decides, yesterday's stays for a replay whose
    # unit began before midnight and commits after it; the key leads with (org_id, day), so a batch reads its rows
    Cleanup("replay_counts", "day", timedelta(days=1), utc_day=True),
    Cleanup("runner_token_uses", "used_until", timedelta(0)),
    Cleanup("active_intervals", "last_event_at", JOURNAL_RETENTION, floor=True),
    Cleanup("inbox_items", "created_at", JOURNAL_RETENTION, per_member=True, kept=STANDING_ASKS),
    Cleanup("device_authorizations", "expires_at", timedelta(days=1), per_organization=False),
    Cleanup("console_login_attempts", "created_at", timedelta(minutes=10), per_organization=False),
    Cleanup("console_pending_sign_ins", "expires_at", timedelta(0), per_organization=False),
    Cleanup("broker_codes", "expires_at", timedelta(0), per_organization=False),
    # the admin's claims go with the test; a pass lets an admin turn the provider on until 24 hours after it, so a
    # test goes a day after it ended, one that never ended a day after it started
    Cleanup(
        "identity_provider_tests",
        "started_at",
        timedelta(hours=24),
        kept="x.ended_at IS NOT NULL AND x.ended_at >= :cutoff",
    ),
    # the summary names the people the change concerns: it goes with its confirmation
    Cleanup("person_confirmations", "expires_at", timedelta(days=1), erases="summary_text_id"),
    # 30 days past its absolute end, 12 hours after it began: at least 30 days after it ended (CO-38)
    Cleanup("console_sessions", "expires_at", timedelta(days=30)),
    # the email of someone who never joined, 30 days past its end; an accepted one is its member's (CO-38)
    Cleanup("invitations", "expires_at", timedelta(days=30), only="x.accepted_at IS NULL"),
)

_ORGANIZATIONS = text("SELECT baton.baton_organizations()")
_JOURNAL_CUTOFF = text(
    "SELECT CASE WHEN o.legal_hold THEN NULL ELSE now() - make_interval(months => o.retention_months) END "
    "FROM baton.organizations o WHERE o.id = :org_id FOR SHARE OF o"
)
"""The cutoff of a journal-retention cleanup, read in the batch's own unit with the organization ``FOR SHARE``: a
legal hold that commits while the batch runs waits for it, so no batch deletes after a hold."""
_RAISE_FLOOR = text(
    "INSERT INTO baton.activity_retention_floors AS f (org_id, cutoff) VALUES (:org_id, :cutoff) "
    "ON CONFLICT (org_id) DO UPDATE SET cutoff = EXCLUDED.cutoff, raised_at = now() WHERE f.cutoff < EXCLUDED.cutoff"
)
"""The organization's activity retention floor raised to the cutoff a batch applies, in the batch's unit and before it
removes, never lowered, as ``baton_sessions_apply_retention`` raises it: a month a batch may begin to remove stays
refused to the accounting reads whatever the retention or a legal hold says later (revision 0086)."""
_ENSURE_PARTITIONS = text("SELECT baton.baton_journal_ensure_partitions(:months_ahead)")
_LEGAL_HOLD = text("SELECT o.legal_hold FROM baton.organizations o WHERE o.id = :org_id")
_HISTORY_RETENTION = text("SELECT baton.baton_history_apply_retention(:org_id, :batch_size)")
_DROP_EMPTY_PARTITIONS = text("SELECT baton.baton_journal_drop_empty_partitions()")
_SESSION_RETENTION = text("SELECT r.removed, r.cutoff FROM baton.baton_sessions_apply_retention(:org_id, :limit) r")
_IDENTITY_LINK_RETENTION = text(
    "WITH batch AS MATERIALIZED (SELECT x.ctid AS row_id, x.reason_text_id AS text_id FROM baton.identity_links x "
    "WHERE x.org_id = :org_id AND x.expires_at < :cutoff ORDER BY x.expires_at LIMIT :limit FOR UPDATE OF x), "
    "erased AS (UPDATE baton.texts t SET body = NULL, salt = NULL, erased_at = now() "
    "WHERE t.org_id = :org_id AND t.id = ANY (ARRAY(SELECT b.text_id FROM batch b)) AND t.erased_at IS NULL) "
    "DELETE FROM baton.identity_links WHERE ctid = ANY (ARRAY(SELECT b.row_id FROM batch b))"
)
"""A batch of the organization's links whose 7 days ended before the cutoff (used, revoked or expired: a link ends by
its ``expires_at``), on ``identity_links_age_ix``; the history trigger keeps each one's last version. The reason an
admin wrote names the person the link moves, so the batch erases the reasons of the links it deletes in the same
statement, as a confirmation's summary goes with it: body and salt cleared, ``erased_at`` set, the commitment kept,
found on ``texts_pkey`` by the batch's ids."""


def batch_statement(cleanup: Cleanup) -> str:
    # The table and column names come from CLEANUPS above, never from input.
    kept = f" AND NOT ({cleanup.kept})" if cleanup.kept else ""
    cutoff = "CAST(timezone('UTC', CAST(:cutoff AS timestamptz)) AS date)" if cleanup.utc_day else ":cutoff"
    kept += f" AND ({cleanup.only})" if cleanup.only else ""
    if cleanup.per_member:
        # One index range per member the tenant policy shows, so a batch reads the rows below the cutoff and the
        # members, never the organization's newer rows; a member's range stops at the batch size.
        return (
            f"DELETE FROM baton.{cleanup.table} WHERE ctid = ANY (ARRAY("  # noqa: S608
            f"SELECT r.ctid FROM baton.members m CROSS JOIN LATERAL ("
            f"SELECT x.ctid FROM baton.{cleanup.table} x WHERE x.org_id = m.org_id AND x.member_id = m.id "
            f"AND x.{cleanup.age_column} < {cutoff}{kept} LIMIT :batch_size) r LIMIT :batch_size))"
        )
    if cleanup.erases:
        # The batch's rows locked, so the texts erased are those of the rows deleted, in the same statement: body and
        # salt cleared, erased_at set and the commitment kept, as a member's erasure erases texts. The texts are found
        # on their key by the batch's ids (one organization's: the cleanup runs per organization), never by a join
        # the planner may answer by reading every text.
        return (
            f"WITH batch AS MATERIALIZED (SELECT x.ctid AS row_id, x.org_id, x.{cleanup.erases} AS text_id "  # noqa: S608
            f"FROM baton.{cleanup.table} x WHERE x.{cleanup.age_column} < {cutoff}{kept} "
            f"ORDER BY x.{cleanup.age_column} LIMIT :batch_size FOR UPDATE OF x), "
            "erased AS (UPDATE baton.texts t SET body = NULL, salt = NULL, erased_at = now() "
            "WHERE t.org_id = ANY (ARRAY(SELECT DISTINCT b.org_id FROM batch b)) "
            "AND t.id = ANY (ARRAY(SELECT b.text_id FROM batch b)) AND t.erased_at IS NULL) "
            f"DELETE FROM baton.{cleanup.table} WHERE ctid = ANY (ARRAY(SELECT b.row_id FROM batch b))"
        )
    return (
        f"DELETE FROM baton.{cleanup.table} WHERE ctid = ANY (ARRAY("  # noqa: S608
        f"SELECT x.ctid FROM baton.{cleanup.table} x WHERE x.{cleanup.age_column} < {cutoff}{kept} "
        f"ORDER BY x.{cleanup.age_column} LIMIT :batch_size))"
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

    @scheduled(fixed_delay=timedelta(minutes=1), lock="baton.remove-expired-live-events", lock_ttl=timedelta(minutes=5))
    async def remove_expired_live_events(self) -> int:
        """Live events past their two hours. Two hours of the data set's events, 50,000 (a run's backlog after the
        job stalled that long), took 0.07 s; the ttl bounds a run held up on a lock."""
        return await self._clean([cleanup for cleanup in CLEANUPS if cleanup.table == "live_events"])

    @scheduled(
        fixed_delay=timedelta(minutes=10), lock="baton.remove-expired-idempotency-keys", lock_ttl=timedelta(minutes=5)
    )
    async def remove_expired_idempotency_keys(self) -> int:
        """Idempotency keys past their 24 hours: ten minutes' worth a run, through ``idempotency_keys_age_ix``, in
        batches as fast as the live events' (the data set holds no keys, so none was measured)."""
        return await self._clean([cleanup for cleanup in CLEANUPS if cleanup.table == "idempotency_keys"])

    @scheduled(fixed_delay=timedelta(hours=1), lock="baton.remove-expired-rows", lock_ttl=timedelta(minutes=50))
    async def remove_expired_rows(self) -> int:
        """Every cleanup of CLEANUPS (live events and idempotency keys also have their faster schedules above).

        The largest run is the first after the inbox cleanup ships, or after an organization shortens its retention:
        150,766 inbox items past a 3-month retention and 50,000 live events took 0.45 to 0.48 s, every other cleanup
        one empty probe. The ttl is the hourly jobs' 50 minutes, below the hour between runs."""
        return await self._clean(list(CLEANUPS))

    @scheduled(cron="17 3 * * *", lock="baton.maintain-journal-partitions", lock_ttl=timedelta(minutes=10))
    async def maintain_journal_partitions(self, months_ahead: int = 3) -> tuple[int, int]:
        """Create the coming months' partitions; drop the past months retention emptied (off-peak: DETACH and
        DROP take ACCESS EXCLUSIVE on the parent with a 500 ms lock timeout, and a busy month waits a day).
        Dropping the two months the history retention emptied took 0.13 to 0.26 s."""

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

    @scheduled(cron="47 3 * * *", lock="baton.remove-expired-history", lock_ttl=timedelta(hours=1))
    async def remove_expired_history(self) -> int:
        """Each organization's history rows and journal positions older than its retention, a batch per unit until
        a batch removes nothing; an organization under a legal hold keeps them (the definer function refuses).

        Each batch starts where the organization's mark says its rows past the cutoff begin (revision 0059), so it
        reads the rows it removes and none that an earlier batch removed, in this run or the next. A retention cut
        from 13 to 3 months on the NFR-6 data set, which removes most of its year of history at once (20.4 million
        versions and positions in 3,471 batches), took 84 s through this job (53 s for the batches alone, called from
        SQL: 12.5 ms at the median, 209 ms at most), and the next run's pass that finds none 0.01 s; before the mark
        and the retention indexes it took 376 s, each batch rescanning the months it had emptied (112 ms at the
        median). The ttl of an hour leaves room for slower disks,
        a cold cache and an organization of many times the data set, and stays far inside the day between runs; a run
        cut at it keeps the batches it committed, and the next night goes on from the mark.

        An organization whose batch fails is logged and left for the next night while the others run; once they all
        ran, :class:`HistoryRetentionError` names the organizations that failed, so the scheduler reports the run as
        failed and a night where every organization failed never reads as a success."""
        removed = 0
        failed: list[uuid.UUID] = []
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

            async def batch(org_id: uuid.UUID = org_id) -> int:
                async with unit_session() as session:
                    result = await session.execute(
                        _HISTORY_RETENTION, {"org_id": org_id, "batch_size": self._batch_size}
                    )
                    return int(result.scalar_one())

            try:
                while (deleted := await _in_unit(settings, batch)) > 0:
                    removed += deleted
            except Exception:
                # one organization's refusal (a legal hold set after the read above) or failure keeps its history
                # for the next night; the organizations after it still run, as the session retention does
                _log.exception("history retention failed", org_id=str(org_id))
                failed.append(org_id)
        if failed:
            raise HistoryRetentionError(failed, len(organizations), removed)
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
        statement = text(batch_statement(cleanup))
        removed = 0
        while True:

            async def batch() -> int:
                cutoff = await self._cutoff(cleanup, org_id)
                if cutoff is None:
                    return 0
                async with unit_session() as session:
                    if cleanup.floor:
                        await session.execute(_RAISE_FLOOR, {"org_id": org_id, "cutoff": cutoff})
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


@service
class EndedSessions:
    """The SQL of the ended sessions' retention (D548, D573), in the caller's unit of work: the caller journals each
    batch it removed as ``retention.state_removed``, which gives the unit its position."""

    async def organizations(self) -> list[uuid.UUID]:
        """Every organization (``baton_organizations()``, as the resolver)."""
        async with unit_session() as session:
            return [row[0] for row in await session.execute(_ORGANIZATIONS)]

    async def remove_past_retention(self, org_id: uuid.UUID, limit: int) -> tuple[int, dt.datetime]:
        """One batch of at most ``limit`` sessions of the organization that ended before its journal retention's
        cutoff, with the rows that are only theirs; the records that stay let go of them. Answers the sessions
        removed and the cutoff; an organization under a legal hold removes none."""
        async with unit_session() as session:
            row = (await session.execute(_SESSION_RETENTION, {"org_id": org_id, "limit": limit})).one()
        return int(row.removed), row.cutoff


@service
class EndedIdentityLinks:
    """The SQL of the identity links' retention, in the caller's unit of work: the caller journals each batch it
    removed as ``retention.state_removed``, which gives the unit its position. A link is tracked state, so its last
    version stays in ``identity_links_history`` for ``as_of`` reads; its reason text is erased, its commitment kept."""

    async def organizations(self) -> list[uuid.UUID]:
        """Every organization (``baton_organizations()``, as the resolver)."""
        async with unit_session() as session:
            return [row[0] for row in await session.execute(_ORGANIZATIONS)]

    async def remove_past_retention(self, org_id: uuid.UUID, limit: int) -> tuple[int, dt.datetime | None]:
        """One batch of at most ``limit`` links of the organization whose 7 days ended before its journal retention's
        cutoff, with their reasons erased, read with the organization ``FOR SHARE`` in this unit, so a legal hold set
        meanwhile waits for it. Answers the links removed and the cutoff; an organization under a legal hold removes
        none (no cutoff)."""
        async with unit_session() as session:
            cutoff = (await session.execute(_JOURNAL_CUTOFF, {"org_id": org_id})).scalar_one_or_none()
            if cutoff is None:
                return 0, None
            result = await session.execute(
                _IDENTITY_LINK_RETENTION, {"org_id": org_id, "cutoff": cutoff, "limit": limit}
            )
        return int(result.rowcount), cutoff  # type: ignore[attr-defined]
