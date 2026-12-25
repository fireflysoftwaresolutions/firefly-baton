"""Request bodies of execution's operations, as contracts/openapi.yaml defines them; unknown fields are refused.
Ids stay strings here: the controller decodes each TypeID with its pointer, so a malformed one answers 422 there."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from baton_server.shared.web.representation import ClientTime

type Pattern = Annotated[str, Field(min_length=1, max_length=4096)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SessionEndBody(Strict):
    reason: Literal["host_end", "cli", "admin"] = "cli"
    admin_reason: Annotated[str, Field(min_length=10, max_length=500)] | None = None
    outcome: Annotated[str, Field(max_length=500)] | None = None


class PartBody(Strict):
    kind: Literal["folder", "document", "section", "dataset", "partition", "path", "branch", "other"]
    label: Annotated[str, Field(min_length=1, max_length=300)]


class WorkPlaceBody(Strict):
    """openapi ``WorkPlaceWrite``: a source and a part of it, either absent."""

    source: str | None = None
    part: PartBody | None = None


class HeartbeatBody(Strict):
    activity: bool = False
    branch: Annotated[str, Field(min_length=1, max_length=255)] | None = None
    turn_started_at: str | None = None
    place: WorkPlaceBody | None = None


class LaneStartBody(Strict):
    label: Annotated[str, Field(min_length=1, max_length=120)]
    agent_type: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    host_agent_id: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    step: str | None = None
    scope_patterns: Annotated[list[Pattern], Field(max_length=100)] = []


class LaneEndBody(Strict):
    outcome: Literal["done", "unverified", "stopped", "lost"]


class StatusBlockBody(Strict):
    text: Annotated[str, Field(min_length=1, max_length=2000)]


class SessionLogBody(Strict):
    project: str
    outcome: Annotated[str, Field(min_length=1, max_length=500)]
    place: WorkPlaceBody | None = None
    branch: Annotated[str, Field(min_length=1, max_length=255)] | None = None
    commits: Annotated[
        list[Annotated[str, Field(pattern=r"^[0-9a-f]{40}([0-9a-f]{24})?$")]], Field(max_length=100)
    ] = []


class ActivityStartBody(Strict):
    item: Annotated[str, Field(pattern=r"^[A-Z]{1,3}-[0-9a-z]{11,13}$")]
    title: Annotated[str, Field(min_length=1, max_length=200)]
    step: str | None = None
    lane: str | None = None
    session: str | None = None


class ActivityTransitionBody(Strict):
    event: Literal["pause", "resume", "succeed", "fail", "abandon"]
    reason: Annotated[str, Field(max_length=500)] | None = None


class StepCreateBody(Strict):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    kind_of_work: Annotated[str, Field(min_length=1, max_length=60)] | None = None
    estimate_minutes: Annotated[int, Field(ge=1, le=100_000)] | None = None
    depends_on: list[Annotated[int, Field(ge=1)]] = []
    assignee_member: str | None = None
    assignee_agent: str | None = None
    assignee_team: str | None = None
    accountable: str | None = None
    scope_patterns: Annotated[list[Pattern], Field(max_length=100)] = []


class RunStartBody(Strict):
    plan: Annotated[str, Field(pattern=r"^P-[0-9a-z]{11,13}$")] | None = None
    goal: Annotated[str, Field(min_length=1, max_length=2000)]
    mode: Literal["auto", "guided"] = "auto"
    kind_of_work: Annotated[str, Field(min_length=1, max_length=60)] | None = None
    estimate_minutes: Annotated[int, Field(ge=1, le=100_000)] | None = None
    project: str | None = None
    session: str | None = None
    steps: Annotated[list[StepCreateBody], Field(max_length=500)] = []


class RunEndBody(Strict):
    reason: Annotated[str, Field(max_length=2000)] | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None


class RunCarryBody(Strict):
    session: str


class RunNoteBody(Strict):
    text: Annotated[str, Field(min_length=1, max_length=2000)]
    next: Annotated[str, Field(max_length=500)] | None = None


class StepsAddBody(Strict):
    steps: Annotated[list[StepCreateBody], Field(min_length=1, max_length=500)]


class StepUpdateBody(Strict):
    name: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    estimate_minutes: Annotated[int, Field(ge=1, le=100_000)] | None = None
    assignee_member: str | None = None
    assignee_agent: str | None = None
    assignee_lane: str | None = None
    scope_patterns: Annotated[list[Pattern], Field(max_length=100)] | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None
    why: Annotated[str, Field(max_length=500)] | None = None


class AssigneeWriteBody(Strict):
    """Exactly one holder (openapi ``AssigneeWrite``); the controller decodes the id with its pointer."""

    member: str | None = None
    team: str | None = None
    agent: str | None = None
    lane: str | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> AssigneeWriteBody:
        if len(self.model_fields_set) != 1 or any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("name exactly one of member, team, agent or lane")
        return self


class AssignmentChangeBody(Strict):
    """openapi ``AssignmentChange``: a role absent from the body stays as it is; ``responsible: null`` hands the
    work back and ``accountable: null`` removes it."""

    responsible: AssigneeWriteBody | None = None
    accountable: str | None = None
    consulted_add: Annotated[list[AssigneeWriteBody], Field(max_length=20)] = []
    consulted_remove: Annotated[list[AssigneeWriteBody], Field(max_length=20)] = []
    informed_add: Annotated[list[AssigneeWriteBody], Field(max_length=50)] = []
    informed_remove: Annotated[list[AssigneeWriteBody], Field(max_length=50)] = []
    reason: Annotated[str, Field(min_length=10, max_length=500)] | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None

    @model_validator(mode="after")
    def _something(self) -> AssignmentChangeBody:
        if not self.model_fields_set:
            raise ValueError("name at least one role to change")
        return self


StepPart = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f\x7f]+$")]
"""A part of the work one instance of a step of instances many works on (``StepTransition.parts``)."""


class StepTransitionBody(Strict):
    event: Literal["start", "block", "unblock", "close", "unverify", "review_pass", "skip", "reopen"]
    glyph: Literal["✓", "⚠", "✗"] | None = None
    text: Annotated[str, Field(max_length=2000)] | None = None
    results: Annotated[list[str], Field(max_length=50)] = []
    reason: Annotated[str, Field(max_length=2000)] | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None
    outcome: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")] | None = None
    parts: Annotated[list[StepPart], Field(min_length=1, max_length=100)] | None = None


class ApprovalCreateBody(Strict):
    evidence: Annotated[list[str], Field(max_length=50)] = []
    reason: Annotated[str, Field(max_length=2000)] | None = None
    covers_version: Annotated[int, Field(ge=1)] | None = None
    session: str | None = None


class RunMessageBody(Strict):
    kind: Literal["question", "answer", "notice"]
    to_lane: str | None = None
    to_member: str | None = None
    in_reply_to: str | None = None
    text: Annotated[str, Field(min_length=1, max_length=65_536)]


class OptionBody(Strict):
    letter: Literal["A", "B", "C", "D"]
    text: Annotated[str, Field(min_length=1, max_length=500)]


class DecisionCreateBody(Strict):
    run: str | None = None
    project: str | None = None
    initiative: str | None = None
    question: Annotated[str, Field(min_length=1, max_length=300)]
    options: Annotated[list[OptionBody], Field(min_length=2, max_length=4)]
    recommended: Literal["A", "B", "C", "D"]
    mode: Literal["auto", "guided"] | None = None
    addressee: str | None = None
    approves_steps: list[str] = []
    due_at: ClientTime | None = None


class DecideBody(Strict):
    chosen: Literal["A", "B", "C", "D"]
    reason: Annotated[str, Field(max_length=2000)] | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None


class WithdrawBody(Strict):
    reason: Annotated[str, Field(min_length=10, max_length=2000)]


class PlaybookAssigneeBody(Strict):
    """An assignee of ``PlaybookStart.assignments``: a member or an agent."""

    member: str | None = None
    agent: str | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> PlaybookAssigneeBody:
        if len(self.model_fields_set) != 1 or any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("name a member or an agent")
        return self


class PlaybookStartBody(Strict):
    """openapi ``PlaybookStart``."""

    plan: Annotated[str, Field(pattern=r"^P-[0-9a-z]{11,13}$")] | None = None
    version: Annotated[int, Field(ge=1)] | None = None
    project: str
    item: Annotated[str, Field(pattern=r"^[A-Z]{1,3}-[0-9a-z]{11,13}$")] | None = None
    title: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    session: str | None = None
    mode: Literal["auto", "guided"] = "auto"
    inputs: dict[str, object] = {}
    assignments: dict[str, PlaybookAssigneeBody] = {}
    skip: list[str] = []
    reason: Annotated[str, Field(max_length=500)] | None = None


class CheckpointCreateBody(Strict):
    """openapi ``CheckpointCreate``."""

    note: Annotated[str, Field(min_length=1, max_length=2000)]
    session: str | None = None


class StepResumeBody(Strict):
    """openapi ``StepResume``."""

    session: str
    base_version: Annotated[int, Field(ge=1)] | None = None


class StepReassignBody(Strict):
    """openapi ``StepReassign``: exactly one holder (the command checks it) and the reason."""

    assignee_team: str | None = None
    assignee_member: str | None = None
    assignee_agent: str | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None
    reason: Annotated[str, Field(min_length=10, max_length=500)]


class TakeRequestBody(Strict):
    """openapi ``TakeRequestCreate``: for an agent, itself (the default) or its person; the note for the decider."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    for_: Literal["self", "person"] | None = Field(default=None, alias="for")
    note: Annotated[str, Field(min_length=1, max_length=500)] | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None
