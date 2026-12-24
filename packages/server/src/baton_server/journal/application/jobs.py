"""The journal's timers: hourly checkpoints, daily retention, and the checkpoint sink's state (R9, ADR 0037).

``checkpoints`` runs at five past every hour on one replica (pyfly's PostgreSQL lock): each organization's chains,
a page of 100 per unit, get a checkpoint when they changed in the last day and have entries past their latest one
(``JournalService.checkpoint_page``), or when they grew by 10,000 entries. Looking back a day rather than an hour
lets a missed tick catch up; a chain checkpointed since has nothing past its checkpoint and gets none.

``retention`` runs daily at 02:20 on one replica, a page of 50 chains per unit, each chain after its retention
checkpoint, with the organization's ``retention_months``; nothing is removed under a legal hold. It ends before the
03:05 checkpoint tick and the 03:17 partition maintenance (``shared.persistence.maintenance``), which drops the months
it emptied. An organization whose retention fails keeps its journal for the next night while the others run, and the
run then ends failed (``JournalRetentionError``).

``sink_health`` runs every 30 seconds on every replica: it retries this replica's checkpoints that could not be
written, a unit per organization, once the sink is writable again, and sets ``baton_checkpoint_sink_healthy``.
``stale_chains`` runs every 5 minutes on every replica and sets ``baton_checkpoint_stale_chains`` from the
database's record of sink writes, so every replica reports the same count. Both keep the last state for the
replica's readiness details (``CheckpointSinkReadiness``). A failure in one organization is logged and the next one
goes on.

``verify_state`` (``StateVerificationJob``) runs daily at 03:40 on one replica, after retention, the 03:05
checkpoints and the 03:17 partition maintenance: every organization's state against its journal, one family at a
time, each family past the 20-second budget one project at a time (the projects its journal entries and its state
rows name) and then over the subjects of no project; a disagreement counts in
``baton_journal_verification_failures_total``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from pyfly.container import service
from pyfly.data import Isolation, transactional
from pyfly.logging import get_logger
from pyfly.scheduling import scheduled

from baton_server.journal.application.ports import RetentionGateway
from baton_server.journal.application.services import (
    CHECKPOINT_PAGE,
    RETENTION_PAGE,
    ChainPass,
    CheckpointWriter,
    JournalService,
    SinkState,
)
from baton_server.journal.application.state_verification import OverBudget, StateVerification, StateVerifier
from baton_server.journal.domain.state import NO_PROJECT, Family
from baton_server.journal.domain.verification import Checkpoint
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Conflict
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.observability.metrics import BatonMetrics

CHECKPOINTS_REQUEST_ID = "journal-checkpoints"
RETENTION_REQUEST_ID = "journal-retention"
SINK_REQUEST_ID = "journal-checkpoint-sink"
STATE_REQUEST_ID = "journal-state-verification"
CHECKPOINT_LOOK_BACK = dt.timedelta(days=1)
_log = get_logger(__name__)


class JournalRetentionError(RuntimeError):
    """The night's journal retention failed for some organizations: each kept its journal for the next night, the
    others' entries past their retention were removed. Raised once every organization ran, so the scheduler logs the
    run as failed."""

    def __init__(self, failed: Sequence[uuid.UUID], organizations: int, removed: int) -> None:
        super().__init__(
            f"journal retention failed for {len(failed)} of {organizations} organizations "
            f"({removed} entries removed from the others): {', '.join(str(org_id) for org_id in failed)}"
        )
        self.failed = tuple(failed)
        self.removed = removed


@dataclass(frozen=True, slots=True)
class SinkReport:
    """The checkpoint sink as this replica last saw it."""

    writable: bool
    unwritten: int
    failed_writes: int
    stale_chains: int | None
    """None until the first count."""


@service
class JournalJobs:
    def __init__(
        self,
        journal: JournalService,
        writer: CheckpointWriter,
        retention: RetentionGateway,
        clock: DatabaseClock,
        metrics: BatonMetrics,
    ) -> None:
        self._journal = journal
        self._writer = writer
        self._retention = retention
        self._clock = clock
        self._metrics = metrics
        self._writable = False
        self._stale: int | None = None

    @scheduled(cron="5 * * * *", lock="baton.journal-checkpoints", lock_ttl=dt.timedelta(minutes=50))
    async def checkpoints(self) -> int:
        """This hour's checkpoints of every organization; returns how many were written."""
        written = 0
        for org_id in await self._organizations(CHECKPOINTS_REQUEST_ID):
            with bind_transaction_settings(TransactionSettings.system(org_id, CHECKPOINTS_REQUEST_ID)):
                try:
                    page = PageRequest(limit=CHECKPOINT_PAGE)
                    while True:
                        done = await self._checkpoint_page(org_id, page)
                        written += len(done.done)
                        if done.next_cursor is None:
                            break
                        page = PageRequest.of(CHECKPOINT_PAGE, done.next_cursor)
                except Exception:
                    _log.exception("journal checkpoints failed", org_id=str(org_id))
        return written

    @scheduled(cron="20 2 * * *", lock="baton.journal-retention", lock_ttl=dt.timedelta(minutes=40))
    async def retention(self) -> int:
        """The day's journal retention of every organization; returns the entries removed.

        An organization whose retention fails is logged and keeps its journal for the next night while the others
        run; once they all ran, :class:`JournalRetentionError` names the organizations that failed, so the scheduler
        reports the run as failed and a night where every organization failed never reads as a success."""
        removed = 0
        failed: list[uuid.UUID] = []
        organizations = await self._organizations(RETENTION_REQUEST_ID)
        for org_id in organizations:
            with bind_transaction_settings(TransactionSettings.system(org_id, RETENTION_REQUEST_ID)):
                try:
                    page = PageRequest(limit=RETENTION_PAGE)
                    while True:
                        done = await self._retention_page(org_id, page)
                        removed += sum(count for _, count in done.done)
                        if done.next_cursor is None:
                            break
                        page = PageRequest.of(RETENTION_PAGE, done.next_cursor)
                except Exception:
                    _log.exception("journal retention failed", org_id=str(org_id))
                    failed.append(org_id)
        if failed:
            raise JournalRetentionError(failed, len(organizations), removed)
        return removed

    @scheduled(fixed_delay=dt.timedelta(seconds=30))
    async def sink_health(self) -> bool:
        """Retry this replica's unwritten checkpoints when the sink is writable; returns whether it is healthy."""
        self._writable = await self._journal.sink_writable()
        if self._writable:
            for org_id in sorted({checkpoint.org_id for checkpoint in self._writer.pending()}):
                with bind_transaction_settings(TransactionSettings.system(org_id, SINK_REQUEST_ID)):
                    try:
                        await self._retry(org_id)
                    except Exception:
                        _log.exception("checkpoint sink retry failed", org_id=str(org_id))
        healthy = self._writable and not self._writer.pending()
        self._metrics.checkpoint_sink_healthy(healthy)
        return healthy

    @scheduled(fixed_delay=dt.timedelta(minutes=5))
    async def stale_chains(self) -> int:
        """Count the chains of every organization that wait more than 2 hours for a checkpoint in the sink."""
        stale = 0
        for org_id in await self._organizations(SINK_REQUEST_ID):
            with bind_transaction_settings(TransactionSettings.system(org_id, SINK_REQUEST_ID)):
                try:
                    stale += len((await self._sink_state(org_id)).stale_chains)
                except Exception:
                    _log.exception("counting stale checkpoint chains failed", org_id=str(org_id))
        self._stale = stale
        self._metrics.checkpoint_stale_chains(stale)
        return stale

    def report(self) -> SinkReport:
        return SinkReport(self._writable, len(self._writer.pending()), self._writer.failed_writes, self._stale)

    async def _organizations(self, request_id: str) -> list[uuid.UUID]:
        with bind_transaction_settings(TransactionSettings.resolver(request_id)):
            return await self._all_organizations()

    @transactional(read_only=True)
    async def _all_organizations(self) -> list[uuid.UUID]:
        return await self._retention.organizations()

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _checkpoint_page(self, org_id: uuid.UUID, page: PageRequest) -> ChainPass[Checkpoint]:
        since = await self._clock.now() - CHECKPOINT_LOOK_BACK
        return await self._journal.checkpoint_page(org_id, since, page)

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _retention_page(self, org_id: uuid.UUID, page: PageRequest) -> ChainPass[tuple[uuid.UUID, int]]:
        months = await self._retention.retention_months(org_id)
        return await self._journal.retention_page(org_id, months, page)

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _retry(self, org_id: uuid.UUID) -> int:
        return await self._writer.retry_unwritten(org_id)

    @transactional(read_only=True)
    async def _sink_state(self, org_id: uuid.UUID) -> SinkState:
        return await self._journal.sink_state(org_id)


