"""Accounting (R36.1 to R36.3, R36.6): active time of a scope, estimates against actuals, the JSON export, and the
intervals the hook endpoints extend with every session event.

Every figure goes through ``ledger.domain.accounting.figure``: a reader sees a figure over at least 3 people, or
only their own share of one over fewer (D21). Time outside the projects the reader may see is not counted, except
the reader's own time when they ask for themself. Each read takes one calendar month of the organization's time zone
(D986): the time report and the export count it through its last ended day (C-SN-08), and the estimates report
numbers it only once it is final, from each project's canonical rows of the month (C-SN-07). A month that starts
before the organization's retention cutoff answers 422: retention is removing its time one ended session at a time;
for the same reason an estimates row whose run started before the first month the reads answer carries no number.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import replace
from zoneinfo import ZoneInfo

from pyfly.container import service

from baton_server.ledger.application.access import LedgerAccess, require_scope
from baton_server.ledger.application.commands import AccountingEstimates, AccountingExport, AccountingTime
from baton_server.ledger.application.ports import Directory, Execution, IntervalQuery, IntervalStore, Planned
from baton_server.ledger.application.views import EstimateRow, EstimatesView, ExportView, TimeView
from baton_server.ledger.domain.accounting import (
    DAY_NOT_FINAL,
    NOT_FINAL,
    PAST_RETENTION,
    REPLAY_BOUND,
    SUPPRESSED,
    ActiveInterval,
    CalendarMonth,
    CellsAround,
    EstimateScope,
    Figure,
    Group,
    GroupBy,
    ScopeKind,
    Span,
    WorkContext,
    against_estimate,
    calendar_days,
    calendar_month,
    calibration,
    clip,
    day_parts,
    day_start,
    month_cells,
    numbered_rows,
    past_retention,
    place_event,
    replayable,
    retained,
    retained_from,
    settled,
    spent,
    time_report,
    withheld,
    within_run,
    zone,
)
from baton_server.ledger.domain.refs import NodeRef, NodeType
from baton_server.ledger.domain.values import parse_enum
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.ids import InvalidTypeIdError, decode, uuid7
from baton_server.shared.kernel.principal import Principal, Scope
from baton_server.work.application.api import ItemDirectory

EARLIEST = dt.datetime(2000, 1, 1, tzinfo=dt.UTC)
_PREFIX = {
    ScopeKind.SESSION: "ses",
    ScopeKind.ACTIVITY: "act",
    ScopeKind.STEP: "stp",
    ScopeKind.RUN: "run",
    ScopeKind.MEMBER: "mbr",
    ScopeKind.AGENT: "agt",
    ScopeKind.TEAM: "team",
    ScopeKind.PROJECT: "prj",
}
_EXPORT_SCOPES = frozenset({ScopeKind.MEMBER, ScopeKind.TEAM, ScopeKind.PROJECT})


class _EstimateSpans:
    """An estimates read's spans by step and by item, each in the order read, so a row reads its own alone."""

    def __init__(self, spans: Sequence[Span]) -> None:
        self.by_step: dict[uuid.UUID, list[tuple[int, Span]]] = {}
        self.by_item: dict[uuid.UUID, list[tuple[int, Span]]] = {}
        for n, span in enumerate(spans):
            if span.step_id is not None:
                self.by_step.setdefault(span.step_id, []).append((n, span))
            if span.item_id is not None:
                self.by_item.setdefault(span.item_id, []).append((n, span))


