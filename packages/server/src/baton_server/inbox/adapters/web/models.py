"""Request bodies of the inbox's operations, as contracts/openapi.yaml defines them (unknown fields refused)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ID = r"[0-9a-hjkmnp-tv-z]{26}$"
MemberId = Annotated[str, StringConstraints(pattern=rf"^mbr_{ID}")]
TeamId = Annotated[str, StringConstraints(pattern=rf"^team_{ID}")]
AgentId = Annotated[str, StringConstraints(pattern=rf"^agt_{ID}")]
ProjectId = Annotated[str, StringConstraints(pattern=rf"^prj_{ID}")]
SessionId = Annotated[str, StringConstraints(pattern=rf"^ses_{ID}")]
CheckId = Annotated[str, StringConstraints(pattern=rf"^chk_{ID}")]


class RequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["question", "review", "approval", "handoff"]
    text: Annotated[str, StringConstraints(min_length=1, max_length=10_000)]
    to_member: MemberId | None = None
    to_team: TeamId | None = None
    to_agent: AgentId | None = None
    project: ProjectId | None = None
    subject: Annotated[str, StringConstraints(max_length=300)] | None = None
    due_hours: Annotated[int, Field(ge=1, le=720)] | None = None
    session: SessionId | None = None


class RequestAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, StringConstraints(min_length=1, max_length=10_000)]
    approve: bool | None = None
    evidence: list[CheckId] | None = None


class RequestDecline(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Annotated[str, StringConstraints(min_length=1, max_length=2_000)]
