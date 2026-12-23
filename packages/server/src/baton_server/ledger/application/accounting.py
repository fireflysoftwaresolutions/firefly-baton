"""Accounting (R36.1 to R36.3, R36.6): active time of a scope, estimates against actuals, the JSON export, and the
intervals the hook endpoints extend with every session event.

Every figure goes through ``ledger.domain.accounting.figure``: a reader sees a figure over at least 3 people, or
only their own share of one over fewer (D21). Time outside the projects the reader may see is not counted, except
the reader's own time when they ask for themself.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Sequence

from pyfly.container import service

from baton_server.ledger.application.access import LedgerAccess, require_scope
from baton_server.ledger.application.commands import AccountingEstimates, AccountingExport, AccountingTime
from baton_server.ledger.application.ports import Directory, Execution, IntervalQuery, IntervalStore, Planned
from baton_server.ledger.application.views import EstimateRow, EstimatesView, ExportView, TimeView
from baton_server.ledger.domain.accounting import (
    ActiveInterval,
    Group,
    GroupBy,
    ScopeKind,
    Span,
    WorkContext,
    against_estimate,
    by_calendar,
    by_key,
    calendar_windows,
    calibration,
    clip,
    figure,
    period,
    place_event,
    zone,
)
from baton_server.ledger.domain.values import parse_enum
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.ids import InvalidTypeIdError, decode, uuid7
from baton_server.shared.kernel.principal import Principal, Scope
from baton_server.work.application.api import ItemDirectory

EARLIEST = dt.datetime(2000, 1, 1, tzinfo=dt.UTC)
CALIBRATION_RUNS = 20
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
        are not journaled (events.md, ``accounting.interval_closed``)."""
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

    async def _groups(
        self,
        principal: Principal,
        spans: Sequence[Span],
        group_by: GroupBy,
        start: dt.datetime,
        end: dt.datetime,
        tz_name: str | None,
    ) -> list[Group]:
        reader = principal.member_id
        match group_by:
            case GroupBy.DAY | GroupBy.WEEK:
                return by_calendar(spans, calendar_windows(start, end, zone(tz_name), group_by), reader)
            case GroupBy.ITEM:
                items = await self._items.item_summaries(principal.org_id, {s.item_id for s in spans if s.item_id})
                return by_key(
                    spans,
                    lambda s: s.item_id,
                    lambda k: items[k].human_id if k is not None and k in items else "none",
                    reader,
                )
            case GroupBy.PROJECT:
                projects = await self._portfolio.projects(
                    principal.org_id, {s.project_id for s in spans if s.project_id}
                )
                return by_key(
                    spans,
                    lambda s: s.project_id,
                    lambda k: projects[k].key if k is not None and k in projects else "none",
                    reader,
                )
            case GroupBy.KIND_OF_WORK:
                kinds = await self._execution.kinds_of_work(principal.org_id, {s.step_id for s in spans if s.step_id})
                return by_key(
                    spans, lambda s: kinds.get(s.step_id) if s.step_id else None, lambda k: k or "none", reader
                )

    async def time(self, query: AccountingTime) -> TimeView:
        principal = query.principal
        require_scope(principal, Scope.READ)
        scope = parse_enum(ScopeKind, query.scope, "/scope")
        group_by = parse_enum(GroupBy, query.group_by, "/group_by") if query.group_by is not None else None
        now = await self._clock.now()
        start, end = period(query.start, query.end, now)
        tz_name = query.tz
        zone(tz_name)
        spans = await self._spans(principal, await self._query(principal, scope, query.scope_id), start, end, now)
        groups = await self._groups(principal, spans, group_by, start, end, tz_name) if group_by is not None else []
        return TimeView(scope, query.scope_id, start, end, figure(spans, principal.member_id), groups)

    # -- estimates -----------------------------------------------------------------------------------------------

    async def _projects(self, principal: Principal, project_id: uuid.UUID | None) -> frozenset[uuid.UUID]:
        visible = frozenset(await self._access.roles(principal))
        if project_id is None:
            return visible
        if project_id not in visible:
            raise NotFound("project")
        return frozenset({project_id})

    async def estimates(self, query: AccountingEstimates) -> EstimatesView:
        principal = query.principal
        require_scope(principal, Scope.READ)
        if query.kind_of_work is not None and not 1 <= len(query.kind_of_work) <= 60:
            raise ValidationFailed("A kind of work is 1 to 60 characters.", errors=[("/kind_of_work", "length")])
        now = await self._clock.now()
        start, end = period(query.start, query.end, now)
        projects = await self._projects(principal, query.project_id)
        planned = await self._execution.planned(
            principal, project_ids=projects, run_id=query.run_id, kind_of_work=query.kind_of_work, start=start, end=end
        )
        steps = frozenset(step for row in planned for step in row.step_ids)
        items = frozenset(row.item_id for row in planned if row.item_id is not None)
        spans: list[Span] = []
        if steps:
            spans += await self._spans(
                principal, IntervalQuery(step_ids=steps, project_ids=projects), EARLIEST, now, now
            )
        if items:
            spans += await self._spans(
                principal, IntervalQuery(item_ids=items, project_ids=projects), EARLIEST, now, now
            )
        rows = [self._row(principal, row, spans) for row in planned]
        rows.extend(self._calibration(principal, planned, spans))
        scope = "run" if query.run_id is not None else "project" if query.project_id is not None else "organization"
        return EstimatesView(scope, rows)

    @staticmethod
    def _covered(row: Planned, spans: Collection[Span]) -> list[Span]:
        """A step or run's time is its steps'; an item's estimate without steps is the item's time."""
        if row.step_ids:
            return [span for span in spans if span.step_id is not None and span.step_id in row.step_ids]
        return [span for span in spans if row.item_id is not None and span.item_id == row.item_id]

    def _row(self, principal: Principal, row: Planned, spans: Collection[Span]) -> EstimateRow:
        shown, ratio = against_estimate(self._covered(row, spans), row.estimate_minutes, principal.member_id)
        return EstimateRow(
            str(row.ref), row.kind_of_work, row.estimate_minutes, shown.wall_minutes, ratio, shown.suppressed
        )

    def _calibration(
        self, principal: Principal, planned: Sequence[Planned], spans: Collection[Span]
    ) -> list[EstimateRow]:
        """Per kind of work, the median ratio of its last 20 finished steps and runs of done runs (R28.9, D534)."""
        rows: list[EstimateRow] = []
        calibrating = [row for row in planned if row.calibrates]
        for kind in sorted({row.kind_of_work for row in calibrating if row.kind_of_work is not None}):
            recent = [row for row in calibrating if row.kind_of_work == kind][-CALIBRATION_RUNS:]
            samples = [(self._covered(row, spans), row.estimate_minutes) for row in recent]
            shown, ratio = calibration(samples, principal.member_id)
            estimate = sum(row.estimate_minutes or 0 for row in recent) or None
            rows.append(
                EstimateRow(f"kind_of_work:{kind}", kind, estimate, shown.wall_minutes, ratio, shown.suppressed)
            )
        return rows

    # -- export --------------------------------------------------------------------------------------------------

    async def export(self, query: AccountingExport) -> ExportView:
        """Time per day (UTC) and per item of a member, team or project scope, under the same minimum (R36.6)."""
        principal = query.principal
        require_scope(principal, Scope.READ)
        scope = parse_enum(ScopeKind, query.scope, "/scope")
        if scope not in _EXPORT_SCOPES:
            raise ValidationFailed("Exports cover a member, a team or a project.", errors=[("/scope", "not exported")])
        now = await self._clock.now()
        start, end = period(query.start, query.end, now)
        spans = await self._spans(principal, await self._query(principal, scope, query.scope_id), start, end, now)
        rows: list[dict[str, object]] = []
        for kind, groups in (
            ("day", await self._groups(principal, spans, GroupBy.DAY, start, end, None)),
            ("item", await self._groups(principal, spans, GroupBy.ITEM, start, end, None)),
        ):
            for group in groups:
                rows.append(
                    {
                        "scope": scope.value,
                        "id": query.scope_id,
                        "group": kind,
                        "key": group.key,
                        "wall_minutes": group.figure.wall_minutes,
                        "agent_minutes": group.figure.agent_minutes,
                        "suppressed": group.figure.suppressed,
                    }
                )
        return ExportView(rows)
