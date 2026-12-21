"""Request bodies of the journal's operations, as contracts/openapi.yaml defines them (unknown fields refused)."""

from __future__ import annotations

from typing import Annotated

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
