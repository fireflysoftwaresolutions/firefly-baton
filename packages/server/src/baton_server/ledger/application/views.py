"""What the ledger's handlers answer: records with what their representation needs, never ORM models."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from baton_server.ledger.application.ports import NodeFacts, TraceEdge
from baton_server.ledger.domain.accounting import Figure, Group, ScopeKind
from baton_server.ledger.domain.approvals import Approval
from baton_server.ledger.domain.checks import Check
from baton_server.ledger.domain.findings import Finding
from baton_server.ledger.domain.marks import Mark
from baton_server.ledger.domain.refs import NodeRef
from baton_server.ledger.domain.results import Result


@dataclass(frozen=True, slots=True)
class CheckView:
    check: Check


@dataclass(frozen=True, slots=True)
class ApprovalView:
    approval: Approval
    target_ref: str
    """The approved record as the API names it: ``res_…``, ``stp_…``, ``P-…`` or ``T-…``."""


@dataclass(frozen=True, slots=True)
class ResultView:
    result: Result
    checks: Sequence[Check] = ()
    approvals: Sequence[ApprovalView] = ()
    item_human_id: str | None = None
    marks: Sequence[Mark] = ()
    """Computed when read (R44.4, R44.5): never stored."""


@dataclass(frozen=True, slots=True)
class FindingView:
    result: ResultView
    finding: Finding
    used_by: Sequence[uuid.UUID] = ()
    """Results derived from it (reports, decks, deliverables), sorted by id."""


@dataclass(frozen=True, slots=True)
class NodeView:
    ref: NodeRef
    label: str
    state: str | None = None
    facts: NodeFacts | None = None
    unattributed: bool = False
    restricted: bool = False


@dataclass(frozen=True, slots=True)
class EdgeView:
    edge: TraceEdge
    depth: int = 1


@dataclass(frozen=True, slots=True)
class TraceView:
    start: NodeView
    nodes: Sequence[NodeView]
    edges: Sequence[EdgeView]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class TimeView:
    scope: ScopeKind
    scope_id: str
    start: dt.datetime
    end: dt.datetime
    total: Figure
    groups: Sequence[Group] = ()


@dataclass(frozen=True, slots=True)
class EstimateRow:
    ref: str
    kind_of_work: str | None
    estimate_minutes: int | None
    actual_minutes: float | None
    ratio: float | None
    suppressed: str | None = None


@dataclass(frozen=True, slots=True)
class EstimatesView:
    scope: str
    rows: Sequence[EstimateRow]


@dataclass(frozen=True, slots=True)
class ExportView:
    rows: Sequence[Mapping[str, object]] = field(default_factory=list[Mapping[str, object]])


@dataclass(frozen=True, slots=True)
class Contribution:
    """A result someone produced, for the team views (knowledge's ``results_since``)."""

    id: uuid.UUID
    member_id: uuid.UUID | None
    project_id: uuid.UUID | None
