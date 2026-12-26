"""Request bodies of the journal's operations, as contracts/openapi.yaml defines them (unknown fields refused)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ID = r"[0-9a-hjkmnp-tv-z]{26}$"
ChainId = Annotated[str, StringConstraints(pattern=rf"^chn_{ID}")]
ProjectId = Annotated[str, StringConstraints(pattern=rf"^prj_{ID}")]


class VerificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chain: ChainId | None = None
    project: ProjectId | None = None
    from_seq: Annotated[int, Field(ge=1)] | None = None
    to_seq: Annotated[int, Field(ge=1)] | None = None


FamilyName = Literal["claims", "work_items", "handoffs", "runs"]


class StateVerificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    families: Annotated[list[FamilyName], Field(min_length=1)] = Field(
        default_factory=lambda: ["claims", "work_items", "handoffs", "runs"]
    )
    project: ProjectId | None = None
    up_to_position: Annotated[int, Field(ge=1)] | None = None
