"""In-memory ledger ports with the database's rules: version checks, one live result per natural key, the walk's
order by (depth, created_at, id), intervals that never overlap within a session, findings with their citations in
ordinal order and the latest fact check of each citation."""

from __future__ import annotations

import calendar
import copy
import dataclasses
import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence

from baton_protocol.ids import decode
from baton_server.journal.application.api import AsOf
from baton_server.ledger.application.ports import (
    FindingMark,
    FindingQuery,
    IntervalQuery,
    NodeFacts,
    Planned,
    ProducingSession,
    ResultQuery,
    TraceEdge,
    WalkQuery,
    WalkStep,
    WorkSite,
)
from baton_server.ledger.domain.accounting import ActiveInterval
from baton_server.ledger.domain.approvals import Approval, TargetKind
from baton_server.ledger.domain.checks import Check
from baton_server.ledger.domain.findings import Citation, CitationCheck, CitationOutcome, Finding
from baton_server.ledger.domain.refs import WHO_NODES, Direction, NodeRef, NodeType
from baton_server.ledger.domain.results import DatasetRef, Result, ResultKind, ResultState
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest, page_of
from baton_server.shared.kernel.principal import Principal


def _present(moment: AsOf | None) -> None:
    """These fakes keep no versions: a past read runs on PostgreSQL (the integration suite)."""
    if moment is not None:
        raise RuntimeError("the in-memory ledger keeps no versions; read the past on PostgreSQL")


def _after[T](rows: list[T], page: PageRequest, key: str = "id") -> list[T]:
    if page.after is None:
        return rows
    ids = [getattr(row, key) for row in rows]
    return rows[ids.index(page.after.id) + 1 :] if page.after.id is not None and page.after.id in ids else rows


