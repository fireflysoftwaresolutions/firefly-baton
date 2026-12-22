"""The contract's representations of execution's records (contracts/openapi.yaml): Session, Lane, Activity,
StatusBlock, SessionLogLine, Run, Step, Decision, RunMessage, HeartbeatResult, Presence and Calibration.

Handlers answer these bodies, so REST and MCP give the same structured content (R11.3) and other contexts (the
briefing) list them as they are. Names come from identity in one batch read per kind; ids are TypeIDs at the edge;
free text is ``AuthoredText`` with the frame agents read (``shared.kernel.text.frame``).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pyfly.container import service

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.execution.application.ports import (
    ActivityRepository,
    CoordinationGateway,
    IdentityGateway,
    ItemDirectory,
    LaneRepository,
    ProjectResolver,
    RunRepository,
    SessionRepository,
    SourceRef,
    StatusRepository,
)
from baton_server.execution.domain.calibration import Calibration
from baton_server.execution.domain.sessions import Lane, Session, SessionLogLine, StatusBlock, WorkPlace
from baton_server.execution.domain.work import (
    DONE_OUTCOME,
    Activity,
    Decision,
    Notice,
    ProgressRun,
    RunMessage,
    Step,
    StepCheckpoint,
    StepState,
)
from baton_server.identity.application.api import Agent, Device, MemberSummary
from baton_server.shared.kernel.assignment import Holder
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.text import frame

TEXT_LIMIT = 2000
WEB_CONSOLE = {"id": None, "name": "web console", "kind": "web_console", "platform": None}


def _id(prefix: str, value: uuid.UUID | None) -> str | None:
    return encode(prefix, value) if value is not None else None


def _time(moment: dt.datetime | None) -> str | None:
    return format_time(moment) if moment is not None else None


def seconds(at: dt.datetime, now: dt.datetime) -> dict[str, Any]:
    """The contract's ``Seconds``: a time and the whole seconds left until it from the database's now."""
    return {"at": format_time(at), "seconds_remaining": max(0, int((at - now).total_seconds()))}


@dataclass(slots=True)
class Names:
    """Members, agents, devices and project keys of a batch of records, read once each."""

    members: Mapping[uuid.UUID, MemberSummary] = field(default_factory=dict[uuid.UUID, MemberSummary])
    agents: Mapping[uuid.UUID, Agent] = field(default_factory=dict[uuid.UUID, Agent])
    devices: Mapping[uuid.UUID, Device] = field(default_factory=dict[uuid.UUID, Device])
    projects: Mapping[uuid.UUID, str] = field(default_factory=dict[uuid.UUID, str])
    service_accounts: Mapping[uuid.UUID, str] = field(default_factory=dict[uuid.UUID, str])
    teams: Mapping[uuid.UUID, str] = field(default_factory=dict[uuid.UUID, str])
    sources: Mapping[uuid.UUID, SourceRef] = field(default_factory=dict[uuid.UUID, SourceRef])

    def place(self, place: WorkPlace | None) -> dict[str, Any] | None:
        """``WorkPlace``: the source with its kind and name, and the part as people read it (ADR 0044)."""
        if place is None:
            return None
        source = self.sources.get(place.source_id) if place.source_id is not None else None
        return {
            "source": {"id": encode("src", source.id), "kind": source.kind, "name": source.name}
            if source is not None
            else None,
            "part": {"kind": place.part_kind.value, "label": place.part_label}
            if place.part_kind is not None and place.part_label is not None
            else None,
        }

    def team(self, team_id: uuid.UUID | None) -> dict[str, Any] | None:
        if team_id is None:
            return None
        return {"id": encode("team", team_id), "name": self.teams.get(team_id, "former team")}

    def holder(self, holder: Holder) -> dict[str, Any]:
        """``AssigneeRef``: the person first, also for an agent or a lane (R46.5)."""
        return {
            "kind": holder.kind.value,
            "member": self.member(holder.member_id),
            "team": self.team(holder.team_id),
            "agent": self.agent(holder.agent_id),
            "lane": {"id": encode("lan", holder.lane_id), "label": ""} if holder.lane_id is not None else None,
        }

    def member(self, member_id: uuid.UUID | None) -> dict[str, Any] | None:
        if member_id is None:
            return None
        found = self.members.get(member_id)
        return {
            "id": encode("mbr", member_id),
            "display_name": found.display_name if found is not None else "former member",
            "former": found.former if found is not None else True,
        }

    def agent(self, agent_id: uuid.UUID | None, host_kind: str = "unknown") -> dict[str, Any] | None:
        """``AgentRef`` with the agent's person first, or its integrating system (R46.5, R46.6)."""
        if agent_id is None:
            return None
        found = self.agents.get(agent_id)
        account = found.service_account_id if found is not None else None
        return {
            "id": encode("agt", agent_id),
            "host_kind": found.host_kind if found is not None else host_kind,
            "label": found.label if found is not None else "",
            "member": self.member(found.member_id) if found is not None else None,
            "service_account": (
                {"id": encode("sva", account), "name": self.service_accounts.get(account, "service account")}
                if account is not None
                else None
            ),
        }

    def device(self, device_id: uuid.UUID | None) -> dict[str, Any]:
        if device_id is None:
            return dict(WEB_CONSOLE)
        found = self.devices.get(device_id)
        if found is None:
            return {"id": encode("dev", device_id), "name": "unknown device", "kind": "local", "platform": None}
        return {
            "id": encode("dev", device_id),
            "name": found.name,
            "kind": found.kind.value,
            "platform": found.platform,
        }

    def project(self, project_id: uuid.UUID | None) -> dict[str, Any] | None:
        if project_id is None or project_id not in self.projects:
            return None
        return {"id": encode("prj", project_id), "key": self.projects[project_id]}

    def text(self, text: TextField | None, limit: int = TEXT_LIMIT) -> dict[str, Any]:
        """The contract's ``AuthoredText``."""
        body = text.text if text is not None else ""
        author = self.member(text.author_member_id) if text is not None else None
        name = str(author["display_name"]) if author is not None else "baton"
        return {"text": body, "author": author, "framed": frame(body, name, None, limit) if body else ""}


