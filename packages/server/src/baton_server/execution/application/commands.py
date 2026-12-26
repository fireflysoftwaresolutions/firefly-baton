"""Execution's commands and queries on pyfly's CQRS buses, shared by REST, MCP and the hook endpoints (R11.3).

Each message carries the caller's ``principal`` first, as the controller or MCP tool read it from the security
context; each answers the contract's body (a JSON-ready dict of ``execution.application.views``).
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Any

from pyfly.cqrs import Command, Query

from baton_server.execution.application.assignments import AssigneeSpec, RoleChange
from baton_server.execution.application.playbooks import PlaybookStart
from baton_server.execution.application.runs import StepChanges
from baton_server.execution.application.sessions import SessionQuery
from baton_server.execution.domain.sessions import EndReason, LaneOutcome, WorkPlace
from baton_server.execution.domain.work import RunMode, Step
from baton_server.journal.application.api import AsOf
from baton_server.ledger.application.api import EvidenceKind
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal

type Body = dict[str, Any]

# -- sessions ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class GetSession(Query[Body]):
    principal: Principal
    session_id: uuid.UUID
    access_reason: str | None = None
    moment: AsOf | None = None
    """``as_of``: the session as it stood then (ADR 0036)."""


@dataclass(frozen=True)
class ListSessions(Query[Body]):
    principal: Principal
    query: SessionQuery
    page: PageRequest
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class ResolveSession(Query[uuid.UUID]):
    """The session a tool call acts in: the named one when it is the caller's, else the caller's only live session
    in the project and branch (contracts/mcp.md "Sessions")."""

    principal: Principal
    session_id: uuid.UUID | None
    project_id: uuid.UUID | None = None
    branch: str | None = None


@dataclass(frozen=True)
class HeartbeatSession(Command[Body]):
    principal: Principal
    session_id: uuid.UUID
    activity: bool = False
    branch: str | None = None
    turn_started_at: dt.datetime | None = None
    place: WorkPlace | None = None


@dataclass(frozen=True)
class TouchSession(Command[Body]):
    """Every call of a calls-liveness session (MCP connectors) pushes its lease, as a heartbeat with activity."""

    principal: Principal
    session_id: uuid.UUID


@dataclass(frozen=True)
class TakeNotices(Command[list[Body]]):
    """The session's pending notices, each taken once (contracts/mcp.md, "Notices"): every MCP answer of a session
    delivers them as the hook answers do. The session is the caller's, or 404."""

    principal: Principal
    session_id: uuid.UUID


@dataclass(frozen=True)
class EndSession(Command[None]):
    principal: Principal
    session_id: uuid.UUID
    reason: EndReason = EndReason.CLI
    admin_reason: str | None = None
    outcome: str | None = None


@dataclass(frozen=True)
class StartLane(Command[Body]):
    principal: Principal
    session_id: uuid.UUID
    label: str
    agent_type: str | None = None
    host_agent_id: str | None = None
    step_id: uuid.UUID | None = None
    scope_patterns: tuple[str, ...] = ()


@dataclass(frozen=True)
class EndLane(Command[Body]):
    principal: Principal
    session_id: uuid.UUID
    lane_id: uuid.UUID
    outcome: LaneOutcome


@dataclass(frozen=True)
class PostStatusBlock(Command[Body]):
    principal: Principal
    session_id: uuid.UUID
    text: str


@dataclass(frozen=True)
class WriteSessionLogLine(Command[Body]):
    principal: Principal
    project_id: uuid.UUID
    outcome: str
    branch: str | None = None
    commits: tuple[str, ...] = ()
    place: WorkPlace | None = None


@dataclass(frozen=True)
class ListSessionLog(Query[Body]):
    principal: Principal
    page: PageRequest
    project_id: uuid.UUID | None = None
    member_id: uuid.UUID | None = None
    since: dt.datetime | None = None
    until: dt.datetime | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class IdleDirectSessions(Query[frozenset[uuid.UUID]]):
    """Of ``session_ids``, the direct sessions (the person herself) that getPresence's rule leaves out: no claim, no
    run, and nothing written in the last idle_after (D726)."""

    principal: Principal
    session_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True)