class MemoryResults:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, Result] = {}

    async def get(self, org_id: uuid.UUID, result_id: uuid.UUID, *, moment: AsOf | None = None) -> Result | None:
        _present(moment)
        row = self.rows.get(result_id)
        return copy.deepcopy(row) if row is not None and row.org_id == org_id else None

    async def get_live(self, org_id: uuid.UUID, natural_key: str) -> Result | None:
        return next(
            (
                copy.deepcopy(r)
                for r in self.rows.values()
                if r.org_id == org_id and r.natural_key == natural_key and r.state is not ResultState.SUPERSEDED
            ),
            None,
        )

    async def add_unless_live(self, result: Result) -> bool:
        if await self.get_live(result.org_id, result.natural_key) is not None:
            return False
        self.rows[result.id] = copy.deepcopy(result)
        return True

    async def add_many_unless_live(self, results: Sequence[Result]) -> set[uuid.UUID]:
        added: set[uuid.UUID] = set()
        for result in results:
            if await self.add_unless_live(result):
                added.add(result.id)
        return added

    async def save(self, result: Result, *, based_on: int) -> None:
        stored = self.rows[result.id]
        if stored.version != based_on:
            raise StaleVersion(stored.version)
        self.rows[result.id] = copy.deepcopy(result)

    async def commit_coverage(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID], since: dt.datetime, *, moment: AsOf | None = None
    ) -> tuple[int, int]:
        _present(moment)
        commits = [
            r
            for r in self.rows.values()
            if r.org_id == org_id
            and r.project_id in project_ids
            and r.kind is ResultKind.COMMIT
            and r.state is not ResultState.SUPERSEDED
            and r.recorded_at >= since
        ]
        return len(commits), sum(1 for r in commits if not r.unattributed)

    async def commit_shas_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID, limit: int) -> Sequence[str]:
        commits = [
            r
            for r in self.rows.values()
            if r.kind is ResultKind.COMMIT and r.session_id == session_id and r.superseded_by_result_id is None
        ]
        return [r.details.sha or "" for r in sorted(commits, key=lambda r: (r.recorded_at, r.id))][:limit]

    async def many(
        self, org_id: uuid.UUID, result_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, Result]:
        _present(moment)
        return {i: copy.deepcopy(self.rows[i]) for i in result_ids if i in self.rows}

    async def list(
        self, org_id: uuid.UUID, query: ResultQuery, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[Result]:
        _present(moment)

        def keep(r: Result) -> bool:
            visible = r.project_id in query.visible_projects if r.project_id is not None else query.projectless
            return (
                r.org_id == org_id
                and visible
                and (query.project_id is None or r.project_id == query.project_id)
                and (query.item_id is None or r.item_id == query.item_id)
                and (query.activity_id is None or r.activity_id == query.activity_id)
                and (query.kind is None or r.kind is query.kind)
                and (query.state is None or r.state is query.state)
                and (query.unattributed is None or r.unattributed == query.unattributed)
                and (query.sha is None or r.details.sha == query.sha)
                and (query.member_id is None or r.member_id == query.member_id)
                and (query.member_ids is None or r.member_id in query.member_ids)
                and (query.since is None or r.recorded_at >= query.since)
                and (query.step_id is None or r.step_id == query.step_id)
                and (query.item_ids is None or r.item_id in query.item_ids)
                and (query.step_ids is None or r.step_id in query.step_ids)
            )

        rows = sorted((r for r in self.rows.values() if keep(r)), key=lambda r: (r.recorded_at, r.id), reverse=True)
        rows = _after(rows, page)
        return page_of(rows[: page.limit + 1], page, lambda r: Cursor((r.recorded_at.isoformat(),), r.id))

    async def newest_dataset_versions(
        self, org_id: uuid.UUID, datasets: Collection[DatasetRef], *, moment: AsOf | None = None
    ) -> Mapping[DatasetRef, Result]:
        _present(moment)
        newest: dict[DatasetRef, Result] = {}
        versions = [
            r
            for r in self.rows.values()
            if r.org_id == org_id and r.kind is ResultKind.DATASET_VERSION and r.state is not ResultState.SUPERSEDED
        ]
        for row in sorted(versions, key=lambda r: (r.recorded_at, r.id)):
            dataset = row.details.dataset
            if dataset is not None and dataset in datasets:
                newest[dataset] = copy.deepcopy(row)
        return newest

    async def by_nodes(
        self, org_id: uuid.UUID, refs: Collection[NodeRef], *, moment: AsOf | None = None
    ) -> Mapping[NodeRef, Result]:
        """As the repository answers: a commit or file node by its result's node, any other result node by the id
        it names (``result:res_x`` and ``finding:res_x`` both name result ``x``)."""
        _present(moment)
        live = [r for r in self.rows.values() if r.org_id == org_id and r.state is not ResultState.SUPERSEDED]
        found = {r.node: copy.deepcopy(r) for r in sorted(live, key=lambda r: r.recorded_at) if r.node in refs}
        for ref in refs:
            if ref.is_result and ref.type not in (NodeType.COMMIT, NodeType.FILE) and ref not in found:
                result = self.rows.get(decode(ref.id, "res"))
                if result is not None and result.org_id == org_id:
                    found[ref] = copy.deepcopy(result)
        return found

    async def by_commit(self, org_id: uuid.UUID, sha_prefix: str, limit: int) -> Sequence[Result]:
        found = [
            r
            for r in self.rows.values()
            if r.org_id == org_id and r.kind is ResultKind.COMMIT and (r.details.sha or "").startswith(sha_prefix)
        ]
        return sorted(found, key=lambda r: r.recorded_at, reverse=True)[:limit]

    async def by_file(
        self, org_id: uuid.UUID, *, path: str | None, content_hash: str | None, limit: int
    ) -> Sequence[Result]:
        found = [
            r
            for r in self.rows.values()
            if r.org_id == org_id
            and r.kind is ResultKind.FILE
            and (path is None or r.details.path == path)
            and (content_hash is None or r.details.content_hash == content_hash)
        ]
        return sorted(found, key=lambda r: r.recorded_at, reverse=True)[:limit]


class MemoryFindings:
    def __init__(self, results: MemoryResults) -> None:
        self.rows: dict[uuid.UUID, Finding] = {}
        self.outcomes: dict[tuple[uuid.UUID, uuid.UUID], CitationCheck] = {}
        self._results = results

    async def add(self, finding: Finding) -> None:
        if finding.id in self.rows:
            raise ValueError("findings_pkey")
        self.rows[finding.id] = copy.deepcopy(finding)

    async def get(self, org_id: uuid.UUID, result_id: uuid.UUID, *, moment: AsOf | None = None) -> Finding | None:
        _present(moment)
        row = self.rows.get(result_id)
        return copy.deepcopy(row) if row is not None and row.org_id == org_id else None

    async def many(
        self, org_id: uuid.UUID, result_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, Finding]:
        _present(moment)
        return {i: copy.deepcopy(f) for i, f in self.rows.items() if i in result_ids and f.org_id == org_id}

    async def list(
        self, org_id: uuid.UUID, query: FindingQuery, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[Finding]:
        _present(moment)

        def marked(finding: Finding) -> bool:
            outcomes = {c.latest_outcome for c in finding.citations}
            match query.mark:
                case None:
                    return True
                case FindingMark.SOURCE_CHANGED:
                    return CitationOutcome.CHANGED in outcomes
                case FindingMark.SOURCE_MISSING:
                    return bool(outcomes & {CitationOutcome.GONE, CitationOutcome.UNREACHABLE})
                case FindingMark.UNCHECKED:
                    return outcomes == {None}

        def keep(finding: Finding) -> bool:
            result = self._results.rows[finding.id]
            projectless = query.projectless
            visible = result.project_id in query.visible_projects if result.project_id is not None else projectless
            return (
                finding.org_id == org_id
                and visible
                and (query.project_id is None or result.project_id == query.project_id)
                and (query.item_id is None or result.item_id == query.item_id)
                and (query.step_id is None or result.step_id == query.step_id)
                and (query.topic is None or finding.topic == query.topic)
                and (query.cites is None or any(c.target_key == query.cites for c in finding.citations))
                and marked(finding)
            )

        def order(finding: Finding) -> tuple[dt.datetime, uuid.UUID]:
            return (self._results.rows[finding.id].recorded_at, finding.id)

        rows = sorted((f for f in self.rows.values() if keep(f)), key=order, reverse=True)
        rows = [copy.deepcopy(f) for f in _after(rows, page)]
        return page_of(
            rows[: page.limit + 1], page, lambda f: Cursor((self._results.rows[f.id].recorded_at.isoformat(),), f.id)
        )

    async def citations(self, org_id: uuid.UUID, citation_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Citation]:
        return {
            c.id: copy.deepcopy(c)
            for f in self.rows.values()
            if f.org_id == org_id
            for c in f.citations
            if c.id in citation_ids
        }

    async def record_check(
        self, org_id: uuid.UUID, check_id: uuid.UUID, outcomes: Sequence[CitationCheck], latest: Sequence[Citation]
    ) -> None:
        for outcome in outcomes:
            if (check_id, outcome.citation_id) in self.outcomes:
                raise ValueError("check_citation_outcomes_pkey")
            self.outcomes[(check_id, outcome.citation_id)] = outcome
        for changed in latest:
            finding = self.rows[changed.finding_result_id]
            finding.citations = [copy.deepcopy(changed) if c.id == changed.id else c for c in finding.citations]


class MemoryChecks:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, Check] = {}

    async def add(self, check: Check) -> None:
        self.rows[check.id] = copy.deepcopy(check)

    async def for_results(
        self, org_id: uuid.UUID, result_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, list[Check]]:
        _present(moment)
        out: dict[uuid.UUID, list[Check]] = {}
        for check in sorted(self.rows.values(), key=lambda c: (c.ran_at, c.id), reverse=True):
            if check.result_id in result_ids:
                out.setdefault(check.result_id, []).append(copy.deepcopy(check))
        return out

    async def many(self, org_id: uuid.UUID, check_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Check]:
        return {i: copy.deepcopy(self.rows[i]) for i in check_ids if i in self.rows}


class MemoryApprovals:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, Approval] = {}

    async def add(self, approval: Approval) -> None:
        self.rows[approval.id] = copy.deepcopy(approval)

    async def for_targets(
        self,
        org_id: uuid.UUID,
        target_kind: TargetKind,
        target_ids: Collection[uuid.UUID],
        *,
        moment: AsOf | None = None,
    ) -> Mapping[uuid.UUID, list[Approval]]:
        _present(moment)
        out: dict[uuid.UUID, list[Approval]] = {}
        for approval in sorted(self.rows.values(), key=lambda a: (a.created_at, a.id), reverse=True):
            if approval.target_kind is target_kind and approval.target_id in target_ids:
                out.setdefault(approval.target_id, []).append(copy.deepcopy(approval))
        return out

    async def many(self, org_id: uuid.UUID, approval_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Approval]:
        return {i: copy.deepcopy(self.rows[i]) for i in approval_ids if i in self.rows}


