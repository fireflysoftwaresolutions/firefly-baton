"""In-memory execution ports and gateways for unit tests: the same contracts as the ``@repository`` classes and the
gateway adapters, with every filter applied."""

from __future__ import annotations

import copy
import dataclasses
import datetime as dt
import json
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

from baton_protocol.ids import encode
from baton_server.coordination.application.api import LockCause
from baton_server.execution.application.ports import (
    GitSource,
    PlannedWork,
    PlanTakeFacts,
    ProjectName,
    ReplayCounts,
    RunsSeen,
    SessionFilter,
    SessionProject,
    SourceRef,
)
from baton_server.execution.domain.calibration import BLOCK, runs_after_the_last_block
from baton_server.execution.domain.procedures import (
    Procedure,
    RequiredApproval,
    RequiredCheck,
    TemplateRequirements,
)
from baton_server.execution.domain.sessions import Lane, Session, SessionLogLine, StatusBlock
from baton_server.execution.domain.work import (
    Activity,
    ActivityState,
    Decision,
    DecisionState,
    Notice,
    ProgressRun,
    RunMessage,
    RunState,
    StepCheckpoint,
    StepState,
)
from baton_server.identity.application.api import Agent, Device, MemberSummary, Organization, TokenSecret
from baton_server.identity.domain.devices import CLOUD_RUNNERS, DeviceKind
from baton_server.identity.domain.organization import MemberStatus
from baton_server.identity.domain.tokens import TokenKind, generate_token, new_token
from baton_server.inbox.application.api import StepApprovalOpening
from baton_server.inbox.domain.events import Decider, TakeFor
from baton_server.journal.application.api import AsOf
from baton_server.ledger.application.api import EvidenceApproval, EvidenceKind, StepEvidence
from baton_server.shared.kernel.assignment import DIRECT_HOST, WorkLimits
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, ProjectRole, Scope
from baton_server.shared.kernel.work_units import RunItem
from packages.server.tests.unit.journal.fakes import MemoryJournal


class MemoryExecution:
    def __init__(self) -> None:
        self.sessions: dict[uuid.UUID, Session] = {}
        self.lanes: dict[uuid.UUID, Lane] = {}
        self.activities: dict[uuid.UUID, Activity] = {}
        self.runs: dict[uuid.UUID, ProgressRun] = {}
        self.decisions: dict[uuid.UUID, Decision] = {}
        self.messages: dict[uuid.UUID, RunMessage] = {}
        self.statuses: list[StatusBlock] = []
        self.log_lines: list[SessionLogLine] = []
        self.notices: list[Notice] = []
        self.heartbeats = 0
        self.calibration_rows: list[tuple[int, float, uuid.UUID]] = []
        self.checkpoints: list[StepCheckpoint] = []
        self.plan_moments: list[AsOf | None] = []


def _page[T](items: list[T], page: PageRequest) -> Page[T]:
    return Page(items[: page.limit], None)


class Sessions:
    def __init__(self, state: MemoryExecution) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, session_id: uuid.UUID | None, *, moment: Any = None) -> Session | None:
        """These fakes keep no history: as of a moment (``moment``), every read answers the state now."""
        found = self.state.sessions.get(session_id) if session_id else None
        return copy.copy(found) if found else None

    async def locked(self, org_id: uuid.UUID, session_id: uuid.UUID) -> Session | None:
        return await self.get(org_id, session_id)

    async def locked_many(self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID]) -> list[Session]:
        found = [await self.get(org_id, session_id) for session_id in sorted(set(session_ids))]
        return [session for session in found if session is not None]

    async def find_live(
        self, org_id: uuid.UUID, device_id: uuid.UUID | None, host_kind: str, host_session_id: str
    ) -> Session | None:
        for session in self.state.sessions.values():
            key = (session.device_id, session.host_kind, session.host_session_id)
            if key == (device_id, host_kind, host_session_id) and session.live:
                return copy.copy(session)
        return None

    async def add(self, session: Session) -> None:
        self.state.sessions[session.id] = copy.copy(session)

    async def save(self, session: Session) -> None:
        self.state.sessions[session.id] = copy.copy(session)

    async def heartbeat(self, session: Session) -> None:
        self.state.heartbeats += 1
        await self.save(session)

    async def list(
        self, org_id: uuid.UUID, session_filter: SessionFilter, page: PageRequest, *, moment: Any = None
    ) -> Page[Session]:
        """The sessions of the present: the fake keeps no history, so ``moment`` reads the same."""
        found = [
            copy.copy(s)
            for s in self.state.sessions.values()
            if s.state in session_filter.states
            and (session_filter.project_id is None or s.project_id == session_filter.project_id)
            and (session_filter.member_id is None or s.member_id == session_filter.member_id)
            and (session_filter.device_id is None or s.device_id == session_filter.device_id)
            and (session_filter.ended_since is None or s.ended_at is None or s.ended_at >= session_filter.ended_since)
        ]
        found.sort(key=lambda s: (s.started_at, s.id), reverse=True)
        return _page(found, page)

    async def due(self, org_id: uuid.UUID, at: dt.datetime, limit: int) -> list[Session]:
        return [copy.copy(s) for s in self.state.sessions.values() if s.live and s.org_id == org_id][:limit]

    async def due_organizations(self) -> list[uuid.UUID]:
        return sorted({s.org_id for s in self.state.sessions.values() if s.live})

    async def live_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[Session]]:
        found: dict[uuid.UUID, list[Session]] = {}
        for session in sorted(self.state.sessions.values(), key=lambda s: (s.started_at, s.id)):
            if session.live and session.member_id is not None and session.member_id in member_ids:
                found.setdefault(session.member_id, []).append(copy.copy(session))
        return found

    async def live_of_device(self, org_id: uuid.UUID, device_id: uuid.UUID) -> list[uuid.UUID]:
        return [s.id for s in self.state.sessions.values() if s.device_id == device_id and s.live]

    async def live_of_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[uuid.UUID]:
        return [s.id for s in self.state.sessions.values() if s.member_id == member_id and s.live]

    async def others_live_in_project(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        *,
        besides_session: uuid.UUID,
        member_id: uuid.UUID | None,
        limit: int,
        direct: bool | None = None,
    ) -> tuple[list[Session], int]:
        found = sorted(
            (
                s
                for s in self.state.sessions.values()
                if s.project_id == project_id
                and s.live
                and s.id != besides_session
                and (member_id is None or s.member_id == member_id)
                and (direct is None or (s.host_kind == DIRECT_HOST) is direct)
            ),
            key=lambda s: (-s.started_at.timestamp(), s.id),
        )
        return [copy.copy(s) for s in found[: max(limit, 0)]], len(found)

    async def claims_held(
        self, org_id: uuid.UUID, session_ids: Sequence[uuid.UUID], *, moment: Any = None
    ) -> dict[uuid.UUID, int]:
        return dict.fromkeys(session_ids, 0)

    async def many(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], *, moment: Any = None
    ) -> dict[uuid.UUID, Session]:
        return {i: copy.copy(self.state.sessions[i]) for i in session_ids if i in self.state.sessions}


