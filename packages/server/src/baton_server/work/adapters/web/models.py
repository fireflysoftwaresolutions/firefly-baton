"""Request bodies of the work context's operations, as contracts/openapi.yaml defines them (unknown fields refused)."""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel, StringConstraints

ID = r"[0-9a-hjkmnp-tv-z]{26}$"
ProjectId = Annotated[str, StringConstraints(pattern=rf"^prj_{ID}")]
InitiativeId = Annotated[str, StringConstraints(pattern=rf"^ini_{ID}")]
MemberId = Annotated[str, StringConstraints(pattern=rf"^mbr_{ID}")]
TeamId = Annotated[str, StringConstraints(pattern=rf"^team_{ID}")]
AgentId = Annotated[str, StringConstraints(pattern=rf"^agt_{ID}")]
SessionId = Annotated[str, StringConstraints(pattern=rf"^ses_{ID}")]
ResultId = Annotated[str, StringConstraints(pattern=rf"^res_{ID}")]
ItemHumanId = Annotated[str, StringConstraints(pattern=r"^[A-Z]{1,3}-[0-9a-z]{11,13}$")]
TemplateRef = Annotated[str, StringConstraints(pattern=r"^(baton|org):item-type/[a-z][a-z0-9-]{0,39}@[1-9][0-9]{0,8}$")]
PlanHumanId = Annotated[str, StringConstraints(pattern=r"^P-[0-9a-z]{11,13}$")]
MilestoneId = Annotated[str, StringConstraints(pattern=rf"^mst_{ID}")]
LaneId = Annotated[str, StringConstraints(pattern=rf"^lan_{ID}")]
Capability = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
HolderId = Annotated[str, StringConstraints(pattern=rf"^(mbr|team|agt)_{ID}")]
RoleReason = Annotated[str, StringConstraints(min_length=1, max_length=500)]
ItemTypeName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,39}$")]
Reason = Annotated[str, StringConstraints(max_length=2_000)]
ScopeReason = Annotated[str, StringConstraints(min_length=10, max_length=2_000)]
Label = Annotated[str, StringConstraints(min_length=1, max_length=50)]
Section = Annotated[str, StringConstraints(max_length=20_000)]
SectionName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
MAX_SECTIONS = 12
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Event = Literal[
    "refine", "defer", "start", "release", "block", "unblock", "submit", "request_changes", "done", "cancel", "reopen"
]


class ItemDescription(RootModel[Annotated[dict[SectionName, Section | None], Field(max_length=MAX_SECTIONS)]]):
    """Sections by name: any name of the key pattern, at most 12; the item's template version decides which names
    it has, and the service answers 422 naming one it does not define."""

    def sections(self) -> dict[str, str]:
        return {name: text for name, text in self.root.items() if text is not None}


class CriterionWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, StringConstraints(min_length=1, max_length=1_000)]
    checked: bool = False


class ItemLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["branch", "pull_request", "url", "plan", "requirement", "item", "result"]
    ref: Annotated[str, StringConstraints(min_length=1, max_length=600)]


class WorkItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: ItemTypeName
    title: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    project: ProjectId | None = None
    initiative: InitiativeId | None = None
    state: Literal["backlog", "ready"] | None = None
    bucket: Literal["now", "next", "later"] | None = None
    priority: Literal["high", "normal", "low"] | None = None
    assignee_member: MemberId | None = None
    assignee_team: TeamId | None = None
    assignee_agent: AgentId | None = None
    due_date: dt.date | None = None
    description: ItemDescription | None = None
    criteria: list[CriterionWrite] | None = None
    estimate_minutes: Annotated[int, Field(ge=1, le=100_000)] | None = None
    parent: ItemHumanId | None = None
    labels: list[Label] | None = None
    external_refs: list[str] | None = None
    links: list[ItemLink] | None = None
    reason: Reason | None = None
    template: TemplateRef | None = None
    fields: dict[str, Any] | None = None
    plan: PlanHumanId | None = None
    milestone: MilestoneId | None = None
    accountable: MemberId | None = None
    capability: Capability | None = None


class WorkItemUpdate(BaseModel):
    """Absent fields stay; ``null`` clears the nullable ones."""

    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = None
    bucket: Literal["now", "next", "later"] | None = None
    priority: Literal["high", "normal", "low"] | None = None
    assignee_member: MemberId | None = None
    assignee_team: TeamId | None = None
    assignee_agent: AgentId | None = None
    due_date: dt.date | None = None
    description: ItemDescription | None = None
    criteria: list[CriterionWrite] | None = None
    estimate_minutes: Annotated[int, Field(ge=1, le=100_000)] | None = None
    parent: ItemHumanId | None = None
    initiative: InitiativeId | None = None
    labels: list[Label] | None = None
    external_refs: list[str] | None = None
    links: list[ItemLink] | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None
    reason: Reason | None = None
    fields: dict[str, Any] | None = None
    milestone: MilestoneId | None = None
    capability: Capability | None = None


class ItemTransition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event: Event
    reason: Reason | None = None
    branch: Annotated[str, StringConstraints(min_length=1, max_length=255)] | None = None
    session: SessionId | None = None
    evidence: list[ResultId] | None = None
    unchecked_ok: list[Annotated[int, Field(ge=0)]] | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None