class MemoryGraph:
    def __init__(self) -> None:
        self.edges: list[TraceEdge] = []

    async def add(self, edges: Sequence[TraceEdge]) -> None:
        for edge in edges:
            key = (edge.from_ref, edge.relation, edge.to_ref)
            if all((e.from_ref, e.relation, e.to_ref) != key for e in self.edges):
                self.edges.append(edge)

    async def walk(
        self, org_id: uuid.UUID, query: WalkQuery, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[WalkStep]:
        _present(moment)
        seen_edges: set[uuid.UUID] = set()
        frontier = set(query.start)
        reached = set(query.start)
        attributed: set[NodeRef] = set()  # down: reached only as who did the work, never walked down from
        steps: list[WalkStep] = []
        for depth in range(1, query.hops + 1):
            found: list[tuple[TraceEdge, NodeRef, bool]] = []
            for edge in self.edges:
                if edge.id in seen_edges or (query.relations and edge.relation not in query.relations):
                    continue
                if edge.project_id is not None and edge.project_id not in query.visible_projects:
                    continue
                if query.direction in (Direction.UP, Direction.BOTH) and edge.from_ref in frontier:
                    found.append((edge, edge.to_ref, True))
                elif query.direction is not Direction.UP and edge.to_ref in frontier - attributed:
                    found.append((edge, edge.from_ref, True))
                elif query.direction is Direction.DOWN and edge.from_ref in frontier and edge.to_ref.type in WHO_NODES:
                    found.append((edge, edge.to_ref, False))
            frontier = set()
            descended: set[NodeRef] = set()
            for edge, other, descends in sorted(found, key=lambda f: (f[0].created_at, f[0].id)):
                seen_edges.add(edge.id)
                steps.append(WalkStep(edge, depth))
                if descends:
                    descended.add(other)
                if other not in reached:
                    reached.add(other)
                    frontier.add(other)
            attributed |= frontier - descended
            if query.stop is not None and frontier:  # as the repository: never past a node the reader may not see
                frontier -= await query.stop(frozenset(frontier))
        rows = list(steps)
        if page.after is not None:
            ids = [s.edge.id for s in rows]
            rows = rows[ids.index(page.after.id) + 1 :] if page.after.id is not None and page.after.id in ids else rows
        return page_of(rows[: page.limit + 1], page, lambda s: Cursor((s.depth,), s.edge.id))


class MemoryIntervals:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, ActiveInterval] = {}
        self.floors: dict[uuid.UUID, dt.datetime] = {}
        """Each organization's activity retention floor, the furthest cutoff its retention applied."""

    async def around(
        self, org_id: uuid.UUID, session_id: uuid.UUID, at: dt.datetime
    ) -> tuple[ActiveInterval | None, ActiveInterval | None]:
        own = sorted((i for i in self.rows.values() if i.session_id == session_id), key=lambda i: i.start)
        before = [i for i in own if i.start <= at]
        after = [i for i in own if i.start > at]
        return (copy.deepcopy(before[-1]) if before else None, copy.deepcopy(after[0]) if after else None)

    async def add(self, interval: ActiveInterval) -> None:
        self._no_overlap(interval)
        self.rows[interval.id] = copy.deepcopy(interval)

    async def save(self, interval: ActiveInterval) -> None:
        self._no_overlap(interval)
        self.rows[interval.id] = copy.deepcopy(interval)

    def _no_overlap(self, interval: ActiveInterval) -> None:
        for other in self.rows.values():
            same_session = other.id != interval.id and other.session_id == interval.session_id
            if same_session and other.start < interval.end and interval.start < other.end:
                raise RuntimeError("23P01: active_intervals_no_overlap")

    async def overlapping(
        self, org_id: uuid.UUID, query: IntervalQuery, start: dt.datetime, end: dt.datetime
    ) -> Sequence[ActiveInterval]:
        def keep(i: ActiveInterval) -> bool:
            c = i.context
            return (
                i.start < end
                and i.end > start
                and (query.session_id is None or i.session_id == query.session_id)
                and (query.activity_id is None or c.activity_id == query.activity_id)
                and (query.step_ids is None or c.step_id in query.step_ids)
                and (query.item_ids is None or c.item_id in query.item_ids)
                and (query.member_ids is None or i.member_id in query.member_ids)
                and (query.agent_id is None or i.agent_id == query.agent_id)
                and (query.project_ids is None or c.project_id in query.project_ids)
            )

        return [copy.deepcopy(i) for i in self.rows.values() if keep(i)]

    async def retention_cutoff(self, org_id: uuid.UUID, at: dt.datetime, months: int | None) -> dt.datetime | None:
        """The furthest of the organization's floor and ``at`` less ``months`` calendar months, the day clamped to the
        target month's length, as PostgreSQL computes it in a UTC session."""
        cutoffs = [self.floors[org_id]] if org_id in self.floors else []
        if months is not None:
            at = at.astimezone(dt.UTC)
            year, month = divmod(at.year * 12 + at.month - 1 - months, 12)
            last = calendar.monthrange(year, month + 1)[1]
            cutoffs.append(at.replace(year=year, month=month + 1, day=min(at.day, last)))
        return max(cutoffs, default=None)


