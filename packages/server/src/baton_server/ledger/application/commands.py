"""The ledger's commands and queries on pyfly's buses, shared by REST, MCP and the hook endpoints (R11.3).

Each carries the caller first; the controller (or the MCP tool) builds it from the request, with ids already
decoded from their TypeIDs and devkit human ids left as written.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, field

from pyfly.cqrs import Command, Query

from baton_server.ledger.application.views import (
    ApprovalView,
    CheckView,
    EdgeView,
    EstimatesView,
    ExportView,
    ResultView,
    TimeView,
    TraceView,
)
from baton_server.ledger.domain.results import HeldClaim, ResultDetails
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal


@dataclass(frozen=True)
class RecordResult(Command[ResultView]):
    principal: Principal
    kind: str
    details: ResultDetails
    project_id: uuid.UUID | None = None
    activity_id: uuid.UUID | None = None
    step_id: uuid.UUID | None = None
    item: str | None = None
    """A work item's human id (``T-…``)."""
    session_id: uuid.UUID | None = None
    claim: HeldClaim | None = None
    supersedes: uuid.UUID | None = None


@dataclass(frozen=True)
class RecordCheck(Command[CheckView]):
    principal: Principal
    result_id: uuid.UUID
    command: str
    outcome: str
    output_sha256: str | None = None
    summary: str | None = None
    session_id: uuid.UUID | None = None


@dataclass(frozen=True)
class ApproveResult(Command[ApprovalView]):
    principal: Principal
    result_id: uuid.UUID
    evidence: tuple[uuid.UUID, ...] = ()
    reason: str | None = None
    covers_version: int | None = None
    session_id: uuid.UUID | None = None


@dataclass(frozen=True)
class RejectResult(Command[ApprovalView]):
    principal: Principal
    result_id: uuid.UUID
    reason: str | None = None
    evidence: tuple[uuid.UUID, ...] = ()
    covers_version: int | None = None
    session_id: uuid.UUID | None = None


@dataclass(frozen=True)
class CreateTraceLink(Command[EdgeView]):
    principal: Principal
    from_ref: str
    relation: str
    to_ref: str
    reason: str | None = None


@dataclass(frozen=True)
class GetResult(Query[ResultView]):
    principal: Principal
    result_id: uuid.UUID


@dataclass(frozen=True)
class ListResults(Query[Page[ResultView]]):
    principal: Principal
    page: PageRequest
    project_id: uuid.UUID | None = None
    item: str | None = None
    activity_id: uuid.UUID | None = None
    kind: str | None = None
    state: str | None = None
    unattributed: bool | None = None
    sha: str | None = None


@dataclass(frozen=True)
class WalkTrace(Query[TraceView]):
    principal: Principal
    node: str
    page: PageRequest
    direction: str = "both"
    hops: int = 1
    relations: tuple[str, ...] = field(default_factory=tuple[str, ...])


@dataclass(frozen=True)
class AccountingTime(Query[TimeView]):
    principal: Principal
    scope: str
    scope_id: str
    """The scope's TypeID, a work item's human id, or ``me`` for the caller (member scope)."""
    group_by: str | None = None
    start: dt.datetime | None = None
    end: dt.datetime | None = None
    tz: str | None = None


@dataclass(frozen=True)
class AccountingEstimates(Query[EstimatesView]):
    principal: Principal
    project_id: uuid.UUID | None = None
    run_id: uuid.UUID | None = None
    kind_of_work: str | None = None
    start: dt.datetime | None = None
    end: dt.datetime | None = None


@dataclass(frozen=True)
class AccountingExport(Query[ExportView]):
    principal: Principal
    scope: str
    scope_id: str
    start: dt.datetime | None = None
    end: dt.datetime | None = None
