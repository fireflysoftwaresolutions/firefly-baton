"""Request bodies of the data request operations, as contracts/openapi.yaml defines them (unknown fields refused)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

MemberId = Annotated[str, StringConstraints(pattern=r"^mbr_[0-9a-hjkmnp-tv-z]{26}$")]
Reason = Annotated[str, StringConstraints(max_length=2_000)]


class DataRequestCreateBody(BaseModel):
    """``member`` defaults to the caller."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["export", "erasure"]
    member: MemberId | None = None
    reason: Reason | None = None


class DataRequestAnswerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve: bool
    reason: Reason | None = None
