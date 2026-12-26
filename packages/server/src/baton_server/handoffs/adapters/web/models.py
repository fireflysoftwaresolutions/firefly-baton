"""Request bodies of the handoff operations, as contracts/openapi.yaml defines them (unknown fields refused)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ID = r"[0-9a-hjkmnp-tv-z]{26}$"
MemberId = Annotated[str, StringConstraints(pattern=rf"^mbr_{ID}")]
SessionId = Annotated[str, StringConstraints(pattern=rf"^ses_{ID}")]
AgentId = Annotated[str, StringConstraints(pattern=rf"^agt_{ID}")]
TeamId = Annotated[str, StringConstraints(pattern=rf"^team_{ID}")]
ProjectId = Annotated[str, StringConstraints(pattern=rf"^prj_{ID}")]
ClaimId = Annotated[str, StringConstraints(pattern=rf"^clm_{ID}")]
RunId = Annotated[str, StringConstraints(pattern=rf"^run_{ID}")]
ItemHumanId = Annotated[str, StringConstraints(pattern=r"^[A-Z]{1,3}-[0-9a-z]{11,13}$")]
Section = Annotated[str, StringConstraints(max_length=20_000)]


class ReceiverBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["session", "member", "next_session", "agent", "team"]
    member: MemberId | None = None
    session: SessionId | None = None
    agent: AgentId | None = None
    team: TeamId | None = None


class HeldTokenBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim: ClaimId
    fencing_token: Annotated[int, Field(ge=1)]


class HandoffContextBody(BaseModel):
    """The five sections, together at most 20,000 characters (checked by the domain, R35.1)."""

    model_config = ConfigDict(extra="forbid")

    current_state: Section | None = None
    next_steps: Section | None = None
    decisions: Section | None = None
    open_questions: Section | None = None
    gotchas: Section | None = None


class ItemLinkBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["branch", "pull_request", "url", "plan", "requirement", "item", "result"]
    ref: Annotated[str, StringConstraints(min_length=1, max_length=600)]


class HandoffCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    receiver: ReceiverBody
    context: HandoffContextBody
    project: ProjectId | None = None
    claims: Annotated[list[HeldTokenBody], Field(max_length=500)] | None = None
    items: Annotated[list[ItemHumanId], Field(max_length=200)] | None = None
    runs: Annotated[list[RunId], Field(max_length=20)] | None = None
    evidence: Annotated[list[ItemLinkBody], Field(max_length=100)] | None = None
    window_hours: Annotated[int, Field(ge=1, le=168)] | None = None
    session: SessionId | None = None
    accept_now: bool = False


class HandoffAcceptBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session: SessionId | None = None
    park: bool = False


class HandoffDeclineBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Annotated[str, StringConstraints(min_length=10, max_length=2000)]
