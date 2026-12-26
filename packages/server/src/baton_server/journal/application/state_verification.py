"""``verifyState`` (R50.8, ADR 0035 decision 8): the state tables agree with the journal's ``after`` fold.

For each requested family (always in the order claims, work items, handoffs, runs) and each of its subject types,
the fold and the state as of the position ``P`` are walked side by side in subject id order, a page of each at a
time, and compared subject by subject (journal.domain.state). The first difference ends the walk; otherwise every
subject agreed. The outcome is journaled as ``journal.state_verified`` (values left out) and answered with the
entry's id.

Admins and auditors only, a project the caller can see (404 otherwise, before anything is read), one verification
per organization at a time (409 ``verification-running``, the lock held by the walk's unit), and a time budget: a walk
past it answers 503 so a caller narrows it to a family or a project instead of holding a snapshot open (every writing
unit commits within 30 seconds, BT002).

No unit waits idle for the walk past the runtime role's idle timeout (10 seconds, install.sql), which a walk over a
large organization outlasts: the walk runs in a ``REPEATABLE READ READ ONLY`` unit of its own that takes the lock
first, and the entry is recorded after it in a ``READ COMMITTED`` unit, the caller's when one is open. An open
caller's unit (the command gateway's, which stores the answer under its idempotency key) lifts its own idle timeout to
its transaction timeout before the walk; the nightly job opens none.

The rate limit (ADR 0035, "Threats": repeated full folds) refuses a repeat: the same verification, the same families
and project, at most once a minute in an organization, counted from the start of its walk, so a repeat of a walk
that ran past its budget is refused too (429 ``rate-limited`` with the seconds left). Another family or a project is
not a repeat, so a walk past its budget can be narrowed at once (the runbooks, the restore drill and the nightly
job). Like the REST limits (C-BE-20) the count is per replica; the organization's lock still allows one walk at a
time across replicas. The nightly job is the system's own and is not limited.
"""

from __future__ import annotations

import math
import time
import uuid
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from pyfly.container import service
from pyfly.data.transaction import Isolation, Propagation, TransactionTemplate, is_transaction_active

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import Journal
from baton_server.journal.application.ports import AsOf, PositionPort, Readers, StateFold, VerifiedState
from baton_server.journal.domain.state import SUBJECT_TYPES, Difference, Family, Folded, Stated, difference
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, RateLimited, Unavailable
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.ids import subject_typeid
from baton_server.shared.kernel.principal import OrgRole, Principal, Scope

PAGE = 500
"""Subjects read per statement on each side."""

BUDGET_SECONDS = 20.0
"""How long one verification may walk: under the 30 seconds a writing unit may stay open, with room to record."""

REPEAT_SECONDS = 60.0
"""How soon the same verification (the same families and project) may run again in an organization."""

type Walked = tuple[uuid.UUID, tuple[Family, ...], uuid.UUID | None]
"""What a verification walks: the organization, its families in walk order, and its project (None: all)."""


@dataclass(frozen=True, slots=True)
class StateVerification:
    """The outcome: the position verified up to, the subjects checked per family walked, and the first difference."""

    position: int
    families: tuple[Family, ...]
    checked: dict[str, int] = field(default_factory=dict[str, int])
    difference: Difference | None = None

    @property
    def agree(self) -> bool:
        return self.difference is None


class OverBudget(Unavailable):
    def __init__(self) -> None:
        super().__init__(
            "The state verification needs more than its time budget; verify one family or one project at a time.",
            retry_after_seconds=60,
        )


async def _pages[T](
    fetch: Callable[[str | None], Awaitable[tuple[Sequence[T], str | None]]], subject: Callable[[T], str]
) -> AsyncIterator[T]:
    """Every subject of one side in subject id order, a page at a time, until a page names no next cursor; a page
    out of order is a defect."""
    after: str | None = None
    last: str | None = None
    while True:
        page, following = await fetch(after)
        for found in page:
            key = subject(found)
            if last is not None and key <= last:
                raise RuntimeError(f"state verification read {key} after {last}: the pages are out of order")
            last = key
            yield found
        if following is None:
            return
        after = following