@dataclasses.dataclass
class FakeExecution:
    sessions: dict[uuid.UUID, ProducingSession] = dataclasses.field(default_factory=dict[uuid.UUID, ProducingSession])
    sites: dict[uuid.UUID, WorkSite] = dataclasses.field(default_factory=dict[uuid.UUID, WorkSite])
    runs: dict[uuid.UUID, frozenset[uuid.UUID]] = dataclasses.field(
        default_factory=dict[uuid.UUID, frozenset[uuid.UUID]]
    )
    kinds: dict[uuid.UUID, str] = dataclasses.field(default_factory=dict[uuid.UUID, str])
    plans: list[Planned] = dataclasses.field(default_factory=list[Planned])
    step_run_reads: list[set[uuid.UUID]] = dataclasses.field(default_factory=list[set[uuid.UUID]])
    """The steps of each ``step_runs`` read, in order: a page of results reads them once."""
    run_started: dict[uuid.UUID, dt.datetime] = dataclasses.field(default_factory=dict[uuid.UUID, dt.datetime])
    """When each run of ``runs`` started."""

    async def session(self, principal: Principal, session_id: uuid.UUID) -> ProducingSession | None:
        found = self.sessions.get(session_id)
        return found if found is not None and found.member_id == principal.member_id else None

    async def site(
        self, principal: Principal, *, activity_id: uuid.UUID | None, step_id: uuid.UUID | None
    ) -> WorkSite | None:
        return self.sites.get(step_id or activity_id or uuid.UUID(int=0))

    async def run_steps(self, org_id: uuid.UUID, run_id: uuid.UUID) -> frozenset[uuid.UUID]:
        return self.runs.get(run_id, frozenset())

    async def kinds_of_work(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return {s: self.kinds[s] for s in step_ids if s in self.kinds}

    async def step_runs(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, uuid.UUID]:
        self.step_run_reads.append(set(step_ids))
        return {step: run for run, steps in self.runs.items() for step in steps if step in step_ids}

    async def run_starts(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, dt.datetime]:
        return {
            step: self.run_started[run]
            for run, steps in self.runs.items()
            if run in self.run_started
            for step in steps
            if step in step_ids
        }

    async def planned(
        self,
        principal: Principal,
        *,
        project_ids: Collection[uuid.UUID],
        run_id: uuid.UUID | None,
        kind_of_work: str | None,
        start: dt.datetime,
        end: dt.datetime,
    ) -> Sequence[Planned]:
        return sorted(
            (
                p
                for p in self.plans
                if (kind_of_work is None or p.kind_of_work == kind_of_work)
                and p.closed_at is not None
                and start <= p.closed_at < end
            ),
            key=lambda p: p.closed_at or start,
        )

    async def calibration_blocks(
        self, principal: Principal, kinds: Collection[tuple[uuid.UUID | None, str]], *, end: dt.datetime
    ) -> Mapping[tuple[uuid.UUID | None, str], Sequence[Planned]]:
        blocks: dict[tuple[uuid.UUID | None, str], Sequence[Planned]] = {}
        for project_id, kind in kinds:
            samples = sorted(
                (
                    p
                    for p in self.plans
                    if p.calibrates
                    and p.ref.type is not NodeType.ITEM
                    and p.project_id == project_id
                    and p.kind_of_work == kind
                    and p.closed_at is not None
                    and p.closed_at < end
                ),
                key=lambda p: p.closed_at or end,
            )
            complete = len(samples) // 20
            if complete:
                blocks[project_id, kind] = samples[(complete - 1) * 20 : complete * 20]
        return blocks


@dataclasses.dataclass
class FakeLedgerDirectory:
    members: int = 3
    zone: str | None = None
    retention: int = 13
    legal_hold: bool = False
    teams: dict[uuid.UUID, list[uuid.UUID]] = dataclasses.field(default_factory=dict[uuid.UUID, list[uuid.UUID]])
    agents: dict[uuid.UUID, str] = dataclasses.field(default_factory=dict[uuid.UUID, str])
    """Each registered agent's host kind."""

    async def active_members(self, org_id: uuid.UUID) -> int:
        return self.members

    async def agent_kinds(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return {agent_id: self.agents[agent_id] for agent_id in agent_ids if agent_id in self.agents}

    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[uuid.UUID]:
        return self.teams.get(team_id, [])

    async def agent_member(self, org_id: uuid.UUID, agent_id: uuid.UUID) -> uuid.UUID | None:
        return None

    async def time_zone(self, org_id: uuid.UUID) -> str | None:
        return self.zone

    async def retention_months(self, org_id: uuid.UUID) -> int | None:
        return None if self.legal_hold else self.retention


@dataclasses.dataclass
class FakeExecutionNodes:
    facts: dict[NodeRef, NodeFacts] = dataclasses.field(default_factory=dict[NodeRef, NodeFacts])

    async def describe(self, principal: Principal, refs: Collection[NodeRef]) -> Mapping[NodeRef, NodeFacts]:
        return {ref: self.facts[ref] for ref in refs if ref in self.facts}
