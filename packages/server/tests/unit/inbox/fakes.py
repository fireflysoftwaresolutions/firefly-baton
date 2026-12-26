"""In-memory inbox ports and a directory that resolves handles and team names as the identity context does."""

from __future__ import annotations

import copy
import datetime as dt
import uuid
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.inbox.application.ports import (
    Direction,
    DuplicateTakeRequest,
    InboxQuery,
    MentionTarget,
    RequestQuery,
    StepApprovalState,
)
from baton_server.inbox.domain.inbox import InboxItem, InboxKind
from baton_server.inbox.domain.requests import Request
from baton_server.journal.application.api import AsOf
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.errors import Conflict, DomainError, StaleVersion
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest, page_of
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.portfolio.fakes import AgentRow, FakeDirectory


class Directory(FakeDirectory):
    def __init__(self) -> None:
        super().__init__()
        self.agent_people: dict[uuid.UUID, uuid.UUID] = {}
        self.direct_records: set[uuid.UUID] = set()
        """Agents of ``agent_people`` that are their person's direct record (host kind ``direct``)."""

    async def resolve_handles(
        self, org_id: uuid.UUID, handles: Collection[str], candidates: Collection[uuid.UUID] | None = None
    ) -> Mapping[str, uuid.UUID]:
        found = {person.handle: person.id for person in self.people.values()}
        return {handle: found[handle] for handle in handles if handle in found}

    async def resolve_team_names(self, org_id: uuid.UUID, names: Collection[str]) -> Mapping[str, uuid.UUID]:
        found = {name.lower(): team for team, name in self.teams.items()}
        return {name: found[name] for name in names if name in found}

    async def agents(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, AgentRow]:
        return {
            agent: AgentRow(
                agent, self.agent_people[agent], host_kind="direct" if agent in self.direct_records else "claude-code"
            )
            for agent in agent_ids
            if agent in self.agent_people
        }

    async def agents_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[uuid.UUID]:
        return [agent for agent, member in self.agent_people.items() if member == member_id]


def _nulls_last(moment: dt.datetime | None) -> tuple[bool, float]:
    return (moment is None, moment.timestamp() if moment is not None else 0.0)


def _after[T](rows: list[T], page: PageRequest) -> list[T]:
    if page.after is None:
        return rows
    ids = [getattr(row, "id", None) for row in rows]
    return rows[ids.index(page.after.id) + 1 :] if page.after.id is not None and page.after.id in ids else rows


