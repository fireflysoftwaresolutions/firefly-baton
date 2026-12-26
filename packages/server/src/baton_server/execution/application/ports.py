"""Ports of the execution context.

Repositories (layout.md: the heartbeat as one update of ``SessionRepository``, lanes, activities, runs with their
steps, decisions, messages, status blocks, the session log, notices, client events) are implemented by the
``@repository`` classes of ``execution.adapters.persistence``. The gateways name what execution asks of the other
contexts; ``execution.application.gateways`` implements each one as a ``@component`` over that context's published
interface, and unit tests give in-memory ones.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from baton_server.coordination.application.api import LockCause
from baton_server.execution.domain.calibration import CalibrationSample
from baton_server.execution.domain.procedures import Procedure, TemplateRequirements
from baton_server.execution.domain.sessions import Lane, Session, SessionLogLine, SessionState, StatusBlock
from baton_server.execution.domain.work import Activity, Decision, Notice, ProgressRun, RunMessage, StepCheckpoint
from baton_server.identity.application.api import Agent, Device, MemberSummary, Organization, TokenSecret
from baton_server.inbox.application.api import StepApprovalOpening
from baton_server.inbox.domain.events import Decider, TakeFor
from baton_server.journal.application.api import AsOf
from baton_server.ledger.application.api import EvidenceKind, StepEvidence
from baton_server.shared.kernel.assignment import WorkLimits
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole
from baton_server.shared.kernel.work_units import RunItem

# -- repositories ------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SessionFilter:
    project_id: uuid.UUID | None = None
    member_id: uuid.UUID | None = None
    device_id: uuid.UUID | None = None
    states: tuple[SessionState, ...] = (SessionState.ACTIVE, SessionState.IDLE, SessionState.STALE)
    ended_since: dt.datetime | None = None


class SessionRepository(Protocol):
    async def get(self, org_id: uuid.UUID, session_id: uuid.UUID, *, moment: AsOf | None = None) -> Session | None:
        """The session now, or as it stood at ``moment`` (None when it did not exist then)."""
        ...

    async def locked(self, org_id: uuid.UUID, session_id: uuid.UUID) -> Session | None:
        """The session with its row locked until the unit ends (``FOR UPDATE``): a write that decides on the
        session's state reads the state no other unit can change before it writes."""
        ...

    async def locked_many(self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID]) -> list[Session]:
        """The sessions of ``session_ids`` with their rows locked until the unit ends (``FOR UPDATE``), locked and
        answered in id order, so two units that lock several never wait for each other in a cycle; unknown ids
        are left out (D513)."""
        ...

    async def find_live(
        self, org_id: uuid.UUID, device_id: uuid.UUID | None, host_kind: str, host_session_id: str
    ) -> Session | None:
        """The live session of a host session on a device (unique while live)."""
        ...

    async def add(self, session: Session) -> None: ...
    async def save(self, session: Session) -> None: ...
    async def heartbeat(self, session: Session) -> None:
        """One update of ``last_heartbeat_at``, ``last_activity_at``, ``lease_end`` (never shrinking) and ``state``."""
        ...

    async def list(
        self, org_id: uuid.UUID, session_filter: SessionFilter, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[Session]:
        """Newest first by ``(started_at, id)``; as of ``moment``, the versions valid then."""
        ...

    async def due(self, org_id: uuid.UUID, at: dt.datetime, limit: int) -> list[Session]:
        """Live sessions whose idle, stale or end timer can have run out, whole, in one read, locked ``FOR NO KEY
        UPDATE SKIP LOCKED``."""
        ...

    async def due_organizations(self) -> list[uuid.UUID]:
        """Every organization with a due lease, a stale heartbeat or a stale end (``baton_due_organizations()``)."""
        ...

    async def live_of_device(self, org_id: uuid.UUID, device_id: uuid.UUID) -> list[uuid.UUID]: ...
    async def live_of_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[uuid.UUID]: ...
    async def claims_held(
        self, org_id: uuid.UUID, session_ids: Sequence[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, int]: ...
    async def many(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, Session]:
        """The sessions of ``session_ids``; as of ``moment``, the versions valid then."""
        ...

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
        """The newest ``limit`` live sessions of the project but ``besides_session`` (of ``member_id`` only, when
        given; with ``direct``, only the direct sessions, or only the others), newest start first then by id, and
        how many there are."""
        ...


class LaneRepository(Protocol):
    async def get(self, org_id: uuid.UUID, lane_id: uuid.UUID) -> Lane | None: ...
    async def find_live(self, org_id: uuid.UUID, session_id: uuid.UUID, host_agent_id: str) -> Lane | None: ...
    async def add(self, lane: Lane) -> None: ...
    async def save(self, lane: Lane) -> None: ...
    async def live_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[Lane]: ...
    async def many(
        self, org_id: uuid.UUID, lane_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, Lane]:
        """The lanes of ``lane_ids``; as of ``moment``, the versions valid then."""
        ...

    async def live_of_sessions(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, list[Lane]]: ...


class ActivityRepository(Protocol):
    async def get(self, org_id: uuid.UUID, activity_id: uuid.UUID, *, moment: AsOf | None = None) -> Activity | None:
        """The activity; as of ``moment``, as it stood then, its active time cut at its commit time."""
        ...

    async def add(self, activity: Activity) -> None: ...
    async def save(self, activity: Activity) -> None: ...
    async def open_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[Activity]: ...
    async def many(self, org_id: uuid.UUID, activity_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Activity]: ...
    async def current_of_sessions(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, Activity]:
        """Each session's running or paused activity, the newest when there are several; as of ``moment``, as it
        stood then."""
        ...

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        item_id: uuid.UUID | None = None,
        session_id: uuid.UUID | None = None,
        states: tuple[str, ...] | None = None,
        moment: AsOf | None = None,
    ) -> Page[Activity]: ...


class PlanRuns(Protocol):
    """The runs of a plan in one read, with their steps (work's plans, ADR 0044)."""

    async def runs_of_plan(
        self, org_id: uuid.UUID, plan_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> list[ProgressRun]:
        """Every run of the plan in any state, with its steps, by start time then id; as of ``moment``, the runs
        and steps as they stood then (ADR 0036)."""
        ...


@dataclass(frozen=True, slots=True)
class UnverifiedStep:
    """A step that the session running it left unverified (R52.8): its run, number and name, and when its newest
    checkpoint was recorded (None: it has none)."""

    step_id: uuid.UUID
    run_id: uuid.UUID
    number: int
    name: str
    checkpoint_at: dt.datetime | None


class UnverifiedSteps(Protocol):
    """The unverified steps a member's next session in a project names in its briefing (R52.8)."""

    async def unverified_of(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_id: uuid.UUID, *, limit: int
    ) -> tuple[list[UnverifiedStep], int]:
        """The unverified steps of the project's running, blocked and orphaned runs whose responsible is the member
        or one of the member's agents, newest run first and by number within a run, at most ``limit``, each with its
        newest checkpoint's time, and how many there are: one read (``run_steps_assignee_ix``,
        ``run_steps_agent_ix``, ``run_step_checkpoints_step_ix``)."""
        ...


class SessionStepRuns(Protocol):
    """The runs whose steps a session runs (``run_steps_session_ix``), so its end stops them (ADR 0037)."""

    async def running_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[ProgressRun]:
        """The runs not yet finished with a running step whose session is ``session_id``, with their steps, by id:
        a run that ended with a reason keeps its steps as they were."""
        ...

    async def at_work(self, org_id: uuid.UUID, session_id: uuid.UUID) -> bool:
        """Whether the session runs a step or a running activity, in one read (``run_steps_session_ix``,
        ``activities_session_ix``)."""
        ...


class SessionStepStops(Protocol):
    """What a session's end does to the steps it ran: unverified, each with its checkpoint (R52.8)."""

    async def stop_steps_of_session(
        self, session: Session, *, attribution: Attribution, claim_ids: Sequence[uuid.UUID] = ()
    ) -> None:
        """``claim_ids``: the claims the session held before its end released them."""
        ...


class CheckpointRepository(Protocol):
    """``run_step_checkpoints``: append-only, kept with their runs (R52.7, ADR 0037)."""

    async def add(self, checkpoint: StepCheckpoint) -> None: ...
    async def latest_of_steps(
        self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, StepCheckpoint]:
        """Each step's newest checkpoint (``recorded_at``, then id); steps without one are absent."""
        ...

    async def latest_of_activities(
        self, org_id: uuid.UUID, activity_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, StepCheckpoint]:
        """Each activity's newest checkpoint (``recorded_at``, then id); activities without one are absent."""
        ...

    async def of_step(
        self, org_id: uuid.UUID, step_id: uuid.UUID, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[StepCheckpoint]:
        """The step's checkpoints newest first (``recorded_at`` descending, then id); as of ``moment``, those
        recorded by its journal position (``run_step_checkpoints_step_ix``, ADR 0036)."""
        ...


class ItemRuns(Protocol):
    """The latest run of each of several work items, in one read (a board page's ``BoardCard.steps``)."""

    async def latest_runs_of_items(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, ProgressRun]:
        """Each item's latest run, by start time then id, with its steps; items without a run are absent."""
        ...


class MemberSessions(Protocol):
    """The live sessions of several members in one read (the team view, R31.6)."""

    async def live_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[Session]]:
        """Each member's active, idle and stale sessions, by start time then id; members without one are absent."""
        ...


class RunningSteps(Protocol):
    """The running steps several people and agents are responsible for, in one read (the team view, R31.6)."""

    async def running_steps_of(
        self, org_id: uuid.UUID, *, member_ids: Collection[uuid.UUID], agent_ids: Collection[uuid.UUID]
    ) -> list[tuple[uuid.UUID, uuid.UUID | None, uuid.UUID | None]]:
        """``(step id, assignee member, assignee agent)`` of the running steps whose assignee member or agent is
        among those given, by step id."""
        ...

    async def agents_at_work(
        self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID], project_ids: Collection[uuid.UUID]
    ) -> frozenset[uuid.UUID]:
        """The agents among ``agent_ids`` that ran a session in one of the projects, or are the responsible agent of
        a pending, running, blocked or unverified step of a run in one of them (R46.9, D530)."""
        ...


@dataclass(frozen=True, slots=True)
class PlannedWork:
    """A finished step or run with its estimate (R36.3). ``calibrates``: whether it counts toward the calibration of
    its kind of work, which only done runs and their steps do (R28.9, D534)."""

    kind: str
    id: uuid.UUID
    estimate_minutes: int | None
    kind_of_work: str | None
    step_ids: frozenset[uuid.UUID] = field(default_factory=frozenset[uuid.UUID])
    item_id: uuid.UUID | None = None
    calibrates: bool = True
    closed_at: dt.datetime | None = None
    """A step's first close or a run's end: the month the accounting estimates count it in (C-SN-07)."""
    project_id: uuid.UUID | None = None
    run_started_at: dt.datetime | None = None
    """When its run started (the run's own start for a run), set once: no time of the run's steps precedes it, so the
    accounting read knows whether a row's time may reach before the first month it answers."""


class RunRepository(Protocol):
    async def get(self, org_id: uuid.UUID, run_id: uuid.UUID, *, moment: AsOf | None = None) -> ProgressRun | None:
        """The run with its steps; as of ``moment``, as they stood then."""
        ...

    async def run_projects(
        self, org_id: uuid.UUID, run_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, uuid.UUID | None]:
        """Each run's project (None for a run of no project), in one read without its steps; unknown ids are
        absent."""
        ...

    async def in_flight_ids(self, org_id: uuid.UUID, project_id: uuid.UUID) -> list[uuid.UUID]:
        """The ids of the project's running and blocked runs, by id, in one read without the runs or their steps."""
        ...

    async def live_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> ProgressRun | None: ...
    async def live_of_sessions(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, ProgressRun]: ...
    async def running_of_sessions(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> list[ProgressRun]:
        """The runs not yet finished whose running steps the sessions run, with their steps, by id (R16.24); as of
        ``moment``, those running then, as they stood then."""
        ...

    async def started_by(
        self, org_id: uuid.UUID, run_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, tuple[Attribution, dt.datetime]]:
        """Who started each run and when, as its run.started entry attributes it; absent when it was erased."""
        ...

    async def step_sites(
        self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID | None, str | None, int | None]]:
        """Each step's ``(run_id, project_id, kind_of_work, estimate_minutes)``."""
        ...

    async def run_starts(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, dt.datetime]:
        """Each step's run's ``started_at``; absent for a step no run of the organization holds."""
        ...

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
        """The steps whose first close and the done runs whose end fall in ``[start, end)``, in ``project_ids`` (none
        for an empty collection), each step whatever its run's state; oldest first by that close, a step before a
        run at the same moment, then by id. A step calibrates only when its run is done (D534) and ended before
        ``end``: it is a sample of the month its run ends, when that is later than its first close (C-SN-07)."""
        ...

    async def last_blocks(
        self, org_id: uuid.UUID, kinds: Collection[tuple[uuid.UUID, str]], end: dt.datetime
    ) -> dict[tuple[uuid.UUID, str], list[PlannedWork]]:
        """Per project and kind of work in ``kinds``, its calibration samples (the steps of done runs and the done
        runs of that kind) numbered by when each became a sample, a step at the later of its first close and its
        run's end and a run at its end, a step before a run at the same moment, then by id, in fixed blocks of 20 from
        the kind's first sample in the project: the last block complete before ``end``, absent before the first one
        completes (C-SN-07). A step's ``closed_at`` stays its first close, up to which its time counts. The samples
        are counted in the database, never loaded to be counted."""
        ...

    async def add(self, run: ProgressRun) -> None: ...
    async def save(self, run: ProgressRun, based_on: int) -> None:
        """Write the run and its steps, not its plan; raise ``StaleVersion`` when the run or one of its steps moved
        since ``based_on``, the ``ProgressRun.revision`` the write read."""
        ...

    async def move_to_plan(self, org_id: uuid.UUID, run_id: uuid.UUID, plan_id: uuid.UUID | None) -> None:
        """Write only the run's plan, which moves no version."""
        ...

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
        moment: AsOf | None = None,
    ) -> Page[ProgressRun]:
        """Newest first by ``(started_at, id)``; with ``seen``, only the runs that reader may see, in the query, so
        every page holds only those (``sees_run``); as of ``moment``, the runs then, as they stood."""
        ...

    async def with_open_steps_of(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None
    ) -> list[ProgressRun]:
        """The running and blocked runs, in the projects (every project when None, none for an empty collection),
        with a pending, running, blocked or unverified step whose assignee is the member or one of their agents,
        with their steps, by id: what a removal's step handover reads (D190)."""
        ...

    async def calibration(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, kind_of_work: str | None
    ) -> list[tuple[int, float, uuid.UUID]]:
        """``(estimate_minutes, actual_active_minutes, owner)`` of the last complete block of done runs with both
        values, numbered by their close, newest first; none before the first block completes (OQ-171)."""
        ...