@dataclass(frozen=True, slots=True)
class StepDetail:
    """What a playbook step's body shows beside the row (R49.3, R49.4, OQ-81, R52.7): the outcomes it may close
    with, what it still needs, the marks of its results, its last checkpoint and the results it recorded."""

    outcomes: tuple[str, ...] = (DONE_OUTCOME,)
    needs: tuple[Mapping[str, str], ...] = ()
    marks: tuple[Mapping[str, Any], ...] = ()
    last_checkpoint: StepCheckpoint | None = None
    results: tuple[uuid.UUID, ...] | None = None


@dataclass(frozen=True, slots=True)
class RunDetail:
    """A playbook run's body beside the row: its item by human id and its steps' details."""

    item: str | None = None
    steps: Mapping[uuid.UUID, StepDetail] = field(default_factory=dict[uuid.UUID, StepDetail])


@dataclass(frozen=True, slots=True)
class SessionExtras:
    """What a Session body shows beside the row: its live lanes, current activity, latest status, live run and
    the claims it holds."""

    lanes: Mapping[uuid.UUID, Sequence[Lane]]
    activities: Mapping[uuid.UUID, Activity]
    statuses: Mapping[uuid.UUID, StatusBlock]
    runs: Mapping[uuid.UUID, ProgressRun]
    claims: Mapping[uuid.UUID, int]
    items: Mapping[uuid.UUID, str]