class MemoryRequests:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, Request] = {}

    async def get(self, org_id: uuid.UUID, request_id: uuid.UUID) -> Request | None:
        return copy.deepcopy(self.rows.get(request_id))

    async def add(self, request: Request) -> None:
        """``requests_take_open_uq``: one open take request per requester (person, or agent) and unit."""
        if request.is_take and any(
            r.is_take
            and r.state.value == "open"
            and r.subject_ref == request.subject_ref
            and (r.from_member_id, r.from_agent_id) == (request.from_member_id, request.from_agent_id)
            for r in self.rows.values()
        ):
            raise DuplicateTakeRequest
        self.rows[request.id] = copy.deepcopy(request)

    async def save(self, request: Request, *, based_on: int) -> None:
        if self.rows[request.id].version != based_on:
            raise StaleVersion(self.rows[request.id].version)
        self.rows[request.id] = copy.deepcopy(request)

    async def list(self, org_id: uuid.UUID, query: RequestQuery, page: PageRequest) -> Page[Request]:
        def received(r: Request) -> bool:
            return (
                r.to.member_id == query.member_id or r.to.team_id in query.team_ids or r.to.agent_id in query.agent_ids
            )

        def keep(r: Request) -> bool:
            sent = r.from_member_id == query.member_id
            matches = {None: sent or received(r), Direction.SENT: sent, Direction.RECEIVED: received(r)}[
                query.direction
            ]
            return (
                matches
                and (query.state is None or r.state is query.state)
                and (query.project_id is None or r.project_id == query.project_id)
            )

        rows = sorted((copy.deepcopy(r) for r in self.rows.values() if keep(r)), key=lambda r: (r.created_at, r.id))
        return page_of(_after(rows[::-1], page)[: page.limit + 1], page, lambda r: Cursor((None,), r.id))

    async def open_about(self, org_id: uuid.UUID, subject_ref: str) -> Sequence[Request]:
        found = [r for r in self.rows.values() if r.state.value == "open" and r.subject_ref == subject_ref]
        return [copy.deepcopy(r) for r in sorted(found, key=lambda r: (r.created_at, r.id))]

    async def open_take_counts(self, org_id: uuid.UUID, subject_refs: Collection[str]) -> Mapping[str, int]:
        wanted = set(subject_refs)
        open_takes = [r for r in self.rows.values() if r.is_take and r.state.value == "open" and r.subject_ref]
        return dict(Counter(r.subject_ref for r in open_takes if r.subject_ref in wanted))

    async def open_takes_by(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None
    ) -> Sequence[Request]:
        found = [
            r
            for r in self.rows.values()
            if r.is_take
            and r.state.value == "open"
            and r.from_member_id == member_id
            and (project_ids is None or r.project_id in project_ids)
        ]
        return [copy.deepcopy(r) for r in sorted(found, key=lambda r: (r.created_at, r.id))]

    async def open_takes_of(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, member_id: uuid.UUID, agent_id: uuid.UUID | None
    ) -> Sequence[Request]:
        found = [
            r
            for r in self.rows.values()
            if r.state.value == "open"
            and r.is_take
            and r.project_id == project_id
            and r.from_member_id == member_id
            and r.from_agent_id == agent_id
        ]
        return [copy.deepcopy(r) for r in sorted(found, key=lambda r: (r.created_at, r.id))]

    async def open_takes_in_project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[Request]:
        found = [r for r in self.rows.values() if r.state.value == "open" and r.is_take and r.project_id == project_id]
        return [copy.deepcopy(r) for r in sorted(found, key=lambda r: (r.created_at, r.id))]

    async def open_step_approvals(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[Request]:
        found = [
            r
            for r in self.rows.values()
            if r.state.value == "open" and r.is_step_approval and r.project_id == project_id
        ]
        return [copy.deepcopy(r) for r in sorted(found, key=lambda r: (r.created_at, r.id))]

    async def due(self, org_id: uuid.UUID, now: dt.datetime, limit: int) -> Sequence[Request]:
        return [copy.deepcopy(r) for r in self.rows.values() if r.state.value == "open" and r.due_at <= now][:limit]


class MemoryInbox:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, InboxItem] = {}

    async def get(self, org_id: uuid.UUID, item_id: uuid.UUID) -> InboxItem | None:
        return copy.deepcopy(self.rows.get(item_id))

    async def add(self, item: InboxItem) -> None:
        self.rows[item.id] = copy.deepcopy(item)

    async def save(self, item: InboxItem) -> None:
        self.rows[item.id] = copy.deepcopy(item)

    async def list(self, org_id: uuid.UUID, query: InboxQuery, page: PageRequest) -> Page[InboxItem]:
        rows = [
            copy.deepcopy(i)
            for i in self.rows.values()
            if i.member_id == query.member_id
            and (query.done is None or i.done == query.done)
            and (query.kind is None or i.kind is query.kind)
            and (query.project_id is None or i.project_id == query.project_id)
            and (query.visible_projects is None or i.project_id is None or i.project_id in query.visible_projects)
        ]
        if query.done:
            rows.sort(key=lambda i: (-i.created_at.timestamp(), i.id))
        else:  # D196: who waits on the reader, then what ends first (nulls last), then newest first, then the id
            rows.sort(
                key=lambda i: (*_nulls_last(i.waiting_since), *_nulls_last(i.ends_at), -i.created_at.timestamp(), i.id)
            )
        return page_of(_after(rows, page)[: page.limit + 1], page, lambda i: Cursor((None,), i.id))

    async def open_lock_warnings(
        self, org_id: uuid.UUID, member_id: uuid.UUID, claim_id: uuid.UUID
    ) -> Sequence[InboxItem]:
        return [
            copy.deepcopy(i)
            for i in sorted(self.rows.values(), key=lambda i: i.created_at)
            if i.member_id == member_id
            and i.kind is InboxKind.LOCK_EXPIRING
            and (i.group_key or "").startswith(f"lock:{claim_id}:")
            and not i.done
        ]

    async def group(self, org_id: uuid.UUID, group_key: str) -> Sequence[InboxItem]:
        return [copy.deepcopy(i) for i in self.rows.values() if i.group_key == group_key and not i.done]

    async def open_for_ref(self, org_id: uuid.UUID, ref_type: str, ref_id: str) -> Sequence[InboxItem]:
        return [
            copy.deepcopy(i) for i in self.rows.values() if (i.ref_type, i.ref_id) == (ref_type, ref_id) and not i.done
        ]

    async def has_open(
        self, org_id: uuid.UUID, member_id: uuid.UUID, kind: InboxKind, ref_type: str, ref_id: str
    ) -> bool:
        return any(
            (i.member_id, i.kind, i.ref_type, i.ref_id) == (member_id, kind, ref_type, ref_id) and not i.done
            for i in self.rows.values()
        )

    async def open_count(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        return len([i for i in self.rows.values() if i.member_id == member_id and not i.done])

    def of(self, member_id: uuid.UUID) -> list[InboxItem]:
        return [i for i in self.rows.values() if i.member_id == member_id]


class MemoryMentions:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, uuid.UUID], list[MentionTarget]] = {}

    async def replace(
        self, org_id: uuid.UUID, source_type: str, source_id: uuid.UUID, targets: Sequence[MentionTarget]
    ) -> None:
        self.rows[(source_type, source_id)] = list(targets)

    async def for_sources(
        self, org_id: uuid.UUID, source_type: str, source_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[MentionTarget]]:
        return {sid: self.rows.get((source_type, sid), []) for sid in source_ids}