class GetPresence(Query[Body]):
    principal: Principal
    project_id: uuid.UUID | None = None
    member_id: uuid.UUID | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class GetBriefing(Query[Body]):
    principal: Principal
    session_id: uuid.UUID


# -- activities ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class StartActivity(Command[Body]):
    principal: Principal
    item: str
    """The work item's human id (``T-…``), as the contract names it."""
    title: str
    session_id: uuid.UUID | None = None
    lane_id: uuid.UUID | None = None
    step_id: uuid.UUID | None = None


@dataclass(frozen=True)
class TransitionActivity(Command[Body]):
    principal: Principal
    activity_id: uuid.UUID
    event: str


@dataclass(frozen=True)
class GetActivity(Query[Body]):
    principal: Principal
    activity_id: uuid.UUID
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class ListActivities(Query[Body]):
    principal: Principal
    page: PageRequest
    item: str | None = None
    session_id: uuid.UUID | None = None
    state: str | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


# -- runs and steps ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class StartRun(Command[Body]):
    principal: Principal
    goal: str
    mode: RunMode = RunMode.AUTO
    kind_of_work: str | None = None
    estimate_minutes: int | None = None
    project_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    steps: tuple[Step, ...] = ()
    plan: str | None = None
    """The plan (``P-…``) a run with no item starts in."""


@dataclass(frozen=True)
class GetRun(Query[Body]):
    principal: Principal
    run_id: uuid.UUID
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class ListRuns(Query[Body]):
    principal: Principal
    page: PageRequest
    project_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    state: str | None = None
    owner_member_id: uuid.UUID | None = None
    step_id: uuid.UUID | None = None
    item: str | None = None
    """The human id of the item whose runs are read; an unknown one reads none."""
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class EndRun(Command[Body]):
    principal: Principal
    run_id: uuid.UUID
    reason: str | None = None
    base_version: int | None = None


@dataclass(frozen=True)
class CarryRun(Command[Body]):
    principal: Principal
    run_id: uuid.UUID
    session_id: uuid.UUID


@dataclass(frozen=True)
class PostRunNote(Command[None]):
    principal: Principal
    run_id: uuid.UUID
    text: str
    next_step: str | None = None


@dataclass(frozen=True)
class AssignStep(Command[Body]):
    """``assignStep``: any RACI role of one step under the assignment rule; answers ``AssignmentResult``.
    ``confirmed_tool``: the host confirmed the MCP call with the person, which counts as theirs only from their own
    chat (``session_is_own_chat``), as ``AssignItem`` (ADR 0044 decision 7)."""

    principal: Principal
    run_id: uuid.UUID
    step_id: uuid.UUID
    change: RoleChange
    base_version: int | None = None
    confirmed_tool: bool = False
    session_is_own_chat: bool = False


@dataclass(frozen=True)
class TakeStep(Command[Body]):
    """``takeStep``: taken at once what the assignment rule allows, or a take request (R56); answers
    ``TakeResult``. ``for_person``: an agent takes for its person instead of itself."""

    principal: Principal
    run_id: uuid.UUID
    step_id: uuid.UUID
    for_person: bool = False
    note: str | None = None
    based_on: int | None = None


@dataclass(frozen=True)
class AddSteps(Command[list[Body]]):
    principal: Principal
    run_id: uuid.UUID
    steps: tuple[Step, ...]


@dataclass(frozen=True)
class UpdateStep(Command[Body]):
    principal: Principal
    run_id: uuid.UUID
    step_id: uuid.UUID
    changes: StepChanges
    base_version: int | None = None
    why: str | None = None


@dataclass(frozen=True)
class TransitionStep(Command[Body]):
    principal: Principal
    run_id: uuid.UUID
    step_id: uuid.UUID
    event: str
    glyph: str | None = None
    text: str | None = None
    results: tuple[uuid.UUID, ...] = ()
    reason: str | None = None
    base_version: int | None = None
    outcome: str | None = None
    parts: tuple[str, ...] = ()