@service
class Representations:
    def __init__(
        self,
        identity: IdentityGateway,
        projects: ProjectResolver,
        coordination: CoordinationGateway,
        sessions: SessionRepository,
        lanes: LaneRepository,
        activities: ActivityRepository,
        statuses: StatusRepository,
        runs: RunRepository,
        items: ItemDirectory,
    ) -> None:
        self._items = items
        self._identity = identity
        self._projects = projects
        self._coordination = coordination
        self._sessions = sessions
        self._lanes = lanes
        self._activities = activities
        self._statuses = statuses
        self._runs = runs

    async def names(
        self,
        org_id: uuid.UUID,
        *,
        members: Iterable[uuid.UUID | None] = (),
        agents: Iterable[uuid.UUID | None] = (),
        devices: Iterable[uuid.UUID | None] = (),
        projects: Iterable[uuid.UUID | None] = (),
        teams: Iterable[uuid.UUID | None] = (),
        sources: Iterable[uuid.UUID | None] = (),
    ) -> Names:
        def known(values: Iterable[uuid.UUID | None]) -> set[uuid.UUID]:
            return {value for value in values if value is not None}

        wanted_members, wanted_agents = known(members), known(agents)
        wanted_devices, wanted_projects = known(devices), known(projects)
        found_agents = await self._identity.agents(org_id, wanted_agents) if wanted_agents else {}
        wanted_members |= {agent.member_id for agent in found_agents.values() if agent.member_id is not None}
        accounts = {a.service_account_id for a in found_agents.values() if a.service_account_id is not None}
        return Names(
            await self._identity.members(org_id, wanted_members) if wanted_members else {},
            found_agents,
            await self._identity.devices(org_id, wanted_devices) if wanted_devices else {},
            await self._projects.keys(org_id, wanted_projects) if wanted_projects else {},
            await self._identity.service_account_names(org_id, accounts) if accounts else {},
            await self._identity.team_names(org_id, known(teams)) if known(teams) else {},
            await self._projects.source_refs(org_id, known(sources)) if known(sources) else {},
        )

    # -- sessions ----------------------------------------------------------------------------------------------------

    async def sessions(self, org_id: uuid.UUID, sessions: Sequence[Session], now: dt.datetime) -> list[dict[str, Any]]:
        """Session bodies with their lanes, activity, status, run and claims, in 8 reads for the whole batch."""
        if not sessions:
            return []
        ids = [session.id for session in sessions]
        current = await self._activities.current_of_sessions(org_id, ids)
        extras = SessionExtras(
            await self._lanes.live_of_sessions(org_id, ids),
            current,
            await self._statuses.latest(org_id, ids),
            await self._runs.live_of_sessions(org_id, ids),
            await self._sessions.claims_held(org_id, ids),
            await self._items.human_ids(org_id, {activity.item_id for activity in current.values()}),
        )
        names = await self.names(
            org_id,
            members=[m for s in sessions for m in (s.member_id, s.on_behalf_member_id)]
            + [block.text.author_member_id for block in extras.statuses.values()],
            agents=[s.agent_id for s in sessions],
            devices=[s.device_id for s in sessions],
            projects=[s.project_id for s in sessions],
            sources=[s.place.source_id for s in sessions if s.place is not None],
        )
        return [session_body(session, names, extras, now) for session in sessions]

    async def session(self, org_id: uuid.UUID, session: Session, now: dt.datetime) -> dict[str, Any]:
        return (await self.sessions(org_id, [session], now))[0]

    async def session_refs(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, dict[str, Any]]:
        found = await self._sessions.many(org_id, session_ids) if session_ids else {}
        return {session_id: session_ref(session) for session_id, session in found.items()}

    async def lane_refs(self, org_id: uuid.UUID, lane_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
        found = await self._lanes.many(org_id, lane_ids) if lane_ids else {}
        return {lane_id: {"id": encode("lan", lane_id), "label": lane.label} for lane_id, lane in found.items()}

    async def presence(self, principal: Principal, sessions: Sequence[Session], now: dt.datetime) -> dict[str, Any]:
        """``Presence``: per device, its member, its live sessions and the member's work item locks (R27.2)."""
        bodies = await self.sessions(principal.org_id, sessions, now)
        members = sorted({s.member_id for s in sessions if s.member_id is not None})
        locks = await self._coordination.member_locks(principal, members)
        names = await self.names(principal.org_id, members=members, devices=[s.device_id for s in sessions])
        devices: dict[uuid.UUID | None, list[int]] = {}
        for index, session in enumerate(sessions):
            devices.setdefault(session.device_id, []).append(index)
        entries: list[dict[str, Any]] = []
        for device_id, indexes in devices.items():
            member_ids = {sessions[i].member_id for i in indexes}
            member_id = next(iter(member_ids)) if len(member_ids) == 1 else None
            entries.append(
                {
                    "device": names.device(device_id),
                    "member": names.member(member_id),
                    "sessions": [bodies[i] for i in indexes],
                    "locks": [dict(lock) for lock in locks.get(member_id, ())] if member_id is not None else [],
                }
            )
        entries.sort(key=lambda entry: (str(entry["device"]["name"]), str(entry["device"]["id"])))
        return {"devices": entries}

    # -- lanes, activities, status, session log ----------------------------------------------------------------------

    async def activities(self, org_id: uuid.UUID, activities: Sequence[Activity]) -> list[dict[str, Any]]:
        """Activity bodies, their work items named by human id (one read for the batch)."""
        items = await self._items.human_ids(org_id, {activity.item_id for activity in activities})
        return [activity_body(activity, items) for activity in activities]

    async def status_block(self, org_id: uuid.UUID, block: StatusBlock) -> dict[str, Any]:
        names = await self.names(org_id, members=[block.text.author_member_id])
        return status_body(block, names)

    async def places(self, org_id: uuid.UUID, places: Sequence[WorkPlace]) -> list[dict[str, Any]]:
        """``WorkPlace`` bodies, their sources read once for the batch."""
        names = await self.names(org_id, sources=[place.source_id for place in places])
        return [body for body in (names.place(place) for place in places) if body is not None]

    async def log_lines(self, org_id: uuid.UUID, lines: Sequence[SessionLogLine]) -> list[dict[str, Any]]:
        sessions = await self._sessions.many(org_id, {line.session_id for line in lines if line.session_id})
        names = await self.names(
            org_id,
            members=[line.member_id for line in lines],
            agents=[line.agent_id for line in lines],
            devices=[line.device_id for line in lines],
            sources=[line.place.source_id for line in lines if line.place is not None],
        )
        return [
            log_line_body(line, names, sessions.get(line.session_id) if line.session_id else None) for line in lines
        ]

    # -- runs, decisions, messages -----------------------------------------------------------------------------------

    async def runs(
        self,
        org_id: uuid.UUID,
        runs: Sequence[ProgressRun],
        now: dt.datetime,
        *,
        waiting: Mapping[uuid.UUID, int],
        ratio: Mapping[uuid.UUID, float | None],
        details: Mapping[uuid.UUID, RunDetail] | None = None,
    ) -> list[dict[str, Any]]:
        every = [step for run in runs for step in run.steps]
        members, agents, teams = _named_by(every)
        found = details or {}
        notes = [
            detail.last_checkpoint.note.author_member_id
            for run_detail in found.values()
            for detail in run_detail.steps.values()
            if detail.last_checkpoint is not None and detail.last_checkpoint.note is not None
        ]
        names = await self.names(
            org_id,
            members=[run.owner_member_id for run in runs]
            + [run.goal.author_member_id for run in runs]
            + members
            + notes
            + [value.text.author_member_id for run in runs for value in run.inputs if value.text is not None],
            agents=agents,
            teams=teams,
        )
        return [run_body(run, names, now, waiting.get(run.id, 0), ratio.get(run.id), found.get(run.id)) for run in runs]

    async def steps(
        self,
        org_id: uuid.UUID,
        run: ProgressRun,
        steps: Sequence[Step],
        now: dt.datetime,
        details: Mapping[uuid.UUID, StepDetail] | None = None,
    ) -> list[dict[str, Any]]:
        members, agents, teams = _named_by(steps)
        found = details or {}
        notes = [
            detail.last_checkpoint.note.author_member_id
            for detail in found.values()
            if detail.last_checkpoint is not None and detail.last_checkpoint.note is not None
        ]
        names = await self.names(org_id, members=[run.owner_member_id, *members, *notes], agents=agents, teams=teams)
        return [
            step_body(step, names, now, accountable=run.accountable_of(step), detail=found.get(step.id))
            for step in steps
        ]

    async def step_unit(
        self, org_id: uuid.UUID, run: ProgressRun, step: Step, *, plan: str | None, take_requests_open: int
    ) -> dict[str, Any]:
        """A run step as the contract's ``WorkUnit`` (R26.10), as a plan's work shows it: its name and state, its
        roles with the person first on an agent, its kind of work as its capability."""
        members, agents, teams = _named_by([step])
        accountable = run.accountable_of(step)
        names = await self.names(org_id, members=[accountable, *members], agents=agents, teams=teams)
        responsible = step.responsible

        def ordered(holders: frozenset[Holder]) -> list[dict[str, Any]]:
            return [names.holder(holder) for holder in sorted(holders, key=lambda h: (h.kind.value, str(h.id)))]

        step_id = encode("stp", step.id)
        return {
            "unit": f"step:{step_id}",
            "kind": "step",
            "id": step_id,
            "number": step.number,
            "title": step.name,
            "run": encode("run", run.id),
            "project": _id("prj", run.project_id),
            "plan": plan,
            "state": step.state.value,
            "responsible": names.holder(responsible) if responsible is not None else None,
            "accountable": names.member(accountable),
            "consulted": ordered(step.consulted),
            "informed": ordered(step.informed),
            "due_date": None,
            "overdue": False,
            "milestone": None,
            "capability": step.kind_of_work,
            "estimate_minutes": step.estimate_minutes,
            "take_requests_open": take_requests_open,
            "version": step.version,
        }

    async def checkpoints(self, org_id: uuid.UUID, checkpoints: Sequence[StepCheckpoint]) -> list[dict[str, Any]]:
        names = await self.names(org_id, members=[c.note.author_member_id for c in checkpoints if c.note is not None])
        return [checkpoint_body(checkpoint, names) for checkpoint in checkpoints]

    async def decisions(self, org_id: uuid.UUID, decisions: Sequence[Decision]) -> list[dict[str, Any]]:
        names = await self.names(
            org_id,
            members=[
                m
                for d in decisions
                for m in (d.addressee_member_id, d.decided_by_member_id, d.question.author_member_id)
            ],
        )
        return [decision_body(decision, names) for decision in decisions]

    async def messages(self, org_id: uuid.UUID, messages: Sequence[RunMessage]) -> list[dict[str, Any]]:
        sessions = await self._sessions.many(org_id, {m.from_session_id for m in messages if m.from_session_id})
        lanes = await self._lanes.many(org_id, {m.from_lane_id for m in messages if m.from_lane_id})
        names = await self.names(
            org_id,
            members=[m for message in messages for m in (message.from_member_id, message.to_member_id)],
            agents=[s.agent_id for s in sessions.values()],
            devices=[s.device_id for s in sessions.values()],
        )
        return [
            message_body(
                message,
                names,
                sessions.get(message.from_session_id) if message.from_session_id else None,
                lanes.get(message.from_lane_id) if message.from_lane_id else None,
            )
            for message in messages
        ]


# -- the bodies ----------------------------------------------------------------------------------------------------


def session_ref(session: Session) -> dict[str, Any]:
    """The contract's ``SessionRef``, with the surface it runs on (R46.5)."""
    return {
        "id": encode("ses", session.id),
        "surface": session.surface_name(),
        "host_kind": session.host_kind,
        "started_at": format_time(session.started_at),
        "state": session.state.value,
    }


def lane_body(lane: Lane) -> dict[str, Any]:
    return {
        "id": encode("lan", lane.id),
        "label": lane.label,
        "agent_type": lane.agent_type,
        "step": _id("stp", lane.step_id),
        "scope_patterns": list(lane.scope_patterns),
        "started_at": format_time(lane.started_at),
        "ended_at": _time(lane.ended_at),
        "outcome": lane.outcome.value if lane.outcome is not None else None,
    }


def activity_body(activity: Activity, items: Mapping[uuid.UUID, str]) -> dict[str, Any]:
    """An activity whose item is unknown to the work context (deleted) keeps no human id; the contract requires one,
    so such an activity names the item by its TypeID."""
    return {
        "id": encode("act", activity.id),
        "session": encode("ses", activity.session_id),
        "lane": _id("lan", activity.lane_id),
        "item": items.get(activity.item_id) or encode("itm", activity.item_id),
        "step": _id("stp", activity.step_id),
        "title": activity.title,
        "state": activity.state.value,
        "started_at": format_time(activity.started_at),
        "ended_at": _time(activity.ended_at),
        "active_minutes": round(activity.active_ms / 60000, 1),
    }


def status_body(block: StatusBlock, names: Names) -> dict[str, Any]:
    return {
        "id": encode("sts", block.id),
        "session": encode("ses", block.session_id),
        "project": _id("prj", block.project_id),
        "text": names.text(block.text),
        "posted_at": format_time(block.posted_at),
    }


def session_body(session: Session, names: Names, extras: SessionExtras, now: dt.datetime) -> dict[str, Any]:
    run = extras.runs.get(session.id)
    activity = extras.activities.get(session.id)
    status = extras.statuses.get(session.id)
    return {
        "id": encode("ses", session.id),
        "member": names.member(session.member_id),
        "service_account": _id("sva", session.service_account_id),
        "on_behalf_of": names.member(session.on_behalf_member_id),
        "agent": names.agent(session.agent_id, session.host_kind),
        "device": names.device(session.device_id),
        "project": names.project(session.project_id),
        "host_kind": session.host_kind,
        "host_detected": session.host_detected,
        "hooks_state": session.hooks_state,
        "liveness": session.liveness.value,
        "enforcement_cap": session.enforcement_cap,
        "trust": session.trust.value,
        "place": names.place(session.place),
        "branch": session.branch,
        "state": session.state.value,
        "started_at": format_time(session.started_at),
        "last_seen_at": format_time(session.last_seen_at),
        "turn_started_at": _time(session.turn_started_at),
        "lease_end": seconds(session.lease_end, now),
        "ended_at": _time(session.ended_at),
        "end_reason": session.end_reason.value if session.end_reason is not None else None,
        "lanes": [lane_body(lane) for lane in extras.lanes.get(session.id, ())],
        "current_activity": activity_body(activity, extras.items) if activity is not None else None,
        "latest_status": status_body(status, names) if status is not None else None,
        "run": {"id": encode("run", run.id), "headline": run.headline()} if run is not None else None,
        "claims_held": extras.claims.get(session.id, 0),
    }


def notice_body(notice: Notice) -> dict[str, Any]:
    """The contract's ``Notice``."""
    return {
        "id": encode("ntc", notice.id),
        "kind": notice.kind,
        "summary": notice.summary,
        "ref": notice.ref,
        "created_at": format_time(notice.created_at),
    }


def heartbeat_body(session: Session, pending_notices: int, now: dt.datetime) -> dict[str, Any]:
    return {
        "state": session.state.value,
        "lease_end": seconds(session.lease_end, now),
        "pending_notices": pending_notices,
    }


def _sessionless_surface(trust: TrustLevel) -> str | None:
    """A write without a session was made in the console or with the device CLI (R46.5)."""
    return {TrustLevel.CONSOLE: "console", TrustLevel.DEVICE_CLI: "cli"}.get(trust)


def attribution_body(
    names: Names,
    *,
    member_id: uuid.UUID | None,
    session: Session | None,
    lane: Lane | None,
    trust: TrustLevel,
    at: dt.datetime,
) -> dict[str, Any]:
    """The contract's ``Attribution`` of a record a session (or a person) wrote."""
    return {
        "surface": session.surface_name() if session is not None else _sessionless_surface(trust),
        "member": names.member(member_id),
        "agent": names.agent(session.agent_id, session.host_kind) if session is not None else None,
        "device": names.device(session.device_id) if session is not None else None,
        "session": session_ref(session) if session is not None else None,
        "lane": {"id": encode("lan", lane.id), "label": lane.label} if lane is not None else None,
        "service_account": None,
        "on_behalf_of": names.member(session.on_behalf_member_id) if session is not None else None,
        "trust": trust.value,
        "at": format_time(at),
    }


def log_line_body(line: SessionLogLine, names: Names, session: Session | None) -> dict[str, Any]:
    attribution = attribution_body(
        names,
        member_id=line.member_id,
        session=session,
        lane=None,
        trust=TrustLevel.IMPORTED
        if line.imported
        else (session.trust if session is not None else TrustLevel.DEVICE_CLI),
        at=line.at,
    )
    if session is None:
        attribution["agent"] = names.agent(line.agent_id)
        attribution["device"] = names.device(line.device_id) if line.device_id is not None else None
    return {
        "id": encode("sll", line.id),
        "project": encode("prj", line.project_id),
        "session": _id("ses", line.session_id),
        "attribution": attribution,
        "place": names.place(line.place),
        "branch": line.branch,
        "outcome": names.text(line.outcome, 500),
        "commits": list(line.commits),
        "at": format_time(line.at),
        "imported": line.imported,
    }


def _named_by(steps: Sequence[Step]) -> tuple[list[uuid.UUID | None], list[uuid.UUID | None], list[uuid.UUID | None]]:
    """The members, agents and teams a batch of step bodies names: holders of every role and evidence authors."""
    holders = [holder for step in steps for holder in (*step.consulted, *step.informed)]
    members = [step.assignee_member_id for step in steps] + [step.accountable_member_id for step in steps]
    members += [holder.member_id for holder in holders]
    members += [step.evidence.text.author_member_id for step in steps if step.evidence and step.evidence.text]
    agents = [step.assignee_agent_id for step in steps] + [holder.agent_id for holder in holders]
    teams = [step.assignee_team_id for step in steps] + [holder.team_id for holder in holders]
    return members, agents, teams


def checkpoint_body(checkpoint: StepCheckpoint, names: Names) -> dict[str, Any]:
    """The contract's ``StepCheckpoint``: the resume note framed as every text agents read."""
    return {
        "id": encode("scp", checkpoint.id),
        "step": encode("stp", checkpoint.step_id),
        "activity": None,
        "cause": checkpoint.cause.value,
        "note": names.text(checkpoint.note) if checkpoint.note is not None else None,
        "results": [encode("res", result) for result in checkpoint.result_ids],
        "claims": [encode("clm", claim) for claim in checkpoint.claim_ids],
        "session": _id("ses", checkpoint.session_id),
        "recorded_at": format_time(checkpoint.recorded_at),
    }


def _needs(step: Step, detail: StepDetail | None) -> list[dict[str, str]]:
    if detail is not None and step.definition_key is not None:
        return [dict(need) for need in detail.needs]
    return (
        [{"type": "approval", "detail": "an approval is missing"}] if step.needs_approval and not step.approved else []
    )


def step_body(
    step: Step,
    names: Names,
    now: dt.datetime,
    *,
    accountable: uuid.UUID | None,
    detail: StepDetail | None = None,
) -> dict[str, Any]:
    """The contract's ``Step`` with its RACI roles (R28.10, R28.11): the responsible as ``assignee`` with its kind,
    one accountable person, the consulted and the informed in a stable order; a playbook step with its definition,
    outcomes, needs, marks and last checkpoint (``detail``)."""
    responsible = step.responsible
    evidence = step.evidence
    recorded = (
        list(detail.results)
        if detail is not None and detail.results is not None
        else (list(evidence.results) if evidence is not None else [])
    )
    checkpoint = detail.last_checkpoint if detail is not None else None

    def ordered(holders: frozenset[Holder]) -> list[dict[str, Any]]:
        return [names.holder(holder) for holder in sorted(holders, key=lambda h: (h.kind.value, str(h.id)))]

    return {
        "id": encode("stp", step.id),
        "number": step.number,
        "name": step.name,
        "kind_of_work": step.kind_of_work,
        "estimate_minutes": step.estimate_minutes,
        "state": step.state.value,
        "assignee": {
            "kind": responsible.kind.value,
            "team": names.team(step.assignee_team_id),
            "member": names.member(step.assignee_member_id),
            "agent": names.agent(step.assignee_agent_id),
            "lane": _id("lan", step.assignee_lane_id),
        }
        if responsible is not None
        else None,
        "accountable": names.member(accountable),
        "consulted": ordered(step.consulted),
        "informed": ordered(step.informed),
        "scope_patterns": list(step.scope_patterns),
        "depends_on": list(step.depends_on),
        "evidence": {
            "glyph": evidence.glyph,
            "text": names.text(evidence.text),
            "results": [encode("res", result) for result in evidence.results],
        }
        if evidence is not None
        else None,
        "needs_recheck": step.needs_recheck,
        "active_minutes": step.elapsed(now) if step.started_at is not None or step.active_minutes is not None else None,
        "version": step.version,
        "definition_key": step.definition_key,
        "instance": step.instance,
        "performer": step.performer.body() if step.performer is not None else None,
        "outcomes": list(detail.outcomes) if detail is not None else [DONE_OUTCOME],
        "outcome": step.outcome,
        "optional": step.optional,
        "needs": _needs(step, detail),
        "marks": [dict(mark) for mark in detail.marks] if detail is not None else [],
        "last_checkpoint": checkpoint_body(checkpoint, names) if checkpoint is not None else None,
        "approvals": [],
        "results": [encode("res", result) for result in recorded],
    }


def _input_body(run: ProgressRun, names: Names) -> dict[str, Any]:
    """The run's inputs by name: free text as the framed text agents read, every other value as it is."""
    return {value.name: names.text(value.text) if value.text is not None else value.value for value in run.inputs}


def _unassigned(run: ProgressRun) -> list[str]:
    """The playbook steps that name a capability and that nobody holds while they wait to start (R45.2)."""
    return [
        step.definition_key
        for step in run.steps
        if step.definition_key is not None
        and step.performer is not None
        and step.performer.capability is not None
        and step.responsible is None
        and step.state is StepState.PENDING
    ]


def run_body(
    run: ProgressRun,
    names: Names,
    now: dt.datetime,
    waiting: int,
    ratio: float | None,
    detail: RunDetail | None = None,
) -> dict[str, Any]:
    done, counted, skipped, running = run.progress()
    low, high = run.eta(now=now, ratio=ratio) if run.live else (None, None)
    steps = detail.steps if detail is not None else {}
    return {
        "id": encode("run", run.id),
        "session": encode("ses", run.session_id),
        "owner": names.member(run.owner_member_id),
        "project": _id("prj", run.project_id),
        "goal": names.text(run.goal),
        "mode": run.mode.value,
        "kind_of_work": run.kind_of_work,
        "estimate_minutes": run.estimate_minutes,
        "state": run.state.value,
        "steps": [
            step_body(step, names, now, accountable=run.accountable_of(step), detail=steps.get(step.id))
            for step in run.steps
        ],
        "decisions_waiting": waiting,
        "approvals_missing": [encode("stp", step_id) for step_id in run.missing_approvals()],
        "headline": run.headline(),
        "progress": {
            "done": done,
            "counted": counted,
            "skipped": skipped,
            "running": running,
            "active_minutes": run.actual_active_minutes
            if run.actual_active_minutes is not None
            else run.active_minutes(now),
            "eta_low_minutes": low,
            "eta_high_minutes": high,
        },
        "started_at": format_time(run.started_at),
        "ended_at": _time(run.ended_at),
        "version": run.version,
        "playbook": run.playbook_ref,
        "playbook_digest": run.playbook_digest,
        "item": detail.item if detail is not None else None,
        "inputs": _input_body(run, names),
        "unassigned_steps": _unassigned(run),
    }


def decision_body(decision: Decision, names: Names) -> dict[str, Any]:
    return {
        "id": encode("dec", decision.id),
        "run": _id("run", decision.run_id),
        "project": _id("prj", decision.project_id),
        "question": names.text(decision.question, 300),
        "options": [{"letter": letter, "text": text} for letter, text in decision.options],
        "recommended": decision.recommended,
        "mode": decision.mode.value,
        "addressee": names.member(decision.addressee_member_id),
        "state": decision.state.value,
        "chosen": decision.chosen,
        "automatic": decision.automatic,
        "decided_by": names.member(decision.decided_by_member_id),
        "decided_at": _time(decision.decided_at),
        "approves_steps": [encode("stp", step_id) for step_id in decision.approves_step_ids],
        "created_at": format_time(decision.created_at),
        "version": decision.version,
    }


def message_body(message: RunMessage, names: Names, session: Session | None, lane: Lane | None) -> dict[str, Any]:
    return {
        "id": encode("msg", message.id),
        "run": encode("run", message.run_id),
        "kind": message.kind,
        "from": attribution_body(
            names,
            member_id=message.from_member_id,
            session=session,
            lane=lane,
            trust=session.trust if session is not None else TrustLevel.CONSOLE,
            at=message.created_at,
        ),
        "to_lane": _id("lan", message.to_lane_id),
        "to_member": names.member(message.to_member_id),
        "in_reply_to": _id("msg", message.in_reply_to),
        "text": names.text(message.text, 65_536),
        "created_at": format_time(message.created_at),
        "acknowledged_at": _time(message.acknowledged_at),
    }


def calibration_body(
    project_id: uuid.UUID | None, kind_of_work: str | None, calibration: Calibration
) -> dict[str, Any]:
    """``suppressed`` appears only when a figure is hidden (the contract gives it one value)."""
    body: dict[str, Any] = {
        "project": _id("prj", project_id),
        "kind_of_work": kind_of_work,
        "runs_counted": calibration.runs_counted,
        "median_ratio": calibration.median_ratio,
        "suggested_minutes": calibration.suggested_minutes,
    }
    if calibration.suppressed is not None:
        body["suppressed"] = calibration.suppressed
    return body