class DecisionRepository(Protocol):
    async def get(self, org_id: uuid.UUID, decision_id: uuid.UUID, *, moment: AsOf | None = None) -> Decision | None:
        """The decision; as of ``moment``, as it stood then."""
        ...

    async def add(self, decision: Decision) -> None: ...
    async def save(self, decision: Decision, based_on: int) -> None: ...
    async def waiting_of_run(self, org_id: uuid.UUID, run_id: uuid.UUID, *, moment: AsOf | None = None) -> int:
        """How many of the run's decisions wait for an answer; as of ``moment``, how many waited then."""
        ...

    async def many(self, org_id: uuid.UUID, decision_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Decision]: ...
    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        run_id: uuid.UUID | None = None,
        addressee_member_id: uuid.UUID | None = None,
        project_id: uuid.UUID | None = None,
        states: tuple[str, ...] | None = None,
        moment: AsOf | None = None,
        seen: DecisionsSeen | None = None,
    ) -> Page[Decision]:
        """Newest first; with ``seen``, the decisions of initiatives are only those it names (``listDecisions``)."""
        ...


@dataclass(frozen=True, slots=True)
class DecisionsSeen:
    """The decisions of initiatives a reader's list holds (``listDecisions``): those of ``initiatives``, one of whose
    member projects the reader reads now, and those of any other initiative addressed to ``member_id``. Decisions of
    runs and projects are listed as they are without it, and the reader's rule decides them."""

    initiatives: frozenset[uuid.UUID] = frozenset()
    member_id: uuid.UUID | None = None