class Lanes:
    def __init__(self, state: MemoryExecution) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, lane_id: uuid.UUID) -> Lane | None:
        return self.state.lanes.get(lane_id)

    async def find_live(self, org_id: uuid.UUID, session_id: uuid.UUID, host_agent_id: str) -> Lane | None:
        return next(
            (
                lane
                for lane in self.state.lanes.values()
                if lane.session_id == session_id and lane.host_agent_id == host_agent_id and lane.ended_at is None
            ),
            None,
        )

    async def add(self, lane: Lane) -> None:
        self.state.lanes[lane.id] = lane

    async def save(self, lane: Lane) -> None:
        self.state.lanes[lane.id] = lane

    async def live_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[Lane]:
        return [lane for lane in self.state.lanes.values() if lane.session_id == session_id and lane.ended_at is None]

    async def many(
        self, org_id: uuid.UUID, lane_ids: Collection[uuid.UUID], *, moment: Any = None
    ) -> dict[uuid.UUID, Lane]:
        return {i: self.state.lanes[i] for i in lane_ids if i in self.state.lanes}

    async def live_of_sessions(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], *, moment: Any = None
    ) -> dict[uuid.UUID, list[Lane]]:
        found: dict[uuid.UUID, list[Lane]] = {}
        for lane in self.state.lanes.values():
            if lane.session_id in session_ids and lane.ended_at is None:
                found.setdefault(lane.session_id, []).append(lane)
        return found


_OPEN = (ActivityState.RUNNING, ActivityState.PAUSED)


class Activities:
    def __init__(self, state: MemoryExecution) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, activity_id: uuid.UUID, *, moment: Any = None) -> Activity | None:
        return self.state.activities.get(activity_id)

    async def add(self, activity: Activity) -> None:
        self.state.activities[activity.id] = activity

    async def save(self, activity: Activity) -> None:
        self.state.activities[activity.id] = activity

    async def open_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[Activity]:
        return [a for a in self.state.activities.values() if a.session_id == session_id and a.state in _OPEN]

    async def many(self, org_id: uuid.UUID, activity_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Activity]:
        return {i: self.state.activities[i] for i in activity_ids if i in self.state.activities}

    async def current_of_sessions(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], *, moment: Any = None
    ) -> dict[uuid.UUID, Activity]:
        found: dict[uuid.UUID, Activity] = {}
        for activity in sorted(self.state.activities.values(), key=lambda a: a.started_at):
            if activity.session_id in session_ids and activity.state in _OPEN:
                found[activity.session_id] = activity
        return found

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        item_id: uuid.UUID | None = None,
        session_id: uuid.UUID | None = None,
        states: tuple[str, ...] | None = None,
        moment: Any = None,
    ) -> Page[Activity]:
        found = [
            a
            for a in self.state.activities.values()
            if (item_id is None or a.item_id == item_id)
            and (session_id is None or a.session_id == session_id)
            and (states is None or a.state.value in states)
        ]
        return _page(found, page)