class ItemDelegate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to: HolderId
    reason: ScopeReason
    base_version: Annotated[int, Field(ge=1)] | None = None


class AssigneeWrite(BaseModel):
    """Exactly one holder (``AssigneeWrite``); a lane names a step's responsible only."""

    model_config = ConfigDict(extra="forbid")

    member: MemberId | None = None
    team: TeamId | None = None
    agent: AgentId | None = None
    lane: LaneId | None = None


class AssignmentChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    responsible: AssigneeWrite | None = None
    accountable: str | None = None
    """One person's id; the controller refuses any other with "The accountable is one person." (R54.2)."""
    consulted_add: Annotated[list[AssigneeWrite], Field(max_length=20)] | None = None
    consulted_remove: Annotated[list[AssigneeWrite], Field(max_length=20)] | None = None
    informed_add: Annotated[list[AssigneeWrite], Field(max_length=50)] | None = None
    informed_remove: Annotated[list[AssigneeWrite], Field(max_length=50)] | None = None
    reason: RoleReason | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None


class TakeRequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    for_: Literal["self", "person"] | None = Field(default=None, alias="for")
    note: Annotated[str, StringConstraints(min_length=1, max_length=500)] | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None


class DependencyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    blocker: ItemHumanId


class CommentWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, StringConstraints(min_length=1, max_length=10_000)]
    base_version: Annotated[int, Field(ge=1)] | None = None


class LabelCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Label
    color: Annotated[str, StringConstraints(pattern=r"^#[0-9a-f]{6}$")] | None = None


class ReconcileApply(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: ScopeReason
    fix_locks: bool = False
    close_merged: bool = False


class MergeReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: ProjectId
    branch: Annotated[str, StringConstraints(min_length=1, max_length=255)]
    into: Annotated[str, StringConstraints(min_length=1, max_length=255)]
    merge_commit: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}([0-9a-f]{24})?$")]
    pull_request: str | None = None
    reason: Annotated[str, StringConstraints(max_length=500)] | None = None


class PlanCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["plan", "spec", "spike", "bugfix", "adr", "doc"]
    title: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    body: Annotated[str, StringConstraints(max_length=200_000)] | None = None
    project: ProjectId | None = None
    initiative: InitiativeId | None = None
    path_hint: Annotated[str, StringConstraints(min_length=1, max_length=300)] | None = None
    reason: Annotated[str, StringConstraints(min_length=1, max_length=2_000)] | None = None


class PlanRevise(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: Annotated[str, StringConstraints(max_length=200_000)]
    reason: Annotated[str, StringConstraints(min_length=1, max_length=2_000)]
    title: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None


class PlanApprove(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Annotated[int, Field(ge=1)]
    reason: Reason | None = None


class PlanSupersede(BaseModel):
    model_config = ConfigDict(extra="forbid")

    by: PlanHumanId
    reason: ScopeReason


class PlanBodyCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sha256: Sha256


class ItemTemplateMove(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template: TemplateRef
    reason: Annotated[str, StringConstraints(min_length=10, max_length=500)]
    fields: dict[str, Any] | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None


class PlanWorkChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: Annotated[list[ItemHumanId], Field(max_length=200)] | None = None
    runs: Annotated[list[Annotated[str, StringConstraints(pattern=rf"^run_{ID}")]], Field(max_length=50)] | None = None
    reason: Annotated[str, StringConstraints(min_length=10, max_length=500)]


class PlanSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner: MemberId | None = None
    open_to_take: bool | None = None
    default_accountable: MemberId | None = None
    milestone: MilestoneId | None = None
    reason: Annotated[str, StringConstraints(min_length=10, max_length=500)] | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None


class BoardRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["project", "initiative", "plan", "team", "mine"]
    id: Annotated[str, StringConstraints(min_length=1, max_length=40)]


class BoardMoveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event: Event | None = None
    reason: Reason | None = None
    responsible: AssigneeWrite | None = None
    assignment_reason: RoleReason | None = None
    after: ItemHumanId | None = None
    before: ItemHumanId | None = None
    board: BoardRef | None = None
    session: SessionId | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None


class BoardLimit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: Literal["backlog", "ready", "in_progress", "blocked", "in_review", "done"]
    limit: Annotated[int, Field(ge=1, le=999)]
    lane_limit: Annotated[int, Field(ge=1, le=999)] | None = None


class BoardLimitsPut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    columns: Annotated[list[BoardLimit], Field(max_length=6)]
    base_version: Annotated[int, Field(ge=1)] | None = None


class DistributionBasis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    position: Annotated[int, Field(ge=1)]
    by: Annotated[list[Literal["hand", "capability", "load"]], Field(min_length=1, max_length=2)]
    reassign_not_started: bool
    inputs_sha256: Sha256


class DistributionChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit: Annotated[str, StringConstraints(min_length=1, max_length=60)]
    responsible: AssigneeWrite


class DistributionApplyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    basis: DistributionBasis
    changes: Annotated[list[DistributionChange], Field(min_length=1, max_length=500)]
    reason: Annotated[str, StringConstraints(min_length=10, max_length=500)]
