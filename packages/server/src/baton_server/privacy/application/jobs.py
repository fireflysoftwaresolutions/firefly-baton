"""The data request jobs: the work that is due (exports, approved erasures, ended download windows) and the
retention of finished requests.

``run`` every 30 seconds on every replica without a job lock, as the handoff timers do: it reads the organizations
in a resolver unit, then each organization's due requests, and handles each in a unit of its own that takes the row
``FOR UPDATE SKIP LOCKED``, so two replicas never both work on one. An export's take counts the try and holds the
export with a lease (``data_requests.lease_end``) that ends past the snapshot's 600-second transaction timeout, in
the unit that takes the row, and commits; the due requests skip an export whose lease has not ended, so two replicas
never read one export at once (D661). The export then reads the member's data in a ``REPEATABLE READ READ ONLY``
unit of its own, one snapshot for every category, with its timeouts raised for those long reads (data-model.md,
"Units of work"), and stores it in a third unit that takes the row again and clears the lease; it is done well
within its hour. A failure in one organization or request is logged and the next one goes on; the request stays
due for the next pass. An export's failed read or store releases its lease in a fourth unit, which takes the row
again, so the next pass tries again; a replica that dies during the read leaves its lease to end, its try counted.
The third and the fourth unit wait for the row's lock, which another replica's take holds only for a moment: a
skipped row would lose the document read, or keep the lease, and leave the export waiting out its lease.
After the fifth try the export ends ``failed`` (D647): in the fourth unit when that try failed, or in the take that
finds five tries counted when it never finished.

``retain`` once a day on one replica (pyfly's cluster lock) deletes, per organization, the completed requests that
ended and the refused or failed ones asked for longer ago than the organization's journal retention; a legal hold
stops it. An organization whose deletes fail keeps its requests for the next night while the others run, and the run
then ends failed (``DataRequestRetentionError``).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from datetime import timedelta

from pyfly.container import service
from pyfly.data import Isolation, transactional
from pyfly.logging import get_logger
from pyfly.scheduling import scheduled

from baton_server.privacy.application.ports import DataRequestRepository, ExportReads, People
from baton_server.privacy.application.work import DataRequestWork, ExportDue, Outcome
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.retryable import retry_transient

RUN_REQUEST_ID = "data-request-work"
RETAIN_REQUEST_ID = "data-request-retention"
BATCH = 50
_log = get_logger(__name__)


class DataRequestRetentionError(RuntimeError):
    """The night's retention of finished data requests failed for some organizations: each kept its requests for the
    next night, the others' past their retention were deleted. Raised once every organization ran, so the scheduler
    logs the run as failed."""

    def __init__(self, failed: Sequence[uuid.UUID], organizations: int, removed: int) -> None:
        super().__init__(
            f"data request retention failed for {len(failed)} of {organizations} organizations "
            f"({removed} requests removed from the others): {', '.join(str(org_id) for org_id in failed)}"
        )
        self.failed = tuple(failed)
        self.removed = removed


def months_before(moment: dt.datetime, months: int) -> dt.datetime:
    """``moment`` minus ``months`` calendar months, the day clamped to the target month's length."""
    index = moment.year * 12 + moment.month - 1 - months
    year, month = divmod(index, 12)
    month += 1
    following = dt.date(year + (month == 12), month % 12 + 1, 1)
    last_day = (following - dt.timedelta(days=1)).day
    return moment.replace(year=year, month=month, day=min(moment.day, last_day))