class StepFacts:
    """The playbook runs' step approval facts, as a test sets them."""

    def __init__(self) -> None:
        self.steps: dict[uuid.UUID, StepApprovalState] = {}
        self.after: dict[uuid.UUID, StepApprovalState] = {}
        """The facts of a step once the ledger records an approval of it, as a test sets them."""
        self.refusals: dict[tuple[uuid.UUID, uuid.UUID | None], DomainError] = {}
        """What ``require_approver`` refuses, by step and member, as a test sets it; it lets every other one pass."""

    def recorded(self, step_id: uuid.UUID) -> None:
        """The ledger recorded an approval of the step: its facts are what the test gave for after it."""
        if step_id in self.after:
            self.steps[step_id] = self.after.pop(step_id)

    async def require_approver(self, org_id: uuid.UUID, step_id: uuid.UUID, member_id: uuid.UUID | None) -> None:
        refusal = self.refusals.get((step_id, member_id))
        if refusal is not None:
            raise refusal

    async def step_approval(self, org_id: uuid.UUID, step_id: uuid.UUID) -> StepApprovalState | None:
        return self.steps.get(step_id)

    async def step_runs(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, uuid.UUID]:
        """The runs of the steps the test set facts for: the inbox's ``StepRuns``."""
        return {step: self.steps[step].run_id for step in step_ids if step in self.steps}


class StepLedger:
    """The ledger's step approvals: a producer of the step answers 409 self-approval, and a reader who cannot see the
    run's project gets no approver inputs, as ``LedgerApi`` does."""

    def __init__(self, portfolio: PortfolioApi, facts: StepFacts | None = None) -> None:
        self._portfolio = portfolio
        self._facts = facts
        self.producers: dict[uuid.UUID, set[uuid.UUID]] = {}
        self.approvals: list[dict[str, Any]] = []
        self.inputs: dict[tuple[uuid.UUID, uuid.UUID], dict[str, Any]] = {}
        """``ApproverInputs`` without its member, by step and member, as a test sets them; none by default."""
        self.inputs_asked: list[tuple[uuid.UUID, uuid.UUID | None, uuid.UUID, uuid.UUID | None]] = []
        """Each read: the step, the run's project, the member the request is addressed to and the reader."""

    async def approver_inputs(
        self, reader: Principal, step_id: uuid.UUID, project_id: uuid.UUID | None, member_id: uuid.UUID
    ) -> Mapping[str, Any] | None:
        self.inputs_asked.append((step_id, project_id, member_id, reader.member_id))
        if project_id is not None and project_id not in await self._portfolio.visible_projects(reader):
            return None
        none: dict[str, Any] = {"inputs": 0, "wrote_count": 0, "wrote": [], "produced": []}
        return self.inputs.get((step_id, member_id), none)

    async def approve_step(self, principal: Principal, **recorded: Any) -> Mapping[str, Any]:
        if principal.member_id in self.producers.get(recorded["step_id"], set()):
            raise Conflict(ProblemType.SELF_APPROVAL, "You produced this step's results.")
        approval_id = uuid.UUID(int=len(self.approvals) + 1)
        self.approvals.append({"by": principal.member_id, **recorded})
        if self._facts is not None:
            self._facts.recorded(recorded["step_id"])
        return {"id": encode("apr", approval_id)}

    async def step_producers(
        self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None
    ) -> tuple[frozenset[uuid.UUID], frozenset[uuid.UUID]]:
        return frozenset(self.producers.get(step_id, set())), frozenset()


class MemoryRequestHistory:
    """The history table of requests: ``take(position)`` keeps their state at that journal position; a read as of a
    moment answers the latest state kept at or before it (nothing before the first)."""

    def __init__(self, requests: MemoryRequests) -> None:
        self._requests = requests
        self._kept: dict[int, MemoryRequests] = {}

    def take(self, position: int) -> None:
        kept = MemoryRequests()
        kept.rows = copy.deepcopy(self._requests.rows)
        self._kept[position] = kept

    def _at(self, moment: AsOf) -> MemoryRequests:
        kept = [position for position in self._kept if position <= moment.position]
        return self._kept[max(kept)] if kept else MemoryRequests()

    async def get(self, org_id: uuid.UUID, request_id: uuid.UUID, *, moment: AsOf) -> Request | None:
        return await self._at(moment).get(org_id, request_id)

    async def list(self, org_id: uuid.UUID, query: RequestQuery, page: PageRequest, *, moment: AsOf) -> Page[Request]:
        return await self._at(moment).list(org_id, query, page)

    async def open_about(self, org_id: uuid.UUID, subject_ref: str, *, moment: AsOf) -> Sequence[Request]:
        return await self._at(moment).open_about(org_id, subject_ref)

    async def open_take_counts(
        self, org_id: uuid.UUID, subject_refs: Collection[str], *, moment: AsOf
    ) -> Mapping[str, int]:
        return await self._at(moment).open_take_counts(org_id, subject_refs)