@service
class StateVerifier:
    def __init__(
        self,
        fold: StateFold,
        state: VerifiedState,
        positions: PositionPort,
        journal: Journal,
        *,
        readers: Readers | None = None,
    ) -> None:
        self._fold = fold
        self._state = state
        self._positions = positions
        self._journal = journal
        self._readers = readers
        self.budget_seconds = BUDGET_SECONDS
        self.repeat_seconds = REPEAT_SECONDS
        self.monotonic: Callable[[], float] = time.monotonic
        self._started: OrderedDict[Walked, float] = OrderedDict()

    @staticmethod
    def authorize(principal: Principal) -> None:
        if not principal.has_scope(Scope.JOURNAL_READ):
            raise Forbidden("The journal:read scope is required.")
        if principal.org_role not in (OrgRole.ADMIN, OrgRole.AUDITOR):
            raise Forbidden("State verification is for admins and auditors.")

    async def require_project(self, principal: Principal, project_id: uuid.UUID | None) -> None:
        """404 for a project the caller cannot see, an unknown one included (portfolio answers every project of the
        organization to an admin or auditor, within the token's projects). Without the project directory (no
        ``Readers`` bean, which pyfly injects as None) no project can be shown to be one the caller sees: refused
        too, never walked unchecked."""
        if project_id is None:
            return
        if self._readers is None or project_id not in await self._readers.visible_projects(principal):
            raise NotFound("project")

    def admit(self, org_id: uuid.UUID, families: Sequence[Family], project_id: uuid.UUID | None) -> None:
        """The rate limit, just before a walk starts: 429 for a repeat of a verification started less than
        ``repeat_seconds`` ago, with the seconds left; otherwise the walk counts from now."""
        now = self.monotonic()
        while self._started and next(iter(self._started.values())) <= now - self.repeat_seconds:
            self._started.popitem(last=False)
        walked: Walked = (org_id, tuple(family for family in Family if family in families), project_id)
        started = self._started.get(walked)
        if started is not None:
            raise RateLimited(
                max(1, math.ceil(started + self.repeat_seconds - now)),
                detail="This verification ran less than a minute ago; retry later or verify another family or project.",
            )
        self._started[walked] = now

    async def verify(
        self,
        org_id: uuid.UUID,
        families: Sequence[Family],
        attribution: Attribution,
        *,
        project_id: uuid.UUID | None = None,
        up_to_position: int | None = None,
        caller: Principal | None = None,
    ) -> tuple[StateVerification, uuid.UUID]:
        """The walk and its ``journal.state_verified`` entry (see the module documentation for the units).

        ``caller`` is the person who asked: in the walk's unit, before it reads, the project must be one they see
        (404), then the lock (409), then the rate limit (429). The nightly job, the system's own, names none: the
        lock alone."""
        if is_transaction_active():
            await self._fold.hold_for_walk()
        walk = TransactionTemplate(
            propagation=Propagation.REQUIRES_NEW, isolation=Isolation.REPEATABLE_READ, read_only=True
        )
        outcome = await walk.execute(self._locked_walk, org_id, families, project_id, up_to_position, caller)
        recording = TransactionTemplate(isolation=Isolation.READ_COMMITTED)
        return outcome, await recording.execute(self.record, org_id, attribution, outcome)

    async def _locked_walk(
        self,
        org_id: uuid.UUID,
        families: Sequence[Family],
        project_id: uuid.UUID | None,
        up_to_position: int | None,
        caller: Principal | None,
    ) -> StateVerification:
        if caller is not None:
            await self.require_project(caller, project_id)
        await self.lock(org_id)
        if caller is not None:
            self.admit(org_id, families, project_id)
        return await self.compare(org_id, families, project_id=project_id, up_to_position=up_to_position)

    async def lock(self, org_id: uuid.UUID) -> None:
        """In the walk's unit, before it reads: one verification per organization at a time."""
        if not await self._fold.try_lock(org_id):
            raise Conflict(
                ProblemType.VERIFICATION_RUNNING,
                "A state verification of this organization is running; retry when it has ended.",
            )

    async def compare(
        self,
        org_id: uuid.UUID,
        families: Sequence[Family],
        *,
        project_id: uuid.UUID | None = None,
        up_to_position: int | None = None,
    ) -> StateVerification:
        """In one ``REPEATABLE READ READ ONLY`` unit: the walk up to the position (the head by default)."""
        deadline = self.monotonic() + self.budget_seconds
        wanted = tuple(family for family in Family if family in families)
        target = up_to_position if up_to_position is not None else await self._positions.head(org_id)
        moment = await self._positions.resolve(org_id, target)
        removed = await self._fold.claims_removed_before(org_id, moment) if Family.CLAIMS in wanted else None
        checked: dict[str, int] = {}
        for family in wanted:
            checked[family.value] = 0
            for subject_type in SUBJECT_TYPES[family]:
                count, found = await self._walk(
                    org_id, family, subject_type, moment, project_id, removed, deadline=deadline
                )
                checked[family.value] += count
                if found is not None:
                    return StateVerification(moment.position, wanted, checked, found)
        return StateVerification(moment.position, wanted, checked)

    async def _walk(
        self,
        org_id: uuid.UUID,
        family: Family,
        subject_type: str,
        moment: AsOf,
        project_id: uuid.UUID | None,
        removed: Any,
        *,
        deadline: float,
    ) -> tuple[int, Difference | None]:
        def folded(after: str | None) -> Awaitable[tuple[Sequence[Folded], str | None]]:
            self._within(deadline)
            return self._fold.folded(org_id, subject_type, moment, project_id=project_id, after=after, limit=PAGE)

        async def stated(after: str | None) -> tuple[Sequence[Stated], str | None]:
            self._within(deadline)
            page = await self._state.stated(
                org_id, subject_type, moment, project_id=project_id, after=after, limit=PAGE
            )
            return page, page[-1].subject if len(page) == PAGE else None

        journal = _pages(folded, lambda found: found.subject)
        state = _pages(stated, lambda found: found.subject)
        left, right = await anext(journal, None), await anext(state, None)
        checked = 0
        while left is not None or right is not None:
            if right is None or (left is not None and left.subject < right.subject):
                pair: tuple[Folded | None, Stated | None] = (left, None)
                left = await anext(journal, None)
            elif left is None or right.subject < left.subject:
                pair = (None, right)
                right = await anext(state, None)
            else:
                pair = (left, right)
                left, right = await anext(journal, None), await anext(state, None)
            found = difference(family, subject_type, *pair, removed_before=removed)
            if found is not None:
                return checked, found
            if pair[1] is not None:
                checked += 1
        return checked, None

    async def projects(self, org_id: uuid.UUID, family: Family) -> list[uuid.UUID]:
        """In an open read-only unit: the projects the family's data names on either side, in id order, those of its
        journal entries and those of its state rows. Walks narrowed to each of them and then to ``NO_PROJECT``
        compare every subject a walk over the organization compares, a row put in by hand in a project nothing else
        names included."""
        found: set[uuid.UUID] = set()
        for subject_type in SUBJECT_TYPES[family]:
            found.update(await self._fold.projects(org_id, subject_type))
            found.update(await self._state.projects(org_id, subject_type))
        return sorted(found)

    def _within(self, deadline: float) -> None:
        if self.monotonic() > deadline:
            raise OverBudget()

    async def record(self, org_id: uuid.UUID, attribution: Attribution, outcome: StateVerification) -> uuid.UUID:
        """``journal.state_verified`` on the organization's chain, with the difference's place but not its values,
        attributed to the caller (the nightly job: the system)."""
        found = outcome.difference
        payload = {
            "agree": outcome.agree,
            "position": outcome.position,
            "families": [family.value for family in outcome.families],
            "checked": dict(outcome.checked),
            "difference": None
            if found is None
            else {
                "family": found.family.value,
                "subject": found.subject,
                "field": found.field,
                "journal_position": found.journal_position,
            },
        }
        draft = EntryDraft("journal.state_verified", "org", org_id, payload)
        (entry,) = await self._journal.record(org_id, ChainRef.organization(org_id), [draft], attribution)
        return entry.id


def verification_body(outcome: StateVerification, entry_id: uuid.UUID) -> dict[str, Any]:
    """``StateVerificationResult``."""
    found = outcome.difference
    return {
        "agree": outcome.agree,
        "position": outcome.position,
        "checked": dict(outcome.checked),
        "difference": None
        if found is None
        else {
            "family": found.family.value,
            "subject": subject_typeid(found.subject_type, found.subject),
            "field": found.field,
            "journal_value": found.journal_value,
            "state_value": found.state_value,
            "missing_in": found.missing_in,
            "journal_position": found.journal_position,
        },
        "entry": encode("jre", entry_id),
    }