@service
class AccountingService:
    def __init__(
        self,
        intervals: IntervalStore,
        access: LedgerAccess,
        clock: DatabaseClock,
        items: ItemDirectory,
        portfolio: PortfolioApi,
        execution: Execution,
        directory: Directory,
    ) -> None:
        self._intervals = intervals
        self._access = access
        self._clock = clock
        self._items = items
        self._portfolio = portfolio
        self._execution = execution
        self._directory = directory

    # -- intervals -----------------------------------------------------------------------------------------------

    async def record_activity(
        self,
        org_id: uuid.UUID,
        *,
        session_id: uuid.UUID,
        agent_id: uuid.UUID,
        member_id: uuid.UUID | None,
        context: WorkContext,
        at: dt.datetime,
    ) -> None:
        """One event of a session: extend its interval or start the next (R36.1). Intervals are derived state and
        are not journaled (events.md, ``accounting.interval_closed``). An event older than the replay bound adds no
        time, so a final month never changes (OQ-172). The event carries its step only from the step's run's start."""
        if not replayable(at, await self._clock.now()):
            return
        if context.step_id is not None:
            started = (await self._execution.run_starts(org_id, [context.step_id])).get(context.step_id)
            context = within_run(context, started, at)
        current, following = await self._intervals.around(org_id, session_id, at)

        def new_interval(start: dt.datetime, end: dt.datetime) -> ActiveInterval:
            return ActiveInterval(uuid7(), org_id, session_id, agent_id, member_id, context, start, end, start)

        placed = place_event(at=at, context=context, current=current, following=following, new_interval=new_interval)
        if placed.update is not None:
            await self._intervals.save(placed.update)
        if placed.insert is not None:
            await self._intervals.add(placed.insert)

    # -- scopes --------------------------------------------------------------------------------------------------

    def _decode(self, scope: ScopeKind, value: str) -> uuid.UUID:
        try:
            return decode(value, _PREFIX[scope])
        except InvalidTypeIdError as error:
            raise NotFound(scope.value) from error

    async def _query(self, principal: Principal, scope: ScopeKind, scope_id: str) -> IntervalQuery:
        """The intervals a scope covers, limited to the projects the reader may see."""
        roles = await self._access.roles(principal)
        visible = frozenset(roles)
        if scope is ScopeKind.MEMBER and (scope_id == "me" or principal.member_id == self._member(scope_id)):
            if principal.member_id is None:
                raise NotFound("member")
            return IntervalQuery(member_ids=frozenset({principal.member_id}))
        if scope is ScopeKind.ITEM:
            found = (await self._items.items_by_human_id(principal.org_id, [scope_id])).get(scope_id)
            if found is None or (found.project_id is not None and found.project_id not in visible):
                raise NotFound("item")
            return IntervalQuery(item_ids=frozenset({found.id}), project_ids=visible)
        record = self._decode(scope, scope_id)
        match scope:
            case ScopeKind.PROJECT:
                if record not in visible:
                    raise NotFound("project")
                return IntervalQuery(project_ids=frozenset({record}))
            case ScopeKind.SESSION:
                return IntervalQuery(session_id=record, project_ids=visible)
            case ScopeKind.ACTIVITY:
                return IntervalQuery(activity_id=record, project_ids=visible)
            case ScopeKind.STEP:
                return IntervalQuery(step_ids=frozenset({record}), project_ids=visible)
            case ScopeKind.RUN:
                steps = await self._execution.run_steps(principal.org_id, record)
                return IntervalQuery(step_ids=steps, project_ids=visible)
            case ScopeKind.MEMBER:
                return IntervalQuery(member_ids=frozenset({record}), project_ids=visible)
            case ScopeKind.AGENT:
                return IntervalQuery(agent_id=record, project_ids=visible)
            case ScopeKind.TEAM:
                members = await self._directory.team_members(principal.org_id, record)
                return IntervalQuery(member_ids=frozenset(members), project_ids=visible)
            case _:
                raise NotFound(scope.value)

    @staticmethod
    def _member(scope_id: str) -> uuid.UUID | None:
        try:
            return decode(scope_id, "mbr")
        except InvalidTypeIdError:
            return None

    async def _spans(
        self, principal: Principal, query: IntervalQuery, start: dt.datetime, end: dt.datetime, now: dt.datetime
    ) -> list[Span]:
        return clip(await self._intervals.overlapping(principal.org_id, query, start, end), start, end, now)

    async def _month(self, principal: Principal, value: str | None) -> tuple[CalendarMonth, dt.datetime]:
        """The month a read takes, unless it has not started or the organization's retention is removing it: the
        cutoff is the database's, as the retention computes it, and never earlier than the furthest one it applied, so
        no month a read answers has lost any of its own time, whatever the retention or a legal hold says later."""
        now = await self._clock.now()
        month = calendar_month(value, zone(await self._directory.time_zone(principal.org_id)), now)
        months = await self._directory.retention_months(principal.org_id)
        return retained(month, await self._intervals.retention_cutoff(principal.org_id, now, months)), now

    async def retained_from(self, principal: Principal, now: dt.datetime) -> dt.datetime:
        """Where a read over all time starts: the first month of the organization's calendar that the month reads
        answer, or ``EARLIEST`` when retention never applied a cutoff and a legal hold stops it."""
        months = await self._directory.retention_months(principal.org_id)
        cutoff = await self._intervals.retention_cutoff(principal.org_id, now, months)
        start = retained_from(cutoff, zone(await self._directory.time_zone(principal.org_id)))
        return start if start is not None else EARLIEST

    async def spent_minutes(self, principal: Principal, item_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, int | None]:
        """Work's ``SpentTime`` (ADR 0058): each item's time from the first month the accounting reads answer up to
        now, decided by ``spent`` in the time report's cells of the organization's days, with others' time only on
        days the replay bound has passed (D1019, the time report's bound); None for "fewer than 3 people" (EC-42).
        Items nobody worked on are absent. The queries run on the event loop and the cells are decided in a worker
        thread (``_spent``)."""
        if not item_ids:
            return {}
        now = await self._clock.now()
        start = await self.retained_from(principal, now)
        found = await self._spans(principal, IntervalQuery(item_ids=frozenset(item_ids)), start, now, now)
        if not found:
            return {}
        tz = zone(await self._directory.time_zone(principal.org_id))
        labels = await self._labels(principal, found)
        return await asyncio.to_thread(self._spent, found, tz, now, labels, principal.member_id)

    @staticmethod
    def _spent(
        found: Sequence[Span],
        tz: ZoneInfo,
        now: dt.datetime,
        labels: Mapping[GroupBy, Callable[[Span], str]],
        reader_member_id: uuid.UUID | None,
    ) -> dict[uuid.UUID, int | None]:
        """Each item's spent time in whole minutes, decided over its cells. It is Python over all of the items' time,
        so it runs in a worker thread and leaves the event loop to the short requests sharing the worker."""
        days = calendar_days(min(span.start for span in found), now, tz)
        final = day_start(now - REPLAY_BOUND, tz)
        by_item: dict[uuid.UUID, list[Span]] = {}
        for span in found:
            if span.item_id is not None:
                by_item.setdefault(span.item_id, []).append(span)
        answered: dict[uuid.UUID, int | None] = {}
        for item_id, own in by_item.items():
            minutes = spent(own, days, labels, reader_member_id, final)
            answered[item_id] = round(minutes) if minutes is not None else None
        return answered

    async def _labels(self, principal: Principal, spans: Sequence[Span]) -> dict[GroupBy, Callable[[Span], str]]:
        """What names a span's item, project and kind of work in a read's groups and cells; "none" for none."""
        org_id = principal.org_id
        items = await self._items.item_summaries(org_id, {s.item_id for s in spans if s.item_id})
        projects = await self._portfolio.projects(org_id, {s.project_id for s in spans if s.project_id})
        kinds = await self._execution.kinds_of_work(org_id, {s.step_id for s in spans if s.step_id})
        return {
            GroupBy.ITEM: lambda s: (
                items[s.item_id].human_id if s.item_id is not None and s.item_id in items else "none"
            ),
            GroupBy.PROJECT: lambda s: (
                projects[s.project_id].key if s.project_id is not None and s.project_id in projects else "none"
            ),
            GroupBy.KIND_OF_WORK: lambda s: (kinds.get(s.step_id) if s.step_id else None) or "none",
        }

    async def _report(
        self, principal: Principal, scope: ScopeKind, scope_id: str, month_key: str | None
    ) -> tuple[CalendarMonth, dt.datetime, Figure, dict[GroupBy, list[Group]]]:
        """The month through its last ended day (C-SN-08): its total and its groups under every grouping, decided
        over its cells (a day, an item, a project and a kind of work), so the export, which answers days and items in
        one read, and two reads grouped differently read the same decision. A day counts others' time only once the
        replay bound has passed after it (D1019); a younger ended day is a group of the reader's own time, "the day is
        not final". The queries run on the event loop and the cells are decided in a worker thread (``_decided``)."""
        month, now = await self._month(principal, month_key)
        query = await self._query(principal, scope, scope_id)
        end = month.ended_through(now)
        final = min(end, month.final_through(now))
        found = await self._spans(principal, query, month.start, end, now) if end > month.start else []
        spans = settled(found, final, principal.member_id)
        rest: list[Span] = []
        if self._narrower_than_a_cell(principal, scope, scope_id):
            rest = await self._rest(principal, spans, month.start, end, final, now)
        days = calendar_days(month.start, end, month.zone)
        labels = await self._labels(principal, [*spans, *rest])
        kinds = await self._directory.agent_kinds(principal.org_id, {span.agent_id for span in spans if span.agent_id})

        def agent_kind(span: Span) -> str:
            return (kinds.get(span.agent_id) if span.agent_id is not None else None) or "none"

        total, groups = await asyncio.to_thread(
            self._decided, spans, rest, found, days, labels, agent_kind, final, principal.member_id
        )
        return month, end, total, groups

    @staticmethod
    def _decided(
        spans: Sequence[Span],
        rest: Sequence[Span],
        found: Sequence[Span],
        days: Sequence[tuple[str, dt.datetime, dt.datetime]],
        labels: Mapping[GroupBy, Callable[[Span], str]],
        agent_kind: Callable[[Span], str],
        final: dt.datetime,
        reader_member_id: uuid.UUID | None,
    ) -> tuple[Figure, dict[GroupBy, list[Group]]]:
        """A time report's total and groups from its cells, each younger day a group of the reader's own time, and its
        groups of agent kind. It is Python over all of the read's time, so it runs in a worker thread and leaves the
        event loop to the short requests sharing the worker."""
        total, groups = time_report(month_cells(spans, days, labels, rest=rest), reader_member_id, agent_kind)
        young = day_parts(found, [day for day in days if day[1] >= final])
        groups[GroupBy.DAY] = sorted(
            [group for group in groups[GroupBy.DAY] if group.key not in {key for key, _ in young}]
            + [Group(key, withheld(part, reader_member_id, DAY_NOT_FINAL)) for key, part in young],
            key=lambda group: group.key,
        )
        return total, groups

    def _narrower_than_a_cell(self, principal: Principal, scope: ScopeKind, scope_id: str) -> bool:
        """Whether a scope holds only part of the cells it touches (ADR 0058): a project and an item hold whole cells,
        and the reader's own time is theirs; every other scope holds some of a cell's people or steps."""
        if scope in (ScopeKind.PROJECT, ScopeKind.ITEM):
            return False
        own = scope_id == "me" or (principal.member_id is not None and principal.member_id == self._member(scope_id))
        return not (scope is ScopeKind.MEMBER and own)

    async def _rest(
        self,
        principal: Principal,
        spans: Sequence[Span],
        start: dt.datetime,
        end: dt.datetime,
        final: dt.datetime,
        now: dt.datetime,
    ) -> list[Span]:
        """Everyone's time outside a narrowed scope in the projects its spans touch, over the same days and with the
        same replay bound, so each cell's rest is what the project read numbers beside the scope's part. A session's
        intervals never overlap, so a span equal to one of the scope's is the same time."""
        projects = frozenset(span.project_id for span in spans if span.project_id is not None)
        if not projects:
            return []
        whole = settled(
            await self._spans(principal, IntervalQuery(project_ids=projects), start, end, now),
            final,
            principal.member_id,
        )
        inside = set(spans)
        return [span for span in whole if span not in inside]

    async def time(self, query: AccountingTime) -> TimeView:
        principal = query.principal
        require_scope(principal, Scope.READ)
        scope = parse_enum(ScopeKind, query.scope, "/scope")
        group_by = parse_enum(GroupBy, query.group_by, "/group_by") if query.group_by is not None else None
        month, end, total, groups = await self._report(principal, scope, query.scope_id, query.month)
        shown = groups[group_by] if group_by is not None else []
        return TimeView(scope, query.scope_id, month.start, end, total, shown, month.key)

    # -- estimates -----------------------------------------------------------------------------------------------

    async def _projects(self, principal: Principal, project_id: uuid.UUID | None) -> frozenset[uuid.UUID]:
        visible = frozenset(await self._access.roles(principal))
        if project_id is None:
            return visible
        if project_id not in visible:
            raise NotFound("project")
        return frozenset({project_id})

    async def estimates(self, query: AccountingEstimates) -> EstimatesView:
        """The month's canonical rows, project by project (C-SN-07): the steps and runs closed in it, their items and
        one row per kind of work, decided over the whole project whatever the filters; ``run_id`` and ``kind_of_work``
        select rows and never rebuild one. Rows carry numbers only once the month is final, and their time counts from
        the first month the reads answer: a row whose run started before it, the runs of a kind's block included, is
        withheld, "past retention", since retention is removing its older time one ended session at a time."""
        principal = query.principal
        require_scope(principal, Scope.READ)
        if query.kind_of_work is not None and not 1 <= len(query.kind_of_work) <= 60:
            raise ValidationFailed("A kind of work is 1 to 60 characters.", errors=[("/kind_of_work", "length")])
        month, now = await self._month(principal, query.month)
        first = await self.retained_from(principal, now)
        projects = await self._projects(principal, query.project_id)
        closed = await self._execution.planned(
            principal, project_ids=projects, run_id=None, kind_of_work=None, start=month.start, end=month.end
        )
        by_project: dict[uuid.UUID | None, list[Planned]] = {}
        for row in closed:
            by_project.setdefault(row.project_id, []).append(row)
        calibrating = {
            (row.project_id, row.kind_of_work) for row in closed if row.calibrates and row.kind_of_work is not None
        }
        blocks = await self._execution.calibration_blocks(principal, list(calibrating), end=month.end)
        sets = [await self._month_set(principal, rows, blocks) for rows in by_project.values()]
        spans = _EstimateSpans(
            await self._estimate_spans(
                principal, projects, [row for lines, kinds in sets for row in lines], sets, first, now
            )
        )
        scopes = [self._scopes(lines, kinds, spans) for lines, kinds in sets]
        wholes = await self._whole_cells(principal, month, now, scopes)

        def decided() -> list[EstimateRow]:
            """The rows from their cells: Python over all of the rows' time, so it runs in a worker thread and leaves
            the event loop to the short requests sharing the worker."""
            rows: list[EstimateRow] = []
            for (lines, kinds), project_scopes, whole in zip(sets, scopes, wholes(), strict=True):
                rows += self._project_rows(
                    principal, query, month, now, first, lines, kinds, project_scopes, whole, spans
                )
            return rows

        rows = await asyncio.to_thread(decided)
        scope = "run" if query.run_id is not None else "project" if query.project_id is not None else "organization"
        return EstimatesView(scope, rows, month.key, month.final_from)

    async def _month_set(
        self,
        principal: Principal,
        planned: Sequence[Planned],
        blocks: Mapping[tuple[uuid.UUID | None, str], Sequence[Planned]],
    ) -> tuple[list[Planned], list[tuple[str, list[Planned]]]]:
        """One project's rows of the month: its steps and runs first closed in it, oldest first, then their items;
        and per kind of work with work in it, by name, the last block of samples complete at the month's end."""
        kinds: list[tuple[str, list[Planned]]] = []
        for kind in sorted({row.kind_of_work for row in planned if row.calibrates and row.kind_of_work is not None}):
            block = blocks.get((planned[0].project_id, kind))
            if block:
                kinds.append((kind, list(block)))
        return [*planned, *await self._item_lines(principal, planned)], kinds

    async def _estimate_spans(
        self,
        principal: Principal,
        projects: frozenset[uuid.UUID],
        lines: Sequence[Planned],
        sets: Sequence[tuple[list[Planned], list[tuple[str, list[Planned]]]]],
        start: dt.datetime,
        now: dt.datetime,
    ) -> list[Span]:
        """The rows' and samples' time from ``start``, the first month the reads answer."""
        samples = [row for _, kinds in sets for _, block in kinds for row in block]
        steps = frozenset(step for row in (*lines, *samples) for step in row.step_ids)
        items = frozenset(row.item_id for row in lines if not row.step_ids and row.item_id is not None)
        spans: list[Span] = []
        if steps:
            spans += await self._spans(principal, IntervalQuery(step_ids=steps, project_ids=projects), start, now, now)
        if items:
            spans += await self._spans(principal, IntervalQuery(item_ids=items, project_ids=projects), start, now, now)
        return spans

    def _scopes(
        self, lines: Sequence[Planned], kinds: Sequence[tuple[str, list[Planned]]], spans: _EstimateSpans
    ) -> list[EstimateScope]:
        """One project's rows as the differencing rule reads them: each line's steps and time, then each kind of
        work's block."""
        scopes = [EstimateScope(row.step_ids, tuple(self._covered(row, spans))) for row in lines]
        return scopes + [
            EstimateScope(
                frozenset(step for row in block for step in row.step_ids),
                tuple(span for row in block for span in self._covered(row, spans)),
            )
            for _, block in kinds
        ]

    def _project_rows(
        self,
        principal: Principal,
        query: AccountingEstimates,
        month: CalendarMonth,
        now: dt.datetime,
        first: dt.datetime,
        lines: Sequence[Planned],
        kinds: Sequence[tuple[str, list[Planned]]],
        scopes: Sequence[EstimateScope],
        whole: Callable[[EstimateScope], bool],
        spans: _EstimateSpans,
    ) -> list[EstimateRow]:
        """Each selected row: past retention when one of its runs started before ``first``, whether or not the month
        is final, since it never carries a number; otherwise numbered or withheld by the month and the rules."""
        numbered = numbered_rows(scopes, principal.member_id, month.zone, whole)
        final = month.is_final(now)
        selected = self._selected(query, lines)
        rows: list[EstimateRow] = []
        for row, scope, shown in zip(lines, scopes[: len(lines)], numbered[: len(lines)], strict=True):
            if row not in selected:
                continue
            if past_retention([row.run_started_at], first):
                rows.append(self._past_retention(str(row.ref), row.kind_of_work, row.estimate_minutes))
            elif final:
                rows.append(self._row(principal, row, scope.spans, numbered=shown))
            else:
                rows.append(
                    self._withheld(
                        principal, str(row.ref), row.kind_of_work, row.estimate_minutes, scope.spans, NOT_FINAL
                    )
                )
        chosen = {row.kind_of_work for row in selected if row.kind_of_work is not None}
        for (kind, block), scope, shown in zip(kinds, scopes[len(lines) :], numbered[len(lines) :], strict=True):
            if not ((query.run_id is None and query.kind_of_work is None) or kind in chosen):
                continue
            ref, estimate = f"kind_of_work:{kind}", self._block_estimate(block)
            if past_retention((sample.run_started_at for sample in block), first):
                rows.append(self._past_retention(ref, kind, estimate))
            elif final:
                rows.append(self._calibration(principal, kind, block, spans, numbered=shown))
            else:
                rows.append(self._withheld(principal, ref, kind, estimate, scope.spans, NOT_FINAL))
        return rows

    async def _whole_cells(
        self,
        principal: Principal,
        month: CalendarMonth,
        now: dt.datetime,
        projects_scopes: Sequence[Sequence[EstimateScope]],
    ) -> Callable[[], list[Callable[[EstimateScope], bool]]]:
        """For each project's rows, whether a row holds whole cells of the time report (ADR 0058): its time beside
        everyone's time in the projects its rows touch, from the day their time starts to the month's end, in the
        cells of the organization's days. A row's rest is that time less the row's, session by session, so it holds
        other steps' time and the row's own steps after its close. The month is final before a row shows a number,
        so no replay can change the rest.

        Everyone's time and what names its cells are read once for every project, over the widest of their windows;
        each project's is that time in its own projects, cut once into the cells of its own window's days
        (``CellsAround``), which leaves out what lies outside them, so a row is decided in its own cells alone. The
        reads run here, on the event loop; the cells are cut by the function answered, which the estimates read calls
        in a worker thread with the rows' decision."""
        windows: list[tuple[dt.datetime, dt.datetime, frozenset[uuid.UUID]] | None] = []
        for scopes in projects_scopes:
            parts = [span for scope in scopes for span in scope.spans]
            if not parts:
                windows.append(None)
                continue
            start = day_start(min(span.start for span in parts), month.zone)
            end = max(month.end, *(span.end for span in parts))
            windows.append((start, end, frozenset(span.project_id for span in parts if span.project_id is not None)))
        read = [window for window in windows if window is not None and window[2]]
        around: list[Span] = []
        if read:
            projects = frozenset(project for _, _, touched in read for project in touched)
            first, last = min(start for start, _, _ in read), max(end for _, end, _ in read)
            around = await self._spans(principal, IntervalQuery(project_ids=projects), first, last, now)
        parts = [span for scopes in projects_scopes for scope in scopes for span in scope.spans]
        labels = await self._labels(principal, [*around, *parts]) if parts else {}

        def cut() -> list[Callable[[EstimateScope], bool]]:
            by_project: dict[uuid.UUID | None, list[Span]] = {}
            for span in around:
                by_project.setdefault(span.project_id, []).append(span)
            wholes: list[Callable[[EstimateScope], bool]] = []
            for window in windows:
                if window is None:
                    wholes.append(lambda row: True)
                    continue
                start, end, touched = window
                near = [span for project in touched for span in by_project.get(project, ())]
                cells = CellsAround(near, calendar_days(start, end, month.zone), labels)
                wholes.append(lambda row, cells=cells: cells.whole(row.spans, principal.member_id))
            return wholes

        return cut

    @staticmethod
    def _selected(query: AccountingEstimates, lines: Sequence[Planned]) -> list[Planned]:
        """The rows the filters select: a run's steps, the run and its item; a kind of work's steps and runs."""
        chosen = list(lines)
        if query.run_id is not None:
            wanted = NodeRef.of(NodeType.RUN, query.run_id)
            run = next((row for row in lines if row.ref == wanted), None)
            steps = run.step_ids if run is not None else frozenset[uuid.UUID]()
            chosen = [
                row
                for row in chosen
                if run is not None
                and (
                    (row.ref.type is NodeType.ITEM and steps <= row.step_ids)
                    or (row.ref.type is not NodeType.ITEM and row.step_ids and row.step_ids <= steps)
                )
            ]
        if query.kind_of_work is not None:
            chosen = [row for row in chosen if row.kind_of_work == query.kind_of_work]
        return chosen

    async def _item_lines(self, principal: Principal, planned: Sequence[Planned]) -> list[Planned]:
        """One row per work item with a run row here, in the order of its first run row: its runs' steps and the sum
        of their estimates, null when none has one (ADR 0055), started with its first run and closed with its last."""
        runs: dict[uuid.UUID, list[Planned]] = {}
        for row in planned:
            if row.ref.type is NodeType.RUN and row.item_id is not None:
                runs.setdefault(row.item_id, []).append(row)
        if not runs:
            return []
        items = await self._items.item_summaries(principal.org_id, set(runs))
        lines: list[Planned] = []
        for item_id, found in runs.items():
            if item_id not in items:
                continue
            estimates = [row.estimate_minutes for row in found if row.estimate_minutes is not None]
            lines.append(
                Planned(
                    NodeRef.item(items[item_id].human_id),
                    sum(estimates) if estimates else None,
                    None,
                    frozenset(step for row in found for step in row.step_ids),
                    item_id,
                    closed_at=max((row.closed_at for row in found if row.closed_at is not None), default=None),
                    project_id=found[0].project_id,
                    run_started_at=min(
                        (row.run_started_at for row in found if row.run_started_at is not None), default=None
                    ),
                )
            )
        return lines

    @staticmethod
    def _covered(row: Planned, spans: _EstimateSpans) -> list[Span]:
        """A step, run or item's time is its steps'; an item's estimate without steps is the item's time from its first
        run's start, as no step's time precedes its run's; each up to its close (C-SN-07), so work after a close never
        changes the month it closed in. Its spans keep the order they were read in."""
        if len(row.step_ids) == 1:
            found = [span for _, span in spans.by_step.get(next(iter(row.step_ids)), ())]
        elif row.step_ids:
            found = [span for _, span in sorted(pair for step in row.step_ids for pair in spans.by_step.get(step, ()))]
        else:
            found = [span for _, span in spans.by_item.get(row.item_id, ())] if row.item_id is not None else []
            if row.run_started_at is not None:
                lower = row.run_started_at
                found = [replace(span, start=max(span.start, lower)) for span in found if span.end > lower]
        if row.closed_at is None:
            return found
        upper = row.closed_at
        return [replace(span, end=min(span.end, upper)) for span in found if span.start < upper]

    @staticmethod
    def _block_estimate(block: Sequence[Planned]) -> int | None:
        return sum(row.estimate_minutes or 0 for row in block) or None

    @staticmethod
    def _past_retention(ref: str, kind: str | None, estimate: int | None) -> EstimateRow:
        """A row whose time retention may be removing: no number and no share of the reader's, which shrinks too."""
        return EstimateRow(ref, kind, estimate, None, None, PAST_RETENTION)

    @staticmethod
    def _withheld(
        principal: Principal,
        ref: str,
        kind: str | None,
        estimate: int | None,
        spans: Collection[Span],
        reason: str = SUPPRESSED,
    ) -> EstimateRow:
        """A row without a number: the reason and the reader's own share, as every suppressed figure."""
        return EstimateRow(
            ref, kind, estimate, withheld(list(spans), principal.member_id, reason).wall_minutes, None, reason
        )

    def _row(self, principal: Principal, row: Planned, spans: Collection[Span], *, numbered: bool) -> EstimateRow:
        if not numbered:
            return self._withheld(principal, str(row.ref), row.kind_of_work, row.estimate_minutes, spans)
        shown, ratio = against_estimate(list(spans), row.estimate_minutes, principal.member_id)
        return EstimateRow(
            str(row.ref), row.kind_of_work, row.estimate_minutes, shown.wall_minutes, ratio, shown.suppressed
        )

    def _calibration(
        self, principal: Principal, kind: str, block: Sequence[Planned], spans: _EstimateSpans, *, numbered: bool
    ) -> EstimateRow:
        """A kind of work's row: the median ratio of its last complete block of samples (R28.9, D534, C-SN-07)."""
        samples = [(self._covered(row, spans), row.estimate_minutes) for row in block]
        estimate = self._block_estimate(block)
        if not numbered:
            return self._withheld(
                principal, f"kind_of_work:{kind}", kind, estimate, [span for sample, _ in samples for span in sample]
            )
        shown, ratio = calibration(samples, principal.member_id)
        return EstimateRow(f"kind_of_work:{kind}", kind, estimate, shown.wall_minutes, ratio, shown.suppressed)

    # -- export --------------------------------------------------------------------------------------------------

    async def export(self, query: AccountingExport) -> ExportView:
        """The totals the time report shows the reader for one month of a member, team or project scope (R36.6,
        AC-130): the month's total, keyed by the month, then each day, item and agent kind, under the time report's
        rules and with its one decision (C-SN-08), so a row carries a number only when the time read does. A project's
        export then holds the rows the estimates read answers the reader for the project and month, in its order and
        from its one decision, read in the same transaction and so at the same database time; a member or a team has
        no estimates of its own, since a month's estimates are rows of a project (C-SN-07)."""
        principal = query.principal
        require_scope(principal, Scope.READ)
        scope = parse_enum(ScopeKind, query.scope, "/scope")
        if scope not in _EXPORT_SCOPES:
            raise ValidationFailed("Exports cover a member, a team or a project.", errors=[("/scope", "not exported")])
        month, _, total, groups = await self._report(principal, scope, query.scope_id, query.month)
        totals = [
            ("total", Group(month.key, total)),
            *((by.value, group) for by in (GroupBy.DAY, GroupBy.ITEM, GroupBy.AGENT_KIND) for group in groups[by]),
        ]
        rows: list[dict[str, object]] = [
            {
                "scope": scope.value,
                "id": query.scope_id,
                "group": by,
                "key": group.key,
                "wall_minutes": group.figure.wall_minutes,
                "agent_minutes": group.figure.agent_minutes,
                "kind_of_work": None,
                "estimate_minutes": None,
                "actual_minutes": None,
                "ratio": None,
                "suppressed": group.figure.suppressed,
            }
            for by, group in totals
        ]
        if scope is ScopeKind.PROJECT:
            project_id = self._decode(scope, query.scope_id)
            estimated = await self.estimates(AccountingEstimates(principal, project_id=project_id, month=query.month))
            rows += [
                {
                    "scope": scope.value,
                    "id": query.scope_id,
                    "group": "estimate",
                    "key": row.ref,
                    "wall_minutes": None,
                    "agent_minutes": None,
                    "kind_of_work": row.kind_of_work,
                    "estimate_minutes": row.estimate_minutes,
                    "actual_minutes": row.actual_minutes,
                    "ratio": row.ratio,
                    "suppressed": row.suppressed,
                }
                for row in estimated.rows
            ]
        return ExportView(rows)
