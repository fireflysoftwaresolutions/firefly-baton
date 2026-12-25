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
from baton_server.ledger.domain.titles import ResultLabel


@dataclass(frozen=True, slots=True)
class EvidenceResult:
    """A live result a run step recorded: its id, kind and state."""

    id: uuid.UUID
    kind: str
    state: str


@dataclass(frozen=True, slots=True)
class EvidenceCheck:
    """A check on one of the step's results: its kind, whether it passed, and whether someone other than the
    result's producer ran it (D10)."""

    id: uuid.UUID
    kind: str
    result_id: uuid.UUID
    passed: bool
    independent: bool


@dataclass(frozen=True, slots=True)
class EvidenceApproval:
    """An approval or rejection of the step, by its member; of an item, of one of its results (``result_id``)."""

    id: uuid.UUID
    verdict: str
    member_id: uuid.UUID | None
    at: dt.datetime
    result_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class StepEvidence:
    """What the ledger holds for a run step, as its playbook's criteria read it (ADR 0034 decision 4): its live
    results and the checks on them, its approvals newest first, and its findings that have no citation whose latest
    fact check passed, by id in id order."""

    results: tuple[EvidenceResult, ...] = ()
    checks: tuple[EvidenceCheck, ...] = ()
    approvals: tuple[EvidenceApproval, ...] = ()
    uncited_findings: tuple[uuid.UUID, ...] = ()


@dataclass(frozen=True, slots=True)
class CheckView:
    check: Check


@dataclass(frozen=True, slots=True)
class ApprovalView:
    approval: Approval
    target_ref: str
    """The approved record as the API names it: ``res_…``, ``stp_…``, ``P-…`` or ``T-…``."""
    labels: Mapping[uuid.UUID, ResultLabel] = field(default_factory=dict[uuid.UUID, ResultLabel])
    """The inputs ``approval.approver_wrote`` names, as people name them, read when the approval is read."""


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
    imported_checks: tuple[bool, bool] | None = None
    """For an item or plan that imported audit records name: (all hashes checked, all links checked)."""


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
    month: str = ""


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
    month: str = ""
    final_from: dt.datetime | None = None


@dataclass(frozen=True, slots=True)
class ExportView:
    rows: Sequence[Mapping[str, object]] = field(default_factory=list[Mapping[str, object]])


@dataclass(frozen=True, slots=True)
class Contribution:
    """A result someone produced, for the team views (knowledge's ``results_since``), with its kind and its title by
    ``ResultRef.title``'s rule (None when its details name nothing)."""

    id: uuid.UUID
    member_id: uuid.UUID | None
    project_id: uuid.UUID | None
    kind: str | None = None
    title: str | None = None