class MessageRepository(Protocol):
    async def get(self, org_id: uuid.UUID, message_id: uuid.UUID) -> RunMessage | None: ...
    async def add(self, message: RunMessage) -> None: ...
    async def save(self, message: RunMessage) -> None: ...
    async def of_run(
        self,
        org_id: uuid.UUID,
        run_id: uuid.UUID,
        page: PageRequest,
        *,
        unacknowledged: bool = False,
        to_lane_id: uuid.UUID | None = None,
        moment: AsOf | None = None,
    ) -> Page[RunMessage]: ...


class StatusRepository(Protocol):
    async def add(self, block: StatusBlock) -> None: ...
    async def latest(
        self, org_id: uuid.UUID, session_ids: Sequence[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, StatusBlock]: ...
    async def latest_of_projects(
        self, org_id: uuid.UUID, project_ids: Sequence[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, StatusBlock]:
        """Each project's newest status block (R27.3); as of ``moment``, the newest posted by then."""
        ...


class SessionLogRepository(Protocol):
    async def add(self, line: SessionLogLine) -> None: ...
    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        project_id: uuid.UUID | None = None,
        member_id: uuid.UUID | None = None,
        since: dt.datetime | None = None,
        until: dt.datetime | None = None,
        moment: AsOf | None = None,
    ) -> Page[SessionLogLine]:
        """Newest first by ``(at, id)``; as of ``moment``, the lines written by then."""
        ...


class NoticeQueue(Protocol):
    async def add(self, notice: Notice) -> None:
        """Store a notice: its ``facts`` when it keeps ids (D812), else its rendered summary."""
        ...

    async def live_branches(
        self, org_id: uuid.UUID, project_id: uuid.UUID, source_id: uuid.UUID, *, besides_member: uuid.UUID
    ) -> frozenset[str]:
        """The branches of the live sessions of members other than ``besides_member`` in the project on the source;
        sessions with no branch left out."""
        ...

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
        """One ``claim_overlap`` notice keeping ``facts`` for every live session of a member other than
        ``besides_member`` in the project on the source, on no branch or on one of ``branches`` (any when None),
        written in the calling unit as one statement; how many."""
        ...

    async def take(self, org_id: uuid.UUID, session_id: uuid.UUID, limit: int) -> list[Notice]:
        """Remove and return the session's pending notices, oldest first (each is delivered once)."""
        ...

    async def pending(self, org_id: uuid.UUID, session_id: uuid.UUID) -> int:
        """How many notices wait for the session (the heartbeat's ``pending_notices``)."""
        ...


class ClientEventLog(Protocol):
    async def seen(
        self, org_id: uuid.UUID, session_id: uuid.UUID, client_seq: int, kind: str, *, replayed: bool = False
    ) -> bool:
        """Record a client sequence, ``replayed`` when an outage replay brought it; False when it was recorded before
        (replays are idempotent), and the row keeps the mark it was first written with."""
        ...

    async def received_before(self, org_id: uuid.UUID, session_id: uuid.UUID, client_seq: int) -> dt.datetime | None:
        """When the session's latest live event with a lower client sequence reached baton (database time), or None:
        a replay's buffered events start at ``client_seq``, so this is the session's last contact before them. Events
        a replay brought are left out: an earlier call of the same replay is no contact (D367)."""
        ...


class ReplayCounts(Protocol):
    """``replay_counts`` (revision 0088): the events each device replayed on a UTC day of database time, so every
    replica counts one device's replays to the same 10,000 a day (contracts/hooks.md, "Replay"). Both methods run in
    the caller's unit; the day is the UTC day of the unit's database time."""

    async def today(self, org_id: uuid.UUID, device_id: uuid.UUID) -> int:
        """The events the device's replays brought today; 0 before its first replay of the day."""
        ...

    async def add(self, org_id: uuid.UUID, device_id: uuid.UUID, events: int) -> int:
        """Count ``events`` more for the device today and answer the day's count after them; 0 events write nothing.
        Two units of one device at once both count: the second waits for the first's row, then adds to it."""
        ...


# -- gateways to other contexts ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SourceRef:
    """A source as a session's place shows it (``WorkPlace.source``)."""

    id: uuid.UUID
    kind: str
    name: str
    project_ids: frozenset[uuid.UUID]


@dataclass(frozen=True, slots=True)
class SessionProject:
    """The project a session works in, resolved from its repository remote and path (R2.2, R2.4) or named by its
    start; ``source_id`` is None for a named project the start gave neither a repository nor a place in."""

    project_id: uuid.UUID
    source_id: uuid.UUID | None
    key: str
    lease_time: dt.timedelta


@dataclass(frozen=True, slots=True)
class GitSource:
    """The git source a repository remote names, whatever its bindings: bound whole or split between projects by path
    prefixes (R2.3). ``project_id`` is the project that binds it whole, None when prefixes split it; ``path_projects``
    gives each asked path a live binding covers, in a project the caller may see, that project (the longest prefix
    wins); a path no such binding covers is absent."""

    source_id: uuid.UUID
    project_id: uuid.UUID | None
    path_projects: Mapping[str, uuid.UUID]


@dataclass(frozen=True, slots=True)
class ProjectName:
    """A project as a refusal names it: its key (``acme/eu-fee-launch``) and its name (``EU fee launch``)."""

    key: str
    name: str


class ProjectResolver(Protocol):
    """What execution needs of the portfolio (``PortfolioApi``)."""

    async def resolve(self, principal: Principal, remote_url: str, path: str | None) -> SessionProject | None:
        """The project the repository is bound to, or None when it is not coordinated."""
        ...

    async def git_source(self, principal: Principal, remote_url: str, paths: Sequence[str]) -> GitSource | None:
        """The git source of a remote with the project of each of ``paths``; None when no source has that remote or
        none of its live bindings names a project the caller may see (not coordinated, R2.4)."""
        ...

    async def lease_time(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> dt.timedelta: ...
    async def keys(self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        """Each project's key (``acme/payments``) for the representations."""
        ...

    async def project_names(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, ProjectName]:
        """Each project's key and name; unknown ids are absent."""
        ...

    async def visible(self, principal: Principal) -> frozenset[uuid.UUID]:
        """Every project the caller may see (team visibility and the token's project limit, C-SN-03)."""
        ...

    async def source_refs(self, org_id: uuid.UUID, source_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, SourceRef]:
        """Sources as a session's place names them: kind, name and the projects their live bindings name."""
        ...

    async def first_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        """The project's first bound source, as ``listBindings`` lists them (bound first); None for a project with no
        source yet."""
        ...

    async def role_of(self, principal: Principal, project_id: uuid.UUID) -> ProjectRole | None:
        """The caller's role on a project it may see; ``None`` when it may not see it."""
        ...

    async def members_with_role(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        role: ProjectRole,
        *,
        among: Collection[uuid.UUID] | None = None,
    ) -> frozenset[uuid.UUID]:
        """The active members, among ``among`` when given, whose role on the project is at least ``role`` (R54.1)."""
        ...

    async def leads_of(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, among: Collection[uuid.UUID] | None = None
    ) -> frozenset[uuid.UUID]:
        """The active members, among ``among`` when given, who lead the project's owning team: who gives an approval
        by lead (D881)."""
        ...

    async def require_contributor(self, principal: Principal, project_id: uuid.UUID) -> None:
        """404 when the caller may not see the project, 403 below contributor, 409 when it is archived."""
        ...


class InitiativeReaders(Protocol):
    """What a decision asked in an initiative needs of the portfolio and identity (AC-135): who may read an
    initiative now, and who may ask in one."""

    async def readable(self, principal: Principal) -> frozenset[uuid.UUID]:
        """The initiatives the caller may read now: those with a member project it may see."""
        ...

    async def require_member(self, principal: Principal, initiative_id: uuid.UUID) -> None:
        """404 when the caller may not see the initiative, as for an unknown one; 403 without a contributor or
        maintainer role in one of its member projects, which a change of its records takes (R22.2)."""
        ...

    async def read_by(self, org_id: uuid.UUID, member_id: uuid.UUID, initiative_id: uuid.UUID) -> bool:
        """Whether a member, an active person, may read the initiative now, by the rule ``readable`` applies to the
        caller; False for any other member (a placeholder, a former member)."""
        ...

    async def views_only(self, principal: Principal, initiative_id: uuid.UUID) -> bool:
        """Whether the caller reads the initiative now as a viewer of every member project it sees: it reads one,
        and holds a contributor or maintainer role in none. False when it reads none of them, or works in one."""
        ...


class IdentityGateway(Protocol):
    """What execution asks of identity (``IdentityApi``)."""

    async def organization(self, org_id: uuid.UUID) -> Organization: ...
    async def resolve_agent(self, principal: Principal, *, host_kind: str, label: str = "") -> tuple[Agent, bool]: ...
    async def cloud_principal(self, principal: Principal, *, host_kind: str) -> Principal:
        """The caller acting from its member's cloud device of ``host_kind``, trust ``cloud_reported`` (R38.8)."""
        ...

    async def device_active(self, org_id: uuid.UUID, device_id: uuid.UUID) -> bool:
        """Whether the device is active, its row held shared until the unit ends (a revocation locks it first)."""
        ...

    async def issue_session_token(
        self, principal: Principal, *, session_id: uuid.UUID, device_id: uuid.UUID, agent_id: uuid.UUID | None
    ) -> TokenSecret: ...
    async def end_session_tokens(self, org_id: uuid.UUID, session_id: uuid.UUID) -> int: ...
    async def members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, MemberSummary]: ...
    async def agents(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Agent]: ...
    async def teams_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> frozenset[uuid.UUID]:
        """The teams a member works in, as a lead or a member (a responsible moves work to their own team, R54.4);
        a team where they only view is left out: a viewer never takes the team's work (ADR 0048)."""
        ...

    async def working_members(
        self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, frozenset[uuid.UUID]]:
        """Each team's leads and members in one read, without its viewers (a responsible's teammates)."""
        ...

    async def team_names(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]: ...

    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[uuid.UUID]: ...

    async def agents_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[uuid.UUID]:
        """The agents working for a member, live sessions or not."""
        ...

    async def agents_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[uuid.UUID]]:
        """The agents working for each member, live sessions or not, in one read (the team view's running steps,
        R31.6); members with none are absent."""
        ...

    async def service_account_names(
        self, org_id: uuid.UUID, account_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, str]:
        """The names of the integrating systems that agents work for (``AgentRef.service_account``, R46.6)."""
        ...

    async def devices(self, org_id: uuid.UUID, device_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Device]: ...
    async def permit_history_read(
        self,
        principal: Principal,
        *,
        subject_member_id: uuid.UUID,
        operation: str,
        filters: Sequence[str],
        reason_header: str | None,
    ) -> None:
        """D51: 403 or 422 ``reason-required`` unless the caller may read another member's older history; the read
        is journaled in its own unit (``access.member_history_read``)."""
        ...


class CoordinationGateway(Protocol):
    """What execution asks of coordination (``CoordinationApi``)."""

    async def lock_scopes_of_sessions(self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID]) -> frozenset[str]:
        """A revocation's first locks: the scopes of every claim the sessions hold, in order, before any session
        row (D513); returns the scopes it locked."""
        ...

    async def confirm_scopes_of_sessions(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], locked: Collection[str]
    ) -> None:
        """Once the revocation holds the session rows: raises a retryable failure when the sessions hold a claim in a
        scope missing from ``locked``, so the retry locks it before the rows (D513). Locks nothing."""
        ...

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
        """P13: with ``device_id`` or ``token_id`` (a revocation), the carried claims too, naming what was revoked."""
        ...

    async def renew_locks_of_session(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        branch: str | None,
        worked: Mapping[uuid.UUID, LockCause],
        activity_items: Mapping[uuid.UUID, uuid.UUID],
    ) -> int:
        """P4 after a heartbeat or call commits: the holder's locks of the items the session works on
        (``LockCause``). Call it outside any unit: coordination chooses the locks in one unit and renews each in a
        unit of its own inside its ``item:`` scope lock. Returns the locks renewed."""
        ...

    async def renew_connector_claims(self, org_id: uuid.UUID, session_id: uuid.UUID, attribution: Attribution) -> int:
        """ADR 0040 after a call of a connector session commits: its connector claims with less than half their
        lease left, each renewed to a full lease from now, journaled with ``attribution``. Call it outside any unit:
        coordination renews them in a unit of its own, inside their scope locks. Returns the claims renewed."""
        ...

    async def member_locks(
        self, principal: Principal, member_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, Sequence[Mapping[str, Any]]]:
        """Each member's live work item locks, as ``Claim`` representations (presence, R27.2); as of ``moment``,
        the locks live then."""
        ...

    async def claim_kinds_of_session(self, principal: Principal, session_id: uuid.UUID) -> frozenset[str]:
        """The resource kinds of the granted claims the session holds (a step's ``no_open_claims``)."""
        ...

    async def claim_ids_of_session(self, principal: Principal, session_id: uuid.UUID) -> list[uuid.UUID]:
        """The ids of the granted claims the session holds, by id (a step's checkpoint)."""
        ...

    async def held_claim_ids(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[uuid.UUID]:
        """The ids of the live claims the session holds, by id, whoever asks: what a checkpoint the system records
        names (a note's, a result's, a claim change's, a session end's)."""
        ...

    async def connector_lease_end(self, org_id: uuid.UUID, session_id: uuid.UUID) -> dt.datetime | None:
        """The latest lease end of the session's live connector claims, or None: a chat session's stale timeout
        counts from it (claims.md P13, ADR 0040)."""
        ...


class LedgerGateway(Protocol):
    """What execution asks of the ledger (``LedgerApi``)."""

    async def approve_step(
        self,
        principal: Principal,
        *,
        run: ProgressRun,
        step_id: uuid.UUID,
        evidence: Sequence[uuid.UUID],
        evidence_kind: EvidenceKind,
        reason: str | None,
        covers_version: int | None,
        acting_session_id: uuid.UUID | None,
        required_checks: Sequence[str] = (),
    ) -> Mapping[str, Any]:
        """Applies the ledger's approval rules (``self-approval``), records the approval; its ``Approval`` body.
        ``evidence`` is checks, or with ``evidence_kind`` result the step's results (D124), and names a check of a
        kind ``required_checks`` lists, when it lists any (R37.10)."""
        ...

    async def commits_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID, limit: int = 100) -> list[str]:
        """The commit SHAs the session's commit results name, oldest first (the session log line, R27.1)."""
        ...

    async def record_activity(
        self,
        session: Session,
        *,
        at: dt.datetime,
        item_id: uuid.UUID | None = None,
        activity_id: uuid.UUID | None = None,
        step_id: uuid.UUID | None = None,
    ) -> None:
        """An event of the session at ``at`` extends its active interval or starts the next one (R36.1), in the
        session's project and this work: the activity, its item and its run step, none when it ran none; a change of
        any of them starts the next interval. The ledger keeps the step only from its run's start, and adds no time
        for an event older than the replay bound."""
        ...

    async def step_evidence(self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None) -> StepEvidence:
        """The step's live results, the checks on them, its approvals and uncited findings (ADR 0034 decision 4)."""
        ...

    async def item_evidence(self, org_id: uuid.UUID, item_id: uuid.UUID, project_id: uuid.UUID | None) -> StepEvidence:
        """The item's live results, the checks on them and each one's approvals, newest first (R41.4)."""
        ...

    async def step_marks(
        self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None
    ) -> list[Mapping[str, Any]]:
        """``Step.marks``: the ``ResultMark`` bodies of the step's results (OQ-81)."""
        ...

    async def step_approvals(
        self, org_id: uuid.UUID, step_ids: Sequence[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[Mapping[str, Any]]]:
        """``Step.approvals``: each step's ``Approval`` bodies, oldest first, in one read for all of them (D94)."""
        ...


class PlaybookRegistry(Protocol):
    """The playbook versions runs pin, from the registry (``RegistryApi``, D114)."""

    async def to_start(self, org_id: uuid.UUID, *, namespace: str, name: str, version: int | None) -> Procedure:
        """The version a new run starts on: the one named (422 ``schema-withdrawn`` once withdrawn), else the newest
        that is not withdrawn; 404 for an unknown playbook."""
        ...

    async def pinned(self, org_id: uuid.UUID, ref: str) -> Procedure:
        """The version a running run is pinned to, withdrawn or not."""
        ...

    async def item_template(self, org_id: uuid.UUID, template_ref: str) -> TemplateRequirements:
        """What the item template version ``template_ref`` requires (its checks, approvals and done-when criteria),
        withdrawn or not: the items that follow it keep it."""
        ...

    async def withdrawn_by(
        self, org_id: uuid.UUID, refs: Collection[str], *, moment: AsOf | None = None
    ) -> Mapping[str, str]:
        """Of these pinned versions, each one withdrawn (as of ``moment``, by then) with the version that fixes it."""
        ...


class ItemDirectory(Protocol):
    """Work items as the contract names them, by human id (``T-…``), and the plans runs belong to, from the work
    context (``WorkApi``)."""

    async def plan_facts(self, org_id: uuid.UUID, plan_id: uuid.UUID) -> PlanTakeFacts | None:
        """The plan's owner, whether it is open to take, and its default accountable; None for an unknown plan."""
        ...

    async def plan_human_ids(self, org_id: uuid.UUID, plan_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        """The ``P-…`` id of each known plan of ``plan_ids``, in one read: the plan a run's body names
        (``Run.plan``)."""
        ...

    async def item_ids(self, org_id: uuid.UUID, human_ids: Collection[str]) -> Mapping[str, uuid.UUID]: ...
    async def human_ids(self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]: ...
    async def item_projects(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, uuid.UUID | None]:
        """Each known item's project; None for an item of an initiative only."""
        ...

    async def template_refs(self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        """The template version each item follows, for the known items that follow one."""
        ...


class ActivityWork(Protocol):
    """What an activity's start does to its work item, in the start's unit (``WorkApi``)."""

    async def start_for_activity(self, principal: Principal, item_id: uuid.UUID, session_id: uuid.UUID) -> None:
        """Start the item the activity works in when it is ready or in the backlog and the starter can take its lock
        (R2.7); leave it as it is otherwise."""
        ...


class RunWork(Protocol):
    """The work a playbook start creates and joins, in the start's unit (``WorkApi``): the item the run serves and
    the plan it starts in."""

    async def create_item(
        self, principal: Principal, *, project_id: uuid.UUID, item_type: str, title: str, plan: str | None
    ) -> uuid.UUID:
        """A new item of ``item_type`` titled ``title`` in the project, in ``plan`` when given, made as
        ``createItem`` makes one: its id."""
        ...

    async def item_run_plan(self, principal: Principal, item_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        """The plan a new run of the project for the existing item ``item_id`` belongs to: the item's own, with no
        right of its managers, unless that plan holds no work, was superseded or holds no run of the project."""
        ...

    async def admit_run(self, principal: Principal, plan: str, project_id: uuid.UUID) -> uuid.UUID:
        """The id of the plan ``plan`` (``P-…``) a new run of the project starts in: its owner, a maintainer or an
        admin adds it (an agent only to its own person's plan, 403 ``person-required``); 422 at ``/plan`` for a plan
        that is unknown or of another scope, holds no work or was superseded."""
        ...


class RunItems(Protocol):
    """The items runs serve as a step's ``WorkUnit`` names them, for those the reader may see (``WorkApi.run_items``,
    R57.15, D580)."""

    async def run_items(self, principal: Principal, item_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, RunItem]:
        """Each item's id, title, due date and whether it is overdue; items the reader may not see are absent."""
        ...


class InboxGateway(Protocol):
    """A guided decision waits in its person's inbox (``InboxApi``, R37.3); a playbook step's approval requests
    are opened and withdrawn there (D115, ADR 0043)."""

    async def decision_waiting(self, decision: Decision, summary: str) -> None: ...

    async def decision_answered(self, decision: Decision) -> None:
        """The decision was taken or withdrawn: its inbox item closes, as nothing about it waits any more."""
        ...

    async def open_step_approval_requests(self, org_id: uuid.UUID, step_id: uuid.UUID) -> StepApprovalOpening:
        """One approval request to each member who may approve the step and has none open; none, and one notice
        to the run's owner, when nobody may (D121)."""
        ...

    async def withdraw_step_approval_requests(self, org_id: uuid.UUID, step_id: uuid.UUID, reason: str) -> int:
        """Withdraw the step's open approval requests with ``reason`` (``step_left_running``, ``step_approved``)."""
        ...

    async def step_approval_recorded(self, org_id: uuid.UUID, step_id: uuid.UUID) -> StepApprovalOpening:
        """After an approval that leaves the step waiting: withdraw the requests whose members can no longer give one
        that counts, then ask who can give a role still missing and has no request, or tell the run's owner that
        nobody can (D859, D861)."""
        ...

    async def step_approvers(self, org_id: uuid.UUID, step_id: uuid.UUID) -> Mapping[str, frozenset[uuid.UUID]]:
        """For each role whose approvals the step still needs, the members who may give them now, as its approval
        requests go to them; an empty set for a role nobody may give now (D121, D848)."""
        ...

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
        """One inbox entry for each person (an assignment, a consulted or informed notice, R54.6, a broken claim);
        ``reason`` is a person's text with its author, kept beside the summary (D258)."""
        ...


class KnowledgeGateway(Protocol):
    """What the session's answers show of knowledge (``KnowledgeApi``): the briefing and recalled lessons."""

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
        """The contract's ``Briefing`` of the session (R29.4); ``reserve``: characters its text leaves free;
        ``adopted``: the claims the session's start adopted, ``adopting``: how many it adopts after the start
        commits (claims.md P16), which the first line names (R35.14); ``recall``: the start marks and journals the
        lessons shown (R29.6), a read of the briefing writes nothing (D628)."""
        ...

    async def recall_bodies(
        self,
        principal: Principal,
        *,
        session_id: uuid.UUID,
        paths: Sequence[str],
        kind_of_work: str | None,
    ) -> list[Mapping[str, Any]]:
        """At most three ``LessonRecall`` bodies for a hook answer, each at most once per session an hour (R29.3)."""
        ...


@dataclass(frozen=True, slots=True)
class PlanTakeFacts:
    """What a take of a run step reads of the plan its run belongs to (work's plans, R56.1, R56.3), and who answers
    for its new steps (ADR 0044 decision 3)."""

    human_id: str
    owner_member_id: uuid.UUID | None
    open_to_take: bool
    superseded: bool
    default_accountable_member_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class RunsSeen:
    """The runs a reader may see, for a list that reads them in its query (``sees_run``, D525, D592): every run
    (``every``, admins and auditors), else the runs of ``projects``, and in no project the runs ``member_id`` owns
    and, with ``responsible``, those they are the responsible person of an open step of, themselves or beside one of
    their agents or lanes (R54.1); a token limited to some projects sees only its member's own."""

    every: bool = False
    projects: frozenset[uuid.UUID] = frozenset()
    member_id: uuid.UUID | None = None
    responsible: bool = True


class Addressed(Protocol):
    @property
    def member_id(self) -> uuid.UUID | None: ...


class TakeRequest(Protocol):
    """The inbox's take request as execution reads it: who asked (a person, or an agent), and its current decider."""

    @property
    def id(self) -> uuid.UUID: ...
    @property
    def from_member_id(self) -> uuid.UUID: ...
    @property
    def from_agent_id(self) -> uuid.UUID | None: ...
    @property
    def to(self) -> Addressed: ...


class Availability(Protocol):
    @property
    def away(self) -> bool: ...
    @property
    def until(self) -> dt.date | None: ...


class PersonAvailability(Protocol):
    """Identity's ``WorkFacts`` as a take reads it: whether the person is away today, and until when."""

    @property
    def availability(self) -> Availability: ...


class TakeGateway(Protocol):
    """What ``takeStep`` reads and opens outside execution (R56): the plan of the step's run (work), the people's
    availability and the organization's take limits (identity), and the step's take requests (inbox, D139)."""

    async def plan_facts(self, org_id: uuid.UUID, plan_id: uuid.UUID) -> PlanTakeFacts | None: ...
    async def availability(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, PersonAvailability]: ...
    async def work_limits(self, org_id: uuid.UUID) -> WorkLimits: ...
    async def open_takes(self, org_id: uuid.UUID, unit: str) -> Sequence[TakeRequest]:
        """The unit's open take requests, oldest first."""
        ...

    async def open_takes_of(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, member_id: uuid.UUID, agent_id: uuid.UUID | None
    ) -> Sequence[uuid.UUID]:
        """The open take requests one requester (a person, or one agent) has in a project (R56.7)."""
        ...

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
    ) -> TakeRequest: ...
    async def withdraw_takes(self, org_id: uuid.UUID, unit: str, *, reason: str) -> int: ...
    async def request_bodies(self, org_id: uuid.UUID, requests: Sequence[TakeRequest]) -> list[dict[str, Any]]:
        """The contract's ``Request`` bodies of these take requests, in their order."""
        ...


@dataclass(frozen=True, slots=True)
class CalibrationQuery:
    org_id: uuid.UUID
    project_id: uuid.UUID | None
    kind_of_work: str | None


def samples_of(rows: Sequence[tuple[int, float, uuid.UUID]]) -> list[CalibrationSample]:
    return [CalibrationSample(estimate, actual, owner) for estimate, actual, owner in rows]


class AgentSessionStarts(Protocol):
    """When an agent's sessions started, for the window of its briefing's notices (ADR 0057 decision 3)."""

    async def previous_start(self, org_id: uuid.UUID, session: Session) -> dt.datetime | None:
        """The start of the newest other session of ``session``'s agent and person that started before it (by start
        time, then id); None for the agent's first session."""
        ...


class RunPlans(Protocol):
    """The plan of each run, for the trace edge of a decision taken in it (ADR 0012 as amended for D1014)."""

    async def run_plans(self, org_id: uuid.UUID, run_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
        """The plan of each of the runs that has one, in one read of the runs alone; the others are absent."""
        ...