class Runs:
    """``journal``: the journal the runs' entries go to, which ``started_by`` reads; without it no start is known."""

    def __init__(self, state: MemoryExecution, journal: MemoryJournal | None = None) -> None:
        self.state = state
        self.journal = journal

    async def started_by(
        self, org_id: uuid.UUID, run_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, tuple[Attribution, dt.datetime]]:
        if self.journal is None:
            return {}
        found: dict[uuid.UUID, tuple[Attribution, dt.datetime]] = {}
        wanted = {str(run_id) for run_id in run_ids}
        entries = (entry for chain in self.journal.entries_by_chain.values() for entry in chain)
        for entry in sorted(entries, key=lambda e: e.recorded_at):
            if entry.type == "run.started" and entry.subject_id in wanted:
                found.setdefault(uuid.UUID(entry.subject_id), (entry.attribution, entry.recorded_at))
        return found

    async def latest_runs_of_items(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, ProgressRun]:
        latest: dict[uuid.UUID, ProgressRun] = {}
        for run in sorted(self.state.runs.values(), key=lambda r: (r.started_at, r.id)):
            if run.item_id is not None and run.item_id in item_ids:
                latest[run.item_id] = run
        return latest

    async def runs_of_plan(
        self, org_id: uuid.UUID, plan_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> list[ProgressRun]:
        """The present runs; ``plan_moments`` records each moment asked, which the history tables would answer."""
        self.state.plan_moments.append(moment)
        return sorted(
            (run for run in self.state.runs.values() if run.plan_id == plan_id), key=lambda r: (r.started_at, r.id)
        )

    async def at_work(self, org_id: uuid.UUID, session_id: uuid.UUID) -> bool:
        steps = (step for run in self.state.runs.values() for step in run.steps)
        running = any(step.state is StepState.RUNNING and step.session_id == session_id for step in steps)
        return running or any(
            a.session_id == session_id and a.state is ActivityState.RUNNING for a in self.state.activities.values()
        )

    async def running_of_sessions(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], *, moment: Any = None
    ) -> list[ProgressRun]:
        found = {run.id: run for session_id in session_ids for run in await self.running_of_session(org_id, session_id)}
        return [found[run_id] for run_id in sorted(found)]

    async def running_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[ProgressRun]:
        return sorted(
            (
                run
                for run in self.state.runs.values()
                if not run.finished
                and any(s.state is StepState.RUNNING and s.session_id == session_id for s in run.steps)
            ),
            key=lambda run: run.id,
        )

    async def agents_at_work(
        self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID], project_ids: Collection[uuid.UUID]
    ) -> frozenset[uuid.UUID]:
        ran = {s.agent_id for s in self.state.sessions.values() if s.project_id in project_ids}
        held = {
            step.assignee_agent_id
            for run in self.state.runs.values()
            if run.project_id in project_ids
            for step in run.steps
            if not step.state.closed and step.assignee_agent_id is not None
        }
        return frozenset((ran | held) & set(agent_ids))

    async def running_steps_of(
        self, org_id: uuid.UUID, *, member_ids: Collection[uuid.UUID], agent_ids: Collection[uuid.UUID]
    ) -> list[tuple[uuid.UUID, uuid.UUID | None, uuid.UUID | None]]:
        return sorted(
            (step.id, step.assignee_member_id, step.assignee_agent_id)
            for run in self.state.runs.values()
            for step in run.steps
            if step.state is StepState.RUNNING
            and (step.assignee_member_id in member_ids or step.assignee_agent_id in agent_ids)
        )

    async def get(self, org_id: uuid.UUID, run_id: uuid.UUID, *, moment: Any = None) -> ProgressRun | None:
        return self.state.runs.get(run_id)

    async def run_projects(
        self, org_id: uuid.UUID, run_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, uuid.UUID | None]:
        return {run_id: self.state.runs[run_id].project_id for run_id in run_ids if run_id in self.state.runs}

    async def live_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> ProgressRun | None:
        return next((r for r in self.state.runs.values() if r.session_id == session_id and r.live), None)

    async def live_of_sessions(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], *, moment: Any = None
    ) -> dict[uuid.UUID, ProgressRun]:
        return {
            r.session_id: r
            for r in self.state.runs.values()
            if r.session_id is not None and r.session_id in session_ids and r.live
        }

    async def step_sites(
        self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID | None, str | None, int | None]]:
        return {
            step.id: (run.id, run.project_id, step.kind_of_work, step.estimate_minutes)
            for run in self.state.runs.values()
            for step in run.steps
            if step.id in step_ids
        }

    async def run_starts(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, dt.datetime]:
        return {
            step.id: run.started_at for run in self.state.runs.values() for step in run.steps if step.id in step_ids
        }

    def _closed_work(self, project_ids: Collection[uuid.UUID]) -> list[PlannedWork]:
        """Every closed step and done run of the projects, by close, a step before a run at the same moment, then
        by id, as ``closed_between`` and ``last_blocks`` number them."""
        found: list[PlannedWork] = []
        for run in self.state.runs.values():
            if run.project_id not in project_ids:
                continue
            done = run.state is RunState.DONE
            for step in run.steps:
                closed = step.first_closed_at or step.closed_at
                if closed is not None:
                    found.append(
                        PlannedWork(
                            "step",
                            step.id,
                            step.estimate_minutes,
                            step.kind_of_work,
                            frozenset({step.id}),
                            calibrates=done,
                            closed_at=closed,
                            project_id=run.project_id,
                            run_started_at=run.started_at,
                        )
                    )
            if done and run.ended_at is not None:
                found.append(
                    PlannedWork(
                        "run",
                        run.id,
                        run.estimate_minutes,
                        run.kind_of_work,
                        frozenset(step.id for step in run.steps),
                        run.item_id,
                        closed_at=run.ended_at,
                        project_id=run.project_id,
                        run_started_at=run.started_at,
                    )
                )
        earliest = dt.datetime.min.replace(tzinfo=dt.UTC)
        return sorted(found, key=lambda w: (w.closed_at or earliest, w.kind != "step", w.id))

    def _sampled(self, work: PlannedWork) -> dt.datetime | None:
        """When ``work`` is a calibration sample: a step at the later of its first close and its run's end, a run at
        its end."""
        if work.kind != "step" or work.closed_at is None:
            return work.closed_at
        ended = next(run.ended_at for run in self.state.runs.values() if any(s.id == work.id for s in run.steps))
        return work.closed_at if ended is None else max(work.closed_at, ended)

    def _sampled_before(self, work: PlannedWork, end: dt.datetime) -> bool:
        sampled = self._sampled(work)
        return sampled is not None and sampled < end

    async def closed_between(
        self,
        org_id: uuid.UUID,
        *,
        project_ids: Collection[uuid.UUID],
        run_id: uuid.UUID | None,
        kind_of_work: str | None,
        start: dt.datetime,
        end: dt.datetime,
    ) -> list[PlannedWork]:
        runs = {run.id: run for run in self.state.runs.values()}
        return [
            dataclasses.replace(work, calibrates=work.calibrates and self._sampled_before(work, end))
            if work.kind == "step"
            else work
            for work in self._closed_work(project_ids)
            if work.closed_at is not None
            and start <= work.closed_at < end
            and (kind_of_work is None or work.kind_of_work == kind_of_work)
            and (
                run_id is None
                or work.id == run_id
                or (work.kind == "step" and any(step.id == work.id for step in runs[run_id].steps))
            )
        ]

    async def last_blocks(
        self, org_id: uuid.UUID, kinds: Collection[tuple[uuid.UUID, str]], end: dt.datetime
    ) -> dict[tuple[uuid.UUID, str], list[PlannedWork]]:
        blocks: dict[tuple[uuid.UUID, str], list[PlannedWork]] = {}
        for project_id, kind in kinds:
            earliest = dt.datetime.min.replace(tzinfo=dt.UTC)
            samples = sorted(
                (
                    work
                    for work in self._closed_work([project_id])
                    if work.calibrates and work.kind_of_work == kind and self._sampled_before(work, end)
                ),
                key=lambda w: (self._sampled(w) or earliest, w.kind != "step", w.id),
            )
            complete = len(samples) // BLOCK
            if complete:
                blocks[project_id, kind] = samples[(complete - 1) * BLOCK : complete * BLOCK]
        return blocks

    async def add(self, run: ProgressRun) -> None:
        self.state.runs[run.id] = run

    async def save(self, run: ProgressRun, based_on: int) -> None:
        self.state.runs[run.id] = run

    async def move_to_plan(self, org_id: uuid.UUID, run_id: uuid.UUID, plan_id: uuid.UUID | None) -> None:
        self.state.runs[run_id].plan_id = plan_id

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        session_id: uuid.UUID | None = None,
        member_id: uuid.UUID | None = None,
        project_id: uuid.UUID | None = None,
        states: tuple[str, ...] | None = None,
        owner_member_id: uuid.UUID | None = None,
        item_id: uuid.UUID | None = None,
        seen: RunsSeen | None = None,
        moment: Any = None,
    ) -> Page[ProgressRun]:
        found = [
            r
            for r in self.state.runs.values()
            if (session_id is None or r.session_id == session_id)
            and (member_id is None or r.owner_member_id == member_id)
            and (owner_member_id is None or r.owner_member_id == owner_member_id)
            and (project_id is None or r.project_id == project_id)
            and (states is None or r.state.value in states)
            and (item_id is None or r.item_id == item_id)
            and (seen is None or _seen(r, seen))
        ]
        return _page(found, page)

    async def in_flight_ids(self, org_id: uuid.UUID, project_id: uuid.UUID) -> list[uuid.UUID]:
        return sorted(
            run.id
            for run in self.state.runs.values()
            if run.project_id == project_id and run.state.value in ("running", "blocked")
        )

    async def with_open_steps_of(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None
    ) -> list[ProgressRun]:
        open_states = ("pending", "running", "blocked", "unverified")
        return sorted(
            (
                run
                for run in self.state.runs.values()
                if run.state.value in ("running", "blocked")
                and (project_ids is None or run.project_id in project_ids)
                and any(step.state.value in open_states and step.assignee_member_id == member_id for step in run.steps)
            ),
            key=lambda run: run.id,
        )

    async def calibration(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, kind_of_work: str | None
    ) -> list[tuple[int, float, uuid.UUID]]:
        """``calibration_rows`` are the finished runs newest first; the last complete block, as the query reads it."""
        filling = runs_after_the_last_block(len(self.state.calibration_rows))
        return [] if filling is None else self.state.calibration_rows[filling : filling + BLOCK]


def _seen(run: ProgressRun, seen: RunsSeen) -> bool:
    """``RunsSeen`` as the query reads it, before the page is cut."""
    if seen.every or run.project_id in seen.projects:
        return True
    member = seen.member_id
    open_states = ("pending", "running", "blocked", "unverified")
    return (
        run.project_id is None
        and member is not None
        and (
            run.owner_member_id == member
            or (
                seen.responsible
                and any(step.state.value in open_states and step.assignee_member_id == member for step in run.steps)
            )
        )
    )


class Decisions:
    def __init__(self, state: MemoryExecution) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, decision_id: uuid.UUID, *, moment: Any = None) -> Decision | None:
        return self.state.decisions.get(decision_id)

    async def add(self, decision: Decision) -> None:
        self.state.decisions[decision.id] = decision

    async def save(self, decision: Decision, based_on: int) -> None:
        self.state.decisions[decision.id] = decision

    async def waiting_of_run(self, org_id: uuid.UUID, run_id: uuid.UUID, *, moment: Any = None) -> int:
        return sum(1 for d in self.state.decisions.values() if d.run_id == run_id and d.state is DecisionState.OPEN)

    async def many(self, org_id: uuid.UUID, decision_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Decision]:
        return {i: self.state.decisions[i] for i in decision_ids if i in self.state.decisions}

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        run_id: uuid.UUID | None = None,
        addressee_member_id: uuid.UUID | None = None,
        project_id: uuid.UUID | None = None,
        states: tuple[str, ...] | None = None,
        moment: Any = None,
        seen: Any = None,  # every decision: the service's own rule leaves out those its reader may not see
    ) -> Page[Decision]:
        found = [
            d
            for d in self.state.decisions.values()
            if (run_id is None or d.run_id == run_id)
            and (addressee_member_id is None or d.addressee_member_id == addressee_member_id)
            and (project_id is None or d.project_id == project_id)
            and (states is None or d.state.value in states)
        ]
        return _page(found, page)


