"""Request bodies of the work context's operations, as contracts/openapi.yaml defines them (unknown fields refused)."""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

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
ItemTypeName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,39}$")]
Reason = Annotated[str, StringConstraints(max_length=2_000)]
ScopeReason = Annotated[str, StringConstraints(min_length=10, max_length=2_000)]
Label = Annotated[str, StringConstraints(min_length=1, max_length=50)]
Section = Annotated[str, StringConstraints(max_length=20_000)]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Event = Literal[
    "refine", "defer", "start", "release", "block", "unblock", "submit", "request_changes", "done", "cancel", "reopen"
]


class ItemDescription(BaseModel):
    model_config = ConfigDict(extra="forbid")

    context: Section | None = None
    why: Section | None = None
    scope: Section | None = None
    out_of_scope: Section | None = None
    symptom: Section | None = None
    steps: Section | None = None
    expected_actual: Section | None = None
    environment: Section | None = None
    question: Section | None = None
    timebox: Section | None = None

    def sections(self) -> dict[str, str]:
        return dict(self.model_dump(exclude_none=True))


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

    to: MemberId
    reason: ScopeReason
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
    body: Annotated[str, StringConstraints(max_length=200_000)]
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