@dataclass(frozen=True, slots=True)
class StateCheck:
    """One verification of the nightly job: an organization's family, over the organization or one project."""

    org_id: uuid.UUID
    family: Family
    project_id: uuid.UUID | None
    """None for the whole organization; ``NO_PROJECT`` for the subjects of no project."""
    agree: bool | None
    """None when it did not run to the end: past its budget, or another verification of the organization ran."""
    over_budget: bool = False


@service
class StateVerificationJob:
    """The nightly state verification (ADR 0035 "Consequences"; the alert catalog's detection of a state verification
    that disagrees).

    At 03:40 on one replica (pyfly's PostgreSQL lock), after retention, the 03:05 checkpoints and the partition
    maintenance: every organization, one family at a time in walk order, each a ``verifyState`` of its own within the
    20-second budget (the lock and the walk in a ``REPEATABLE READ READ ONLY`` snapshot, then the
    ``journal.state_verified`` entry in a ``READ COMMITTED`` unit; no unit waits idle around the walk), attributed to
    the system. A family past the budget is verified one project at a time, the projects its journal entries and its
    state rows name (``StateVerifier.projects``: a row put in by hand in a project nothing else names is compared
    too), in project id order, then over the subjects of no project (``NO_PROJECT``: a run started outside a
    project, a claim of none); a narrowed walk past it too is logged and left for the next night. The projects are
    read at the head just before the narrowed walks: a project whose first row or entry comes later is walked the next
    night. A disagreement counts in ``baton_journal_verification_failures_total`` (the project's TypeID,
    empty for a walk over the whole organization or its subjects of no project). The job is the system's own, so the
    verifier's rate limit does not apply; another verification running in the organization (409) skips that family
    tonight. A failure in one organization is logged and the next one goes on.
    """

    def __init__(self, verifier: StateVerifier, retention: RetentionGateway, metrics: BatonMetrics) -> None:
        self._verifier = verifier
        self._retention = retention
        self._metrics = metrics

    @scheduled(cron="40 3 * * *", lock="baton.journal-state-verification", lock_ttl=dt.timedelta(hours=3))
    async def verify_state(self) -> list[StateCheck]:
        """Tonight's verification of every organization; answers every check in the order it ran."""
        checks: list[StateCheck] = []
        with bind_transaction_settings(TransactionSettings.resolver(STATE_REQUEST_ID)):
            organizations = await self._organizations()
        for org_id in organizations:
            with bind_transaction_settings(TransactionSettings.system(org_id, STATE_REQUEST_ID)):
                try:
                    for family in Family:
                        checks.extend(await self._family(org_id, family))
                except Exception:
                    _log.exception("nightly state verification failed", org_id=str(org_id))
        return checks

    async def _family(self, org_id: uuid.UUID, family: Family) -> list[StateCheck]:
        whole = await self._check(org_id, family, None)
        if not whole.over_budget:
            return [whole]
        checks = [whole]
        for project_id in (*await self._projects(org_id, family), NO_PROJECT):
            checks.append(await self._check(org_id, family, project_id))
        return checks

    async def _check(self, org_id: uuid.UUID, family: Family, project_id: uuid.UUID | None) -> StateCheck:
        try:
            outcome = await self._verify(org_id, family, project_id)
        except OverBudget:
            if project_id is not None:
                _log.warning(
                    "nightly state verification past its budget",
                    org_id=str(org_id),
                    family=family.value,
                    project_id="none" if project_id == NO_PROJECT else str(project_id),
                )
            return StateCheck(org_id, family, project_id, None, over_budget=True)
        except Conflict:
            _log.warning("another state verification ran; skipped tonight", org_id=str(org_id), family=family.value)
            return StateCheck(org_id, family, project_id, None)
        if not outcome.agree:
            self._metrics.verification_failed(None if project_id == NO_PROJECT else project_id)
            _log.error(
                "nightly state verification disagrees",
                org_id=str(org_id),
                family=family.value,
                position=outcome.position,
            )
        return StateCheck(org_id, family, project_id, outcome.agree)

    async def _verify(self, org_id: uuid.UUID, family: Family, project_id: uuid.UUID | None) -> StateVerification:
        outcome, _ = await self._verifier.verify(org_id, [family], Attribution.system(org_id), project_id=project_id)
        return outcome

    @transactional(read_only=True)
    async def _organizations(self) -> list[uuid.UUID]:
        return await self._retention.organizations()

    @transactional(read_only=True)
    async def _projects(self, org_id: uuid.UUID, family: Family) -> list[uuid.UUID]:
        return await self._verifier.projects(org_id, family)
