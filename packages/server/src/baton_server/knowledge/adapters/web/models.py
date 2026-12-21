"""Request bodies of the knowledge context's operations, as contracts/openapi.yaml defines them."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ID = r"[0-9a-hjkmnp-tv-z]{26}$"
ProjectId = Annotated[str, StringConstraints(pattern=rf"^prj_{ID}")]
InitiativeId = Annotated[str, StringConstraints(pattern=rf"^ini_{ID}")]
MemberId = Annotated[str, StringConstraints(pattern=rf"^mbr_{ID}")]
SessionId = Annotated[str, StringConstraints(pattern=rf"^ses_{ID}")]
LessonId = Annotated[str, StringConstraints(pattern=r"^L-[0-9a-z]{11,13}$")]
Severity = Literal["low", "medium", "high", "critical"]
Trust = Literal[
    "system",
    "device_hook",
    "git_hook",
    "device_cli",
    "console",
    "mcp_device",
    "mcp_connector",
    "cloud_runner",
    "cloud_reported",
    "service",
    "replayed",
    "imported",
]
Text = Annotated[str, StringConstraints(max_length=10_000)]
Prevention = Annotated[str, StringConstraints(min_length=1, max_length=10_000)]
Reason = Annotated[str, StringConstraints(min_length=10, max_length=2_000)]


class LessonAnchorsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    files: Annotated[list[Annotated[str, StringConstraints(min_length=1, max_length=4096)]], Field(max_length=50)] = []
    commands: Annotated[
        list[Annotated[str, StringConstraints(min_length=1, max_length=100)]], Field(max_length=50)
    ] = []
    errors: Annotated[list[Annotated[str, StringConstraints(min_length=1, max_length=500)]], Field(max_length=50)] = []
    activities: Annotated[
        list[Annotated[str, StringConstraints(min_length=1, max_length=60)]], Field(max_length=20)
    ] = []
    stack: Annotated[list[Annotated[str, StringConstraints(min_length=1, max_length=60)]], Field(max_length=20)] = []


class LessonScope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["global", "project", "initiative"]
    project: ProjectId | None = None
    initiative: InitiativeId | None = None


class LessonCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: LessonScope
    title: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    kind: Annotated[str, StringConstraints(min_length=1, max_length=40)]
    severity: Severity
    prevention: Prevention
    happened: Text | None = None
    cause: Text | None = None
    fix: Text | None = None
    detection: Text | None = None
    anchors: LessonAnchorsBody | None = None


class LessonUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = None
    severity: Severity | None = None
    status: Literal["open", "dormant", "prevented"] | None = None
    happened: Text | None = None
    cause: Text | None = None
    fix: Text | None = None
    prevention: Prevention | None = None
    detection: Text | None = None
    prevention_kind: Annotated[str, StringConstraints(min_length=1, max_length=40)] | None = None
    prevention_ref: Annotated[str, StringConstraints(min_length=1, max_length=300)] | None = None
    anchors: LessonAnchorsBody | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None
    why: Annotated[str, StringConstraints(max_length=2_000)] | None = None


class LessonRecur(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence: Annotated[str, StringConstraints(min_length=1, max_length=2_000)]
    session: SessionId | None = None


class LessonSupersede(BaseModel):
    model_config = ConfigDict(extra="forbid")

    by: LessonId
    reason: Reason


class LessonRetire(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Reason


class LessonConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_version: Annotated[int, Field(ge=1)]


class LessonsConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: ProjectId
    expected_count: Annotated[int, Field(ge=1, le=10_000)]
    recorded_by: MemberId | None = None
    recorded_trust: Trust | None = None
    lessons: Annotated[list[LessonId], Field(min_length=1, max_length=500)] | None = None


class LessonMerge(BaseModel):
    model_config = ConfigDict(extra="forbid")

    keep: LessonId
    merge: Annotated[list[LessonId], Field(min_length=1, max_length=50)]
    reason: Reason


class RecallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session: SessionId | None = None
    project: ProjectId | None = None
    paths: Annotated[
        list[Annotated[str, StringConstraints(min_length=1, max_length=4096)]], Field(max_length=1000)
    ] = []
    commands: Annotated[
        list[Annotated[str, StringConstraints(min_length=1, max_length=300)]], Field(max_length=50)
    ] = []
    errors: Annotated[list[Annotated[str, StringConstraints(min_length=1, max_length=2000)]], Field(max_length=20)] = []
    kind_of_work: Annotated[str, StringConstraints(min_length=1, max_length=60)] | None = None
    limit: Annotated[int, Field(ge=1, le=10)] | None = None