class Messages:
    def __init__(self, state: MemoryExecution) -> None:
        self.state = state

    async def get(self, org_id: uuid.UUID, message_id: uuid.UUID) -> RunMessage | None:
        return self.state.messages.get(message_id)

    async def add(self, message: RunMessage) -> None:
        self.state.messages[message.id] = message

    async def save(self, message: RunMessage) -> None:
        self.state.messages[message.id] = message

    async def of_run(
        self,
        org_id: uuid.UUID,
        run_id: uuid.UUID,
        page: PageRequest,
        *,
        unacknowledged: bool = False,
        to_lane_id: uuid.UUID | None = None,
        moment: Any = None,
    ) -> Page[RunMessage]:
        found = [
            m
            for m in self.state.messages.values()
            if m.run_id == run_id
            and (not unacknowledged or m.acknowledged_at is None)
            and (to_lane_id is None or m.to_lane_id == to_lane_id)
        ]
        return _page(found, page)


class Statuses:
    def __init__(self, state: MemoryExecution) -> None:
        self.state = state

    async def add(self, block: StatusBlock) -> None:
        self.state.statuses.append(block)

    async def latest(
        self, org_id: uuid.UUID, session_ids: Sequence[uuid.UUID], *, moment: Any = None
    ) -> dict[uuid.UUID, StatusBlock]:
        return {block.session_id: block for block in self.state.statuses if block.session_id in session_ids}

    async def latest_of_projects(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID], *, moment: Any = None
    ) -> dict[uuid.UUID, StatusBlock]:
        return {
            b.project_id: b for b in self.state.statuses if b.project_id is not None and b.project_id in project_ids
        }


class SessionLog:
    def __init__(self, state: MemoryExecution) -> None:
        self.state = state

    async def add(self, line: SessionLogLine) -> None:
        self.state.log_lines.append(line)

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        project_id: uuid.UUID | None = None,
        member_id: uuid.UUID | None = None,
        since: dt.datetime | None = None,
        until: dt.datetime | None = None,
        moment: Any = None,
    ) -> Page[SessionLogLine]:
        found = [
            line
            for line in self.state.log_lines
            if (project_id is None or line.project_id == project_id)
            and (member_id is None or line.member_id == member_id)
            and (since is None or line.at >= since)
            and (until is None or line.at < until)
        ]
        found.sort(key=lambda line: (line.at, line.id), reverse=True)
        return _page(found, page)


class Notices:
    def __init__(self, state: MemoryExecution) -> None:
        self.state = state

    async def add(self, notice: Notice) -> None:
        self.state.notices.append(notice)

    async def take(self, org_id: uuid.UUID, session_id: uuid.UUID, limit: int) -> list[Notice]:
        mine = [notice for notice in self.state.notices if notice.session_id == session_id][:limit]
        self.state.notices = [notice for notice in self.state.notices if notice not in mine]
        return mine

    async def pending(self, org_id: uuid.UUID, session_id: uuid.UUID) -> int:
        return sum(1 for notice in self.state.notices if notice.session_id == session_id)

    def _on_place(self, project_id: uuid.UUID, source_id: uuid.UUID, besides_member: uuid.UUID) -> list[Session]:
        """The rows the SQL selects (its own tests run on PostgreSQL): other members' live sessions on the place."""
        return [
            session
            for session in self.state.sessions.values()
            if session.live
            and session.project_id == project_id
            and session.source_id == source_id
            and session.member_id is not None
            and session.member_id != besides_member
        ]

    async def live_branches(
        self, org_id: uuid.UUID, project_id: uuid.UUID, source_id: uuid.UUID, *, besides_member: uuid.UUID
    ) -> frozenset[str]:
        sessions = self._on_place(project_id, source_id, besides_member)
        return frozenset(session.branch for session in sessions if session.branch is not None)

    async def add_overlaps(
        self,
        org_id: uuid.UUID,
        *,
        project_id: uuid.UUID,
        source_id: uuid.UUID,
        besides_member: uuid.UUID,
        branches: Collection[str] | None,
        facts: Mapping[str, str],
        ref: str,
    ) -> int:
        written = [
            Notice(org_id, uuid.uuid4(), session.id, "claim_overlap", "", session.last_activity_at, ref, dict(facts))
            for session in self._on_place(project_id, source_id, besides_member)
            if branches is None or session.branch is None or session.branch in branches
        ]
        self.state.notices.extend(written)
        return len(written)