@dataclass(frozen=True)
class ApproveStep(Command[Body]):
    principal: Principal
    run_id: uuid.UUID
    step_id: uuid.UUID
    evidence: tuple[uuid.UUID, ...] = ()
    evidence_kind: EvidenceKind = EvidenceKind.CHECK
    reason: str | None = None
    covers_version: int | None = None
    session_id: uuid.UUID | None = None


@dataclass(frozen=True)
class StartPlaybookRun(Command[Body]):
    """``startPlaybookRun``: answers the ``Run``."""

    principal: Principal
    start: PlaybookStart


@dataclass(frozen=True)
class PostCheckpoint(Command[Body]):
    """``postCheckpoint``: answers the ``StepCheckpoint``."""

    principal: Principal
    run_id: uuid.UUID
    step_id: uuid.UUID
    note: str
    session_id: uuid.UUID | None = None


@dataclass(frozen=True)
class PostActivityCheckpoint(Command[Body]):
    """``postActivityCheckpoint``: answers the ``StepCheckpoint``."""

    principal: Principal
    activity_id: uuid.UUID
    note: str
    session_id: uuid.UUID | None = None


@dataclass(frozen=True)
class ListStepCheckpoints(Query[Body]):
    principal: Principal
    run_id: uuid.UUID
    step_id: uuid.UUID
    page: PageRequest
    moment: AsOf | None = None


@dataclass(frozen=True)
class ResumeStep(Command[Body]):
    """``resumeStep``: answers the ``Step``."""

    principal: Principal
    run_id: uuid.UUID
    step_id: uuid.UUID
    session_id: uuid.UUID
    base_version: int | None = None


@dataclass(frozen=True)
class ReassignStep(Command[Body]):
    """``reassignStep``: answers the ``Step``."""

    principal: Principal
    run_id: uuid.UUID
    step_id: uuid.UUID
    to: AssigneeSpec
    reason: str
    base_version: int | None = None


@dataclass(frozen=True)
class GetCalibration(Query[Body]):
    principal: Principal
    project_id: uuid.UUID | None = None
    kind_of_work: str | None = None


# -- messages ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SendRunMessage(Command[Body]):
    principal: Principal
    run_id: uuid.UUID
    kind: str
    text: str
    to_lane_id: uuid.UUID | None = None
    to_member_id: uuid.UUID | None = None
    in_reply_to: uuid.UUID | None = None


@dataclass(frozen=True)
class AckRunMessage(Command[Body]):
    principal: Principal
    message_id: uuid.UUID


@dataclass(frozen=True)
class ListRunMessages(Query[Body]):
    principal: Principal
    run_id: uuid.UUID
    page: PageRequest
    unacknowledged: bool = False
    to_lane_id: uuid.UUID | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


# -- decisions -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CreateDecision(Command[Body]):
    principal: Principal
    question: str
    options: tuple[tuple[str, str], ...]
    recommended: str
    mode: RunMode | None = None
    run_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    addressee_member_id: uuid.UUID | None = None
    approves_step_ids: tuple[uuid.UUID, ...] = ()
    due_at: dt.datetime | None = None
    initiative_id: uuid.UUID | None = None


@dataclass(frozen=True)
class Decide(Command[Body]):
    principal: Principal
    decision_id: uuid.UUID
    chosen: str
    base_version: int | None = None


@dataclass(frozen=True)
class WithdrawDecision(Command[Body]):
    principal: Principal
    decision_id: uuid.UUID
    reason: str


@dataclass(frozen=True)
class GetDecision(Query[Body]):
    principal: Principal
    decision_id: uuid.UUID
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class ListDecisions(Query[Body]):
    principal: Principal
    page: PageRequest
    project_id: uuid.UUID | None = None
    run_id: uuid.UUID | None = None
    state: str | None = None
    addressee_member_id: uuid.UUID | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""