@service
class DataRequestJobs:
    def __init__(
        self,
        work: DataRequestWork,
        requests: DataRequestRepository,
        people: People,
        reads: ExportReads,
        clock: DatabaseClock,
    ) -> None:
        self._work = work
        self._requests = requests
        self._people = people
        self._reads = reads
        self._clock = clock

    @scheduled(fixed_delay=timedelta(seconds=30))
    async def run(self) -> dict[Outcome, int]:
        """One pass over every organization; answers what it did, by outcome."""
        done: dict[Outcome, int] = {}
        for org_id in await self._organizations(RUN_REQUEST_ID):
            with bind_transaction_settings(TransactionSettings.system(org_id, RUN_REQUEST_ID)):
                try:
                    due = await self._due(org_id)
                except Exception:
                    _log.exception("data request pass failed", org_id=str(org_id))
                    continue
                for request_id in due:
                    try:
                        outcome = await self._process(org_id, request_id)
                    except Exception:
                        _log.exception("data request failed", org_id=str(org_id), data_request=str(request_id))
                        continue
                    done[outcome] = done.get(outcome, 0) + 1
        return done

    @scheduled(cron="40 3 * * *", lock="baton.data-request-retention", lock_ttl=dt.timedelta(minutes=50))
    async def retain(self) -> int:
        """Delete finished requests older than each organization's retention; answers how many.

        An organization whose deletes fail is logged and keeps its requests for the next night while the others run;
        once they all ran, :class:`DataRequestRetentionError` names the organizations that failed, so the scheduler
        reports the run as failed and a night where every organization failed never reads as a success."""
        removed = 0
        failed: list[uuid.UUID] = []
        organizations = await self._organizations(RETAIN_REQUEST_ID)
        for org_id in organizations:
            with bind_transaction_settings(TransactionSettings.system(org_id, RETAIN_REQUEST_ID)):
                try:
                    removed += await self._retain(org_id)
                except Exception:
                    _log.exception("data request retention failed", org_id=str(org_id))
                    failed.append(org_id)
        if failed:
            raise DataRequestRetentionError(failed, len(organizations), removed)
        return removed

    async def _organizations(self, request_id: str) -> list[uuid.UUID]:
        with bind_transaction_settings(TransactionSettings.resolver(request_id)):
            return await self._organization_ids()

    @transactional(read_only=True)
    async def _organization_ids(self) -> list[uuid.UUID]:
        return await self._people.organization_ids()

    @transactional(read_only=True)
    async def _due(self, org_id: uuid.UUID) -> list[uuid.UUID]:
        return await self._requests.due(org_id, await self._clock.now(), BATCH)

    async def _process(self, org_id: uuid.UUID, request_id: uuid.UUID) -> Outcome:
        step = await self._take(org_id, request_id)
        if not isinstance(step, ExportDue):
            return step
        try:
            document = await self._snapshot(org_id, step.member_id)
            return await self._finish(org_id, request_id, document)
        except Exception:
            _log.exception("data export try failed", org_id=str(org_id), data_request=str(request_id))
            return await self._failed_try(org_id, request_id, step.lease_end)

    @retry_transient
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _take(self, org_id: uuid.UUID, request_id: uuid.UUID) -> Outcome | ExportDue:
        return await self._work.process(org_id, request_id)

    # Never run again here: a failed snapshot is one failed try under the export's lease, which the next pass retries.
    @transactional(isolation=Isolation.REPEATABLE_READ, read_only=True)
    async def _snapshot(self, org_id: uuid.UUID, member_id: uuid.UUID) -> bytes:
        await self._reads.lift_timeouts()
        return await self._work.document(org_id, member_id)

    @retry_transient
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _finish(self, org_id: uuid.UUID, request_id: uuid.UUID, document: bytes) -> Outcome:
        return await self._work.finish_export(org_id, request_id, document)

    @retry_transient
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _failed_try(self, org_id: uuid.UUID, request_id: uuid.UUID, lease_end: dt.datetime) -> Outcome:
        return await self._work.failed_try(org_id, request_id, lease_end)

    @retry_transient
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _retain(self, org_id: uuid.UUID) -> int:
        organization = await self._people.organization(org_id)
        if organization.legal_hold:
            return 0
        cutoff = months_before(await self._clock.now(), organization.retention_months)
        return await self._requests.delete_finished_before(org_id, cutoff)