class Projects:
    """One project, visible to every member but the ``outsiders``."""

    def __init__(self, project: SessionProject | None) -> None:
        self.project = project
        self.outsiders: set[uuid.UUID] = set()
        self.maintainers: set[uuid.UUID] = set()
        self.leads: set[uuid.UUID] = set()
        """Members who lead the project's owning team (they give an approval by lead)."""
        self.maintainers_in: dict[uuid.UUID, set[uuid.UUID]] = {}
        """Members who maintain one project only, by project."""
        self.viewers: set[uuid.UUID] = set()
        """Members who only view the projects (ADR 0048)."""
        self.viewers_in: dict[uuid.UUID, set[uuid.UUID]] = {}
        """Members who only view one project, by project."""
        self.sources: dict[uuid.UUID, SourceRef] = {}
        self.also_visible: set[uuid.UUID] = set()
        self.members: set[uuid.UUID] = set()
        """Who works in the project, when a read lists them all (a playbook's routing)."""
        self.lease_minutes: dict[uuid.UUID | None, int] = {}
        """Each project's lease time in minutes, when it is not the default 10."""
        self.lease_reads: list[uuid.UUID | None] = []
        """One entry per read of a project's policy for its lease time: the project read."""
        self.named: dict[uuid.UUID, ProjectName] = {}
        """Other projects of the organization, by id, with their key and name; visible as ``also_visible`` says."""
        self.hidden: dict[uuid.UUID, set[uuid.UUID]] = {}
        """Projects one member may not see, by member."""
        self.prefixes: dict[str, uuid.UUID] = {}
        """Path prefixes that split the one project's source between projects (a monorepo, R2.3); with any, nothing
        binds the source whole, so its remote alone resolves to no project, as the portfolio's does."""

    async def resolve(self, principal: Principal, remote_url: str, path: str | None) -> SessionProject | None:
        if self.prefixes and path is None:
            return None
        return self.project

    async def git_source(self, principal: Principal, remote_url: str, paths: Sequence[str]) -> GitSource | None:
        """The one project's source, bound whole or by ``prefixes``; each path's project by the longest prefix that
        covers it, when the caller may see that project."""
        if self.project is None or self.project.source_id is None:
            return None
        visible = await self.visible(principal)
        bindings = self.prefixes or {"": self.project.project_id}
        if not visible & set(bindings.values()):
            return None
        found: dict[str, uuid.UUID] = {}
        for path in paths:
            covering = [prefix for prefix in bindings if not prefix or path == prefix or path.startswith(f"{prefix}/")]
            if covering and bindings[max(covering, key=len)] in visible:
                found[path] = bindings[max(covering, key=len)]
        return GitSource(self.project.source_id, None if self.prefixes else self.project.project_id, found)

    async def lease_time(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> dt.timedelta:
        self.lease_reads.append(project_id)
        return dt.timedelta(minutes=self.lease_minutes.get(project_id, 10))

    async def keys(self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return {project_id: name.key for project_id, name in (await self.project_names(org_id, project_ids)).items()}

    async def project_names(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, ProjectName]:
        """The one project is named Payments unless ``named`` names it; the ``named`` ones by their own names."""
        known = {self.project.project_id: ProjectName(self.project.key, "Payments")} if self.project is not None else {}
        known.update(self.named)
        return {project_id: known[project_id] for project_id in project_ids if project_id in known}

    async def visible(self, principal: Principal) -> frozenset[uuid.UUID]:
        if self.project is None or principal.member_id in self.outsiders:
            return frozenset()
        hidden = self.hidden.get(principal.member_id, set()) if principal.member_id is not None else set()
        return frozenset({self.project.project_id, *self.also_visible} - hidden)

    async def require_contributor(self, principal: Principal, project_id: uuid.UUID) -> None:
        if project_id not in await self.visible(principal):
            raise NotFound("project")

    async def source_refs(self, org_id: uuid.UUID, source_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, SourceRef]:
        return {source: self.sources[source] for source in source_ids if source in self.sources}

    async def first_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        """The first of ``sources`` bound to the project, in the order they were added."""
        return next((ref.id for ref in self.sources.values() if project_id in ref.project_ids), None)

    async def role_of(self, principal: Principal, project_id: uuid.UUID) -> ProjectRole | None:
        if project_id not in await self.visible(principal):
            return None
        if principal.member_id in self.viewers or principal.member_id in self.viewers_in.get(project_id, set()):
            return ProjectRole.VIEWER
        maintains = principal.member_id in self.maintainers or principal.member_id in self.maintainers_in.get(
            project_id, set()
        )
        return ProjectRole.MAINTAINER if maintains else ProjectRole.CONTRIBUTOR

    async def members_with_role(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        role: ProjectRole,
        *,
        among: Collection[uuid.UUID] | None = None,
    ) -> frozenset[uuid.UUID]:
        """Every member but the outsiders works in the one project, viewers only view it; maintainers only those
        named. Without ``among``, the ``members`` of the project."""
        if self.project is None or project_id != self.project.project_id:
            return frozenset()
        allowed = set(self.members if among is None else among) - self.outsiders
        if role is not ProjectRole.VIEWER:
            allowed -= self.viewers
        return frozenset(allowed & self.maintainers if role is ProjectRole.MAINTAINER else allowed)

    async def leads_of(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, among: Collection[uuid.UUID] | None = None
    ) -> frozenset[uuid.UUID]:
        if self.project is None or project_id != self.project.project_id:
            return frozenset()
        return frozenset(self.leads if among is None else self.leads & set(among))


class Identity:
    """Identity as execution sees it; ``history_reads`` records each D51 permission asked."""

    def __init__(self, organization: Organization, now: Callable[[], dt.datetime]) -> None:
        self._organization = organization
        self._now = now
        self.known_agents: dict[tuple[uuid.UUID | None, str, str], Agent] = {}
        self.member_agents: dict[uuid.UUID, list[uuid.UUID]] = {}
        self.agent_reads: list[int] = []
        """One entry per read of members' agents: how many members it asked about."""
        self.names: dict[uuid.UUID, str] = {}
        self.account_names: dict[uuid.UUID, str] = {}
        self.teams: dict[uuid.UUID, set[uuid.UUID]] = {}
        self.team_viewers: dict[uuid.UUID, set[uuid.UUID]] = {}
        self.team_reads: list[list[uuid.UUID]] = []
        """Members of a team who only view it (ADR 0048): in ``teams`` too, never working in it."""
        self.team_titles: dict[uuid.UUID, str] = {}
        self.known_devices: dict[uuid.UUID, Device] = {}
        self.revoked_devices: set[uuid.UUID] = set()
        self.device_reads: list[uuid.UUID] = []
        """Each device read under its shared row lock (a session start's), in order."""
        self.issued: list[TokenSecret] = []
        self.ended_tokens: list[uuid.UUID] = []
        self.history_reads: list[tuple[uuid.UUID, str, tuple[str, ...]]] = []

    async def organization(self, org_id: uuid.UUID) -> Organization:
        return self._organization

    async def device_active(self, org_id: uuid.UUID, device_id: uuid.UUID) -> bool:
        self.device_reads.append(device_id)
        return device_id not in self.revoked_devices

    async def cloud_principal(self, principal: Principal, *, host_kind: str) -> Principal:
        runner = CLOUD_RUNNERS.get(host_kind, ("other", ""))[0]
        found = [
            known
            for known in self.known_devices.values()
            if known.kind is DeviceKind.CLOUD
            and known.member_id == principal.member_id
            and known.runner_platform == runner
        ]
        if found:
            device = found[0]
        else:
            assert principal.member_id is not None
            device, _ = Device.register_cloud(
                org_id=principal.org_id,
                device_id=uuid.uuid4(),
                member_id=principal.member_id,
                host_kind=host_kind,
                now=self._now(),
            )
            self.known_devices[device.id] = device
        return dataclasses.replace(
            principal, trust=TrustLevel.CLOUD_REPORTED, device_id=device.id, device_label=None, agent_id=None
        )

    async def resolve_agent(self, principal: Principal, *, host_kind: str, label: str = "") -> tuple[Agent, bool]:
        key = (principal.member_id, host_kind, label)
        if key in self.known_agents:
            return self.known_agents[key], False
        agent, _ = Agent.register(
            org_id=principal.org_id,
            agent_id=uuid.uuid4(),
            host_kind=host_kind,
            label=label,
            now=self._now(),
            member_id=principal.member_id,
        )
        self.known_agents[key] = agent
        return agent, True

    async def issue_session_token(
        self, principal: Principal, *, session_id: uuid.UUID, device_id: uuid.UUID, agent_id: uuid.UUID | None
    ) -> TokenSecret:
        secret = generate_token(TokenKind.SESSION)
        token = new_token(
            org_id=principal.org_id,
            token_id=uuid.uuid4(),
            secret=secret,
            scopes=principal.scopes - {Scope.ADMIN},
            now=self._now(),
            subject_member_id=principal.member_id,
            device_id=device_id,
            session_id=session_id,
        )
        issued = TokenSecret(token, secret.plaintext)
        self.issued.append(issued)
        return issued

    async def end_session_tokens(self, org_id: uuid.UUID, session_id: uuid.UUID) -> int:
        self.ended_tokens.append(session_id)
        return 1

    async def members(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, MemberSummary]:
        return {
            m: MemberSummary(m, self.names[m], self.names[m].lower(), MemberStatus.ACTIVE)
            for m in member_ids
            if m in self.names
        }

    async def agents(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Agent]:
        return {agent.id: agent for agent in self.known_agents.values() if agent.id in agent_ids}

    async def teams_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> frozenset[uuid.UUID]:
        return frozenset(team for team, members in self._working().items() if member_id in members)

    async def working_members(
        self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, frozenset[uuid.UUID]]:
        self.team_reads.append(sorted(team_ids))
        working = self._working()
        return {team: frozenset(working[team]) for team in team_ids if team in working}

    def _working(self) -> dict[uuid.UUID, set[uuid.UUID]]:
        return {team: members - self.team_viewers.get(team, set()) for team, members in self.teams.items()}

    async def agents_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[uuid.UUID]:
        self.agent_reads.append(1)
        return self.member_agents.get(member_id, [])

    async def agents_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[uuid.UUID]]:
        self.agent_reads.append(len(member_ids))
        return {member: self.member_agents[member] for member in member_ids if self.member_agents.get(member)}

    async def team_names(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return {team: self.team_titles.get(team, "Team") for team in team_ids if team in self.teams}

    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[uuid.UUID]:
        return sorted(self._working().get(team_id, set()))

    async def service_account_names(
        self, org_id: uuid.UUID, account_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, str]:
        return {account: self.account_names[account] for account in account_ids if account in self.account_names}

    async def devices(self, org_id: uuid.UUID, device_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Device]:
        return {i: self.known_devices[i] for i in device_ids if i in self.known_devices}

    async def permit_history_read(
        self,
        principal: Principal,
        *,
        subject_member_id: uuid.UUID,
        operation: str,
        filters: Sequence[str],
        reason_header: str | None,
    ) -> None:
        if principal.org_role not in (OrgRole.ADMIN, OrgRole.AUDITOR):
            raise Forbidden("Another member's history needs an admin or auditor.")
        if not reason_header or len(reason_header.strip()) < 10:
            raise ValidationFailed("Give the reason in X-Baton-Access-Reason.", errors=[("/header", "reason")])
        self.history_reads.append((subject_member_id, operation, tuple(filters)))


class Coordination:
    def __init__(self) -> None:
        self.ended: list[uuid.UUID] = []
        self.renewed: list[tuple[uuid.UUID, str]] = []
        self.worked: list[dict[uuid.UUID, LockCause]] = []
        self.locks: dict[uuid.UUID, list[dict[str, Any]]] = {}
        self.claims: dict[uuid.UUID, list[tuple[uuid.UUID, str]]] = {}
        """Each session's granted claims: ``(claim id, resource kind)``."""
        self.connector_ends: dict[uuid.UUID, dt.datetime] = {}
        """Each session's latest connector claim lease end."""
        self.revocations: list[tuple[uuid.UUID, str, uuid.UUID | None, uuid.UUID | None]] = []
        """Each session end a revocation asked for: ``(session, reason, device, token)``."""
        self.scope_locks: list[list[uuid.UUID]] = []
        """The sessions whose claim scopes each revocation locked first, in the order it named them."""
        self.scope_checks: list[list[uuid.UUID]] = []
        """The sessions whose claim scopes each revocation read again under its session row locks."""
        self.connector_renewals: list[tuple[uuid.UUID, Attribution]] = []
        """Each session whose connector claims a call asked to renew, with the renewal's attribution."""

    async def lock_scopes_of_sessions(self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID]) -> frozenset[str]:
        self.scope_locks.append(list(session_ids))
        return frozenset()

    async def confirm_scopes_of_sessions(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], locked: Collection[str]
    ) -> None:
        self.scope_checks.append(list(session_ids))

    async def end_session(
        self,
        org_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        reason: str,
        attribution: Attribution,
        first_batch: Callable[[dt.datetime], Awaitable[None]] | None = None,
        device_id: uuid.UUID | None = None,
        token_id: uuid.UUID | None = None,
    ) -> tuple[int, int]:
        self.ended.append(session_id)
        if device_id is not None or token_id is not None or reason in ("device_lost", "token_revoked"):
            self.revocations.append((session_id, reason, device_id, token_id))
        self.claims.pop(session_id, None)  # the end releases the session's claims
        if first_batch is not None:
            await first_batch(dt.datetime(2026, 12, 21, 11, 0, tzinfo=dt.UTC))
        return 3, 1

    async def renew_locks_of_session(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        branch: str | None,
        worked: Mapping[uuid.UUID, LockCause],
        activity_items: Mapping[uuid.UUID, uuid.UUID],
    ) -> int:
        """Records what the session asked to renew; one lock per item it works on and one for its branch."""
        if branch is not None:
            self.renewed.append((project_id, branch))
        self.worked.append(dict(worked))
        return len(worked) + (1 if branch is not None else 0)

    async def renew_connector_claims(self, org_id: uuid.UUID, session_id: uuid.UUID, attribution: Attribution) -> int:
        self.connector_renewals.append((session_id, attribution))
        return 0

    async def member_locks(
        self, principal: Principal, member_ids: Collection[uuid.UUID], *, moment: Any = None
    ) -> Mapping[uuid.UUID, Sequence[Mapping[str, Any]]]:
        return {member: self.locks[member] for member in member_ids if member in self.locks}

    async def claim_kinds_of_session(self, principal: Principal, session_id: uuid.UUID) -> frozenset[str]:
        return frozenset(kind for _, kind in self.claims.get(session_id, []))

    async def claim_ids_of_session(self, principal: Principal, session_id: uuid.UUID) -> list[uuid.UUID]:
        return sorted(claim for claim, _ in self.claims.get(session_id, []))

    async def held_claim_ids(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[uuid.UUID]:
        return sorted(claim for claim, _ in self.claims.get(session_id, []))

    async def connector_lease_end(self, org_id: uuid.UUID, session_id: uuid.UUID) -> dt.datetime | None:
        return self.connector_ends.get(session_id)


class Ledger:
    """The ledger's approvals, commits and active time; ``approvals`` records each approval asked, ``evidence`` holds
    each step's results and checks, to which an approval adds its verdict."""

    def __init__(self) -> None:
        self.counted: list[tuple[uuid.UUID, dt.datetime, uuid.UUID | None, uuid.UUID | None, uuid.UUID | None]] = []
        """Each session event counted to active time, in order: its session, its time, and the item, activity and
        step it counted to."""
        self.commits: dict[uuid.UUID, list[str]] = {}
        self.approvals: list[tuple[uuid.UUID, uuid.UUID, tuple[uuid.UUID, ...]]] = []
        self.evidence: dict[uuid.UUID, StepEvidence] = {}
        self.marks: dict[uuid.UUID, list[Mapping[str, Any]]] = {}
        self.now: Callable[[], dt.datetime] | None = None
        self.answered: dict[uuid.UUID, list[Mapping[str, Any]]] = {}
        """Each step's ``Approval`` bodies, oldest first, as ``step_approvals`` answers them."""
        self.approval_reads: list[list[uuid.UUID]] = []

    def approve(self, step_id: uuid.UUID, member_id: uuid.UUID, at: dt.datetime, verdict: str = "approved") -> None:
        found = self.evidence.get(step_id, StepEvidence())
        approval = EvidenceApproval(uuid.uuid4(), verdict, member_id, at)
        self.evidence[step_id] = StepEvidence(
            found.results, found.checks, (approval, *found.approvals), found.uncited_findings
        )

    async def step_evidence(self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None) -> StepEvidence:
        return self.evidence.get(step_id, StepEvidence())

    async def item_evidence(self, org_id: uuid.UUID, item_id: uuid.UUID, project_id: uuid.UUID | None) -> StepEvidence:
        """An item's evidence, held as a step's is, by the item's id."""
        return self.evidence.get(item_id, StepEvidence())

    async def step_marks(
        self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None
    ) -> list[Mapping[str, Any]]:
        return self.marks.get(step_id, [])

    async def step_approvals(
        self, org_id: uuid.UUID, step_ids: Sequence[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[Mapping[str, Any]]]:
        self.approval_reads.append(list(step_ids))
        return {step_id: self.answered.get(step_id, []) for step_id in step_ids}

    async def approve_step(
        self,
        principal: Principal,
        *,
        run: ProgressRun,
        step_id: uuid.UUID,
        evidence: Sequence[uuid.UUID],
        evidence_kind: EvidenceKind = EvidenceKind.CHECK,
        reason: str | None,
        covers_version: int | None,
        acting_session_id: uuid.UUID | None,
        required_checks: Sequence[str] = (),
    ) -> Mapping[str, Any]:
        if acting_session_id is not None and acting_session_id == run.session_id:
            raise Forbidden("The session that produced the work cannot approve it.")
        self.approvals.append((run.id, step_id, tuple(evidence)))
        if principal.member_id is not None and self.now is not None:
            self.approve(step_id, principal.member_id, self.now())
        return {"target_kind": "step", "target": encode("stp", step_id), "verdict": "approved"}

    async def commits_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID, limit: int = 100) -> list[str]:
        return self.commits.get(session_id, [])[:limit]

    async def record_activity(
        self,
        session: Session,
        *,
        at: dt.datetime,
        item_id: uuid.UUID | None = None,
        activity_id: uuid.UUID | None = None,
        step_id: uuid.UUID | None = None,
    ) -> None:
        self.counted.append((session.id, at, item_id, activity_id, step_id))


class Inbox:
    def __init__(self) -> None:
        self.waiting: list[tuple[uuid.UUID | None, uuid.UUID]] = []
        self.answered: list[uuid.UUID] = []
        """Decisions taken or withdrawn, in order (``decision_answered``)."""
        self.told: list[tuple[uuid.UUID, str, str, str]] = []
        self.opened: list[uuid.UUID] = []
        """Steps whose approval requests were opened, in order."""
        self.approvers: dict[uuid.UUID, dict[str, frozenset[uuid.UUID]]] = {}
        """Who may give each role's approvals of a step now (``step_approvers``); a step not named has someone for
        each role."""
        self.withdrawn: list[tuple[uuid.UUID, str]] = []
        self.followed: list[uuid.UUID] = []
        """Steps an approval left waiting, in order (``step_approval_recorded``)."""
        self.reasons: list[tuple[uuid.UUID, str | None, uuid.UUID | None]] = []
        """Each entry's reason and its author, in the order ``told`` holds them."""

    async def decision_waiting(self, decision: Decision, summary: str) -> None:
        self.waiting.append((decision.addressee_member_id, decision.id))

    async def decision_answered(self, decision: Decision) -> None:
        self.answered.append(decision.id)

    async def open_step_approval_requests(self, org_id: uuid.UUID, step_id: uuid.UUID) -> StepApprovalOpening:
        self.opened.append(step_id)
        return StepApprovalOpening()

    async def withdraw_step_approval_requests(self, org_id: uuid.UUID, step_id: uuid.UUID, reason: str) -> int:
        self.withdrawn.append((step_id, reason))
        return 0

    async def step_approval_recorded(self, org_id: uuid.UUID, step_id: uuid.UUID) -> StepApprovalOpening:
        self.followed.append(step_id)
        return StepApprovalOpening()

    async def step_approvers(self, org_id: uuid.UUID, step_id: uuid.UUID) -> Mapping[str, frozenset[uuid.UUID]]:
        return self.approvers.get(step_id, {})

    async def notify(
        self,
        org_id: uuid.UUID,
        *,
        member_ids: Collection[uuid.UUID],
        kind: str,
        ref_type: str,
        ref_id: str,
        summary: str,
        project_id: uuid.UUID | None,
        exclude: uuid.UUID | None = None,
        reason: str | None = None,
        reason_author_member_id: uuid.UUID | None = None,
    ) -> None:
        self.told.extend((member, kind, ref_id, summary) for member in member_ids if member != exclude)
        self.reasons.extend((member, reason, reason_author_member_id) for member in member_ids if member != exclude)


class Knowledge:
    def __init__(self) -> None:
        self.recalls: list[uuid.UUID] = []

    async def briefing_body(
        self,
        principal: Principal,
        session_id: uuid.UUID,
        *,
        reserve: int = 0,
        adopted: Sequence[uuid.UUID] = (),
        adopting: int = 0,
        recall: bool = False,
    ) -> Mapping[str, Any]:
        return {"session": encode("ses", session_id), "text": "baton briefing", "coordinated": True}

    async def recall_bodies(
        self, principal: Principal, *, session_id: uuid.UUID, paths: Sequence[str], kind_of_work: str | None
    ) -> list[Mapping[str, Any]]:
        self.recalls.append(session_id)
        return []


class Items:
    """Work items by human id; ``add`` registers one, in a project when given. ``served`` are the items runs serve
    as every reader may see them (``RunItems``)."""

    def __init__(self) -> None:
        self.by_human: dict[str, uuid.UUID] = {}
        self.projects: dict[uuid.UUID, uuid.UUID | None] = {}
        self.served: dict[uuid.UUID, RunItem] = {}
        self.templates: dict[uuid.UUID, str] = {}
        """The template version each item follows (``template_refs``)."""
        self.plans: dict[str, uuid.UUID] = {}
        self.plan_facts_by_id: dict[uuid.UUID, PlanTakeFacts] = {}
        self.created: list[tuple[str, str, uuid.UUID, str | None]] = []
        """Each item a playbook start created: its type, title, project and plan (``RunWork.create_item``)."""
        self.created_ids: list[str] = []
        self.item_plan: dict[uuid.UUID, uuid.UUID] = {}
        """The plan each item is in, for the items in one (``item_plans``)."""

    def plan(
        self,
        human_id: str,
        plan_id: uuid.UUID | None = None,
        *,
        owner: uuid.UUID | None = None,
        default_accountable: uuid.UUID | None = None,
    ) -> uuid.UUID:
        """A plan new runs may join (``RunWork.admit_run``), with its owner and default accountable
        (``plan_facts``); any other plan is unknown."""
        found = plan_id or uuid.uuid5(uuid.NAMESPACE_URL, f"plan:{human_id}")
        self.plans[human_id] = found
        self.plan_facts_by_id[found] = PlanTakeFacts(
            human_id, owner, open_to_take=False, superseded=False, default_accountable_member_id=default_accountable
        )
        return found

    async def plan_facts(self, org_id: uuid.UUID, plan_id: uuid.UUID) -> PlanTakeFacts | None:
        return self.plan_facts_by_id.get(plan_id)

    async def plan_human_ids(self, org_id: uuid.UUID, plan_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return {i: facts.human_id for i, facts in self.plan_facts_by_id.items() if i in plan_ids}

    async def create_item(
        self, principal: Principal, *, project_id: uuid.UUID, item_type: str, title: str, plan: str | None
    ) -> uuid.UUID:
        human_id = f"RS-ihu5cyodam{len(self.created):02d}"
        self.created.append((item_type, title, project_id, plan))
        self.created_ids.append(human_id)
        return self.add(human_id, project_id)

    async def admit_run(self, principal: Principal, plan: str, project_id: uuid.UUID) -> uuid.UUID:
        if plan not in self.plans:
            raise ValidationFailed("No such plan in this project.", errors=[("/plan", "unknown plan")])
        return self.plans[plan]

    async def run_items(self, principal: Principal, item_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, RunItem]:
        return {item_id: self.served[item_id] for item_id in item_ids if item_id in self.served}

    def add(
        self,
        human_id: str,
        project_id: uuid.UUID | None = None,
        *,
        template: str | None = None,
        plan: uuid.UUID | None = None,
    ) -> uuid.UUID:
        item_id = uuid.uuid5(uuid.NAMESPACE_URL, f"item:{human_id}")
        self.by_human[human_id] = item_id
        self.projects[item_id] = project_id
        if template is not None:
            self.templates[item_id] = template
        if plan is not None:
            self.item_plan[item_id] = plan
        return item_id

    async def item_run_plan(self, principal: Principal, item_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        """Work's rule (``PlanWorkService.item_run_plan``), as far as this fake knows plans: the item's plan unless
        it was superseded."""
        plan_id = self.item_plan.get(item_id)
        facts = self.plan_facts_by_id.get(plan_id) if plan_id is not None else None
        return plan_id if facts is not None and not facts.superseded else None

    async def template_refs(self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return {item_id: self.templates[item_id] for item_id in item_ids if item_id in self.templates}

    async def item_projects(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, uuid.UUID | None]:
        return {item_id: self.projects[item_id] for item_id in item_ids if item_id in self.projects}

    async def item_ids(self, org_id: uuid.UUID, human_ids: Collection[str]) -> Mapping[str, uuid.UUID]:
        return {h: self.by_human[h] for h in human_ids if h in self.by_human}

    async def human_ids(self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return {i: h for h, i in self.by_human.items() if i in item_ids}


PLAYBOOKS = Path(__file__).resolve().parents[5] / "contracts" / "playbooks"
ITEM_TYPES = PLAYBOOKS.parent / "schemas" / "item-types"


class Playbooks:
    """The built-in playbooks of contracts/playbooks, by reference; ``withdrawn`` maps a withdrawn version to the
    version that fixes it."""

    def __init__(self) -> None:
        self.documents: dict[str, dict[str, Any]] = {}
        for path in sorted(PLAYBOOKS.glob("*.v1.json")):
            document = json.loads(path.read_text())
            self.documents[document["ref"]] = document
        self.reads: list[str] = []
        self.withdrawn: dict[str, str] = {}

    def withdraw(self, ref: str, *, fixed_by: str) -> None:
        self.withdrawn[ref] = fixed_by

    async def withdrawn_by(
        self, org_id: uuid.UUID, refs: Collection[str], *, moment: AsOf | None = None
    ) -> Mapping[str, str]:
        assert moment is None, "the in-memory playbooks keep no past; read it on PostgreSQL"
        return {ref: self.withdrawn[ref] for ref in refs if ref in self.withdrawn}

    async def to_start(self, org_id: uuid.UUID, *, namespace: str, name: str, version: int | None) -> Procedure:
        ref = f"{namespace}:playbook/{name}@{version or 1}"
        if ref not in self.documents:
            raise NotFound("playbook")
        return Procedure.of(ref, "ab" * 32, self.documents[ref])

    async def pinned(self, org_id: uuid.UUID, ref: str) -> Procedure:
        self.reads.append(ref)
        return Procedure.of(ref, "ab" * 32, self.documents[ref])

    async def item_template(self, org_id: uuid.UUID, template_ref: str) -> TemplateRequirements:
        """The built-in item type of contracts/schemas/item-types the reference names."""
        name = template_ref.split("/", 1)[1].split("@", 1)[0]
        document = json.loads((ITEM_TYPES / f"{name}.v1.json").read_text())
        return TemplateRequirements(
            checks=tuple(RequiredCheck(c["kind"], c.get("on"), c.get("min", 1)) for c in document["required_checks"]),
            approvals=tuple(RequiredApproval(a["count"], a["role"]) for a in document["required_approvals"]),
            done_when=tuple(document["done_when"]),
        )


class ReplayDays(ReplayCounts):
    """``replay_counts`` in memory: each device's replayed events by the UTC day of the clock's time."""

    def __init__(self, clock: DatabaseClock) -> None:
        self.clock = clock
        self.events: dict[tuple[uuid.UUID, uuid.UUID, dt.date], int] = {}

    async def _day(self, org_id: uuid.UUID, device_id: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID, dt.date]:
        return org_id, device_id, (await self.clock.now()).astimezone(dt.UTC).date()

    async def today(self, org_id: uuid.UUID, device_id: uuid.UUID) -> int:
        return self.events.get(await self._day(org_id, device_id), 0)

    async def add(self, org_id: uuid.UUID, device_id: uuid.UUID, events: int) -> int:
        day = await self._day(org_id, device_id)
        if events >= 1:
            self.events[day] = self.events.get(day, 0) + events
        return self.events.get(day, 0)


class Checkpoints:
    def __init__(self, state: MemoryExecution) -> None:
        self.state = state

    async def add(self, checkpoint: StepCheckpoint) -> None:
        self.state.checkpoints.append(checkpoint)

    async def latest_of_steps(
        self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, StepCheckpoint]:
        latest: dict[uuid.UUID, StepCheckpoint] = {}
        for checkpoint in sorted(self.state.checkpoints, key=lambda c: (c.recorded_at, c.id)):
            if checkpoint.step_id is not None and checkpoint.step_id in step_ids:
                latest[checkpoint.step_id] = checkpoint
        return latest

    async def latest_of_activities(
        self, org_id: uuid.UUID, activity_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, StepCheckpoint]:
        """In the order recorded: the fixed clock gives every checkpoint of a test the same time."""
        latest: dict[uuid.UUID, StepCheckpoint] = {}
        for checkpoint in self.state.checkpoints:
            if checkpoint.activity_id is not None and checkpoint.activity_id in activity_ids:
                latest[checkpoint.activity_id] = checkpoint
        return latest

    async def of_step(
        self, org_id: uuid.UUID, step_id: uuid.UUID, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[StepCheckpoint]:
        before = moment.committed_at if moment is not None else None
        found = sorted(
            (c for c in self.state.checkpoints if c.step_id == step_id and (before is None or c.recorded_at <= before)),
            key=lambda c: (-c.recorded_at.timestamp(), c.id),
        )
        return _page(found, page)


@dataclasses.dataclass
class Addressee:
    member_id: uuid.UUID | None


@dataclasses.dataclass
class OpenTake:
    """A take request the fake inbox holds: the unit, who asked, its decider and its state."""

    id: uuid.UUID
    unit: str
    from_member_id: uuid.UUID
    from_agent_id: uuid.UUID | None
    to: Addressee
    decider: Decider
    take_for: TakeFor
    note: str | None
    project_id: uuid.UUID | None
    state: str = "open"


@dataclasses.dataclass
class Away:
    away: bool
    until: dt.date | None


@dataclasses.dataclass
class PersonFacts:
    availability: Away


class Takes:
    """The take gateway over dicts: the runs' plans, who is away today, the organization's limits and the take
    requests the inbox would hold (R56)."""

    def __init__(self) -> None:
        self.plans: dict[uuid.UUID, PlanTakeFacts] = {}
        self.away: dict[uuid.UUID, dt.date | None] = {}
        self.limits = WorkLimits(take_requests_per_person=5, take_requests_per_agent=2, distribution_units=200)
        self.requests: list[OpenTake] = []
        self.withdrawn: list[tuple[str, str]] = []

    async def plan_facts(self, org_id: uuid.UUID, plan_id: uuid.UUID) -> PlanTakeFacts | None:
        return self.plans.get(plan_id)

    async def availability(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, PersonFacts]:
        return {member: PersonFacts(Away(member in self.away, self.away.get(member))) for member in member_ids}

    async def work_limits(self, org_id: uuid.UUID) -> WorkLimits:
        return self.limits

    async def open_takes(self, org_id: uuid.UUID, unit: str) -> list[OpenTake]:
        return [request for request in self.requests if request.unit == unit and request.state == "open"]

    async def open_takes_of(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, member_id: uuid.UUID, agent_id: uuid.UUID | None
    ) -> list[uuid.UUID]:
        return [
            request.id
            for request in self.requests
            if request.state == "open"
            and request.project_id == project_id
            and (request.from_member_id, request.from_agent_id) == (member_id, agent_id)
        ]

    async def open_take(
        self,
        principal: Principal,
        *,
        unit: str,
        title: str,
        project_id: uuid.UUID | None,
        decider: Decider,
        take_for: TakeFor,
        note: str | None,
    ) -> OpenTake:
        assert principal.member_id is not None
        request = OpenTake(
            uuid.uuid4(),
            unit,
            principal.member_id,
            principal.agent_id,
            Addressee(decider.member_id),
            decider,
            take_for,
            note,
            project_id,
        )
        self.requests.append(request)
        return request

    async def withdraw_takes(self, org_id: uuid.UUID, unit: str, *, reason: str) -> int:
        found = [request for request in self.requests if request.unit == unit and request.state == "open"]
        for request in found:
            request.state = "withdrawn"
        self.withdrawn.append((unit, reason))
        return len(found)

    async def request_bodies(self, org_id: uuid.UUID, requests: Sequence[Any]) -> list[dict[str, Any]]:
        return [
            {
                "id": encode("req", request.id),
                "kind": "take",
                "subject": request.unit,
                "take": {
                    "for": request.take_for.value,
                    "passed_over": [str(p.member_id) for p in request.decider.passed_over],
                },
            }
            for request in requests
        ]
