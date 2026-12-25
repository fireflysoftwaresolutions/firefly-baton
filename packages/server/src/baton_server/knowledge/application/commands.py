"""The knowledge context's commands and queries on pyfly's buses, shared by REST, MCP and the hook endpoints.

Each carries the caller first; lessons are named as the API names them (``L-…`` or ``lsn_…``), other ids are
decoded from their TypeIDs. Each answers the contract's body (``bodies.py``).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pyfly.cqrs import Command, Query

from baton_server.journal.application.api import AsOf
from baton_server.knowledge.application.lessons import LessonText
from baton_server.knowledge.domain.lessons import LessonAnchors
from baton_server.knowledge.domain.values import UNSET, Unset
from baton_server.shared.kernel.principal import Principal

type Body = dict[str, Any]


@dataclass(frozen=True)
class CreateLesson(Command[Body]):
    principal: Principal
    scope_kind: str
    title: str
    kind: str
    severity: str
    texts: LessonText
    anchors: LessonAnchors = field(default_factory=LessonAnchors)
    project_id: uuid.UUID | None = None
    initiative_id: uuid.UUID | None = None


@dataclass(frozen=True)
class UpdateLesson(Command[Body]):
    principal: Principal
    lesson: str
    based_on: int | None
    why: str | None = None
    title: str | Unset = UNSET
    severity: str | Unset = UNSET
    status: str | Unset = UNSET
    texts: LessonText = field(default_factory=LessonText)
    prevention_kind: str | Unset = UNSET
    prevention_ref: str | Unset = UNSET
    anchors: LessonAnchors | Unset = UNSET


@dataclass(frozen=True)
class RecurLesson(Command[Body]):
    principal: Principal
    lesson: str
    evidence: str
    session_id: uuid.UUID | None = None


@dataclass(frozen=True)
class SupersedeLesson(Command[Body]):
    principal: Principal
    lesson: str
    by: str
    reason: str


@dataclass(frozen=True)
class RetireLesson(Command[Body]):
    principal: Principal
    lesson: str
    reason: str


@dataclass(frozen=True)
class ConfirmLesson(Command[Body]):
    principal: Principal
    lesson: str
    based_on: int | None = None


@dataclass(frozen=True)
class ConfirmLessons(Command[Body]):
    principal: Principal
    project_id: uuid.UUID
    expected_count: int
    lessons: tuple[str, ...] = ()
    recorded_by: uuid.UUID | None = None
    recorded_trust: str | None = None


@dataclass(frozen=True)
class MergeLessons(Command[Body]):
    principal: Principal
    keep: str
    merge: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class RecallLessons(Command[Body]):
    """A read that marks what it showed once per session and lesson (``x-baton-idempotency: read-only``)."""

    principal: Principal
    session_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    paths: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    kind_of_work: str | None = None
    limit: int | None = None


@dataclass(frozen=True)
class GetLesson(Query[Body]):
    principal: Principal
    lesson: str
    moment: AsOf | None = None
    """Read as of a past moment (``as_of``, ADR 0036); None reads the present."""


@dataclass(frozen=True)
class ListLessons(Query[Body]):
    principal: Principal
    limit: int | None = None
    cursor: str | None = None
    project_id: uuid.UUID | None = None
    status: str | None = None
    scope: str | None = None
    text: str | None = None
    shared: bool | None = None
    recorded_by: uuid.UUID | None = None
    recorded_trust: str | None = None
    moment: AsOf | None = None
    """Read as of a past moment (``as_of``, ADR 0036); None reads the present."""


# -- team views (R31) ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ReportWho(Query[Body | str]):
    """``markdown`` answers the Markdown of a handoff note (R31.5) instead of the body; ``claims_per_session`` lists
    only each session's newest claims (the MCP answer, which stays within 64 KiB), every claim when None;
    ``listed_bytes`` is that answer's ceiling, past which no session's claims are read, and ``measure`` counts a
    session's entry as that answer does (as it is sent, each authored text in its frame), compact JSON when None."""

    principal: Principal
    project_id: uuid.UUID | None = None
    team_id: uuid.UUID | None = None
    markdown: bool = False
    claims_per_session: int | None = None
    listed_bytes: int | None = None
    measure: Callable[[Any], int] | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class ReportStandup(Query[Body | str]):
    principal: Principal
    since: dt.datetime
    project_id: uuid.UUID | None = None
    member_id: uuid.UUID | None = None
    time_zone: str | None = None
    markdown: bool = False
    team_id: uuid.UUID | None = None
    """Only the entries of this team's members."""
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class ReportProject(Query[Body | str]):
    principal: Principal
    days: int
    project_id: uuid.UUID | None = None
    initiative_id: uuid.UUID | None = None
    markdown: bool = False
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class ReportTeam(Query[Body | str]):
    """``reportTeam``: the team view (R31.6)."""

    principal: Principal
    team_id: uuid.UUID
    markdown: bool = False


@dataclass(frozen=True)
class ReportProjectOverview(Query[Body | str]):
    """``reportProjectOverview``: the overview a lead reads (R31.7, R58.9)."""

    principal: Principal
    project_id: uuid.UUID
    markdown: bool = False


@dataclass(frozen=True)
class ReportOverview(Query[Body | str]):
    principal: Principal
    markdown: bool = False
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""
