"""Request bodies of coordination's operations, as contracts/openapi.yaml defines them (unknown fields refused)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ID = r"[0-9a-hjkmnp-tv-z]{26}$"
SourceId = Annotated[str, StringConstraints(pattern=rf"^src_{ID}")]
ProjectId = Annotated[str, StringConstraints(pattern=rf"^prj_{ID}")]
SessionId = Annotated[str, StringConstraints(pattern=rf"^ses_{ID}")]
LaneId = Annotated[str, StringConstraints(pattern=rf"^lan_{ID}")]
ActivityId = Annotated[str, StringConstraints(pattern=rf"^act_{ID}")]
ClaimId = Annotated[str, StringConstraints(pattern=rf"^clm_{ID}")]
Pattern = Annotated[str, StringConstraints(min_length=1, max_length=4096)]
Mode = Literal["exclusive", "shared", "intent"]
HeadingText = Annotated[str, StringConstraints(min_length=1, max_length=200)]
HeadingPath = Annotated[list[HeadingText], Field(min_length=1, max_length=12)]
A1Range = Annotated[str, StringConstraints(pattern=r"^\$?[A-Z]{1,3}\$?[0-9]{1,7}(:\$?[A-Z]{1,3}\$?[0-9]{1,7})?$")]
ProviderId = Annotated[str, StringConstraints(pattern=r"^(sharepoint|onedrive|gdrive|confluence|notion):\S{1,300}$")]


class TextQuote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["TextQuoteSelector"]
    exact: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    prefix: Annotated[str, StringConstraints(max_length=64)] | None = None
    suffix: Annotated[str, StringConstraints(max_length=64)] | None = None


class PartSelectorBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scheme: Literal[
        "heading", "content_control", "bookmark", "sheet", "range", "named_range", "slide", "page", "block",
        "text_quote",
    ]  # fmt: skip
    id: Annotated[str, StringConstraints(min_length=1, max_length=300)] | None = None
    path: HeadingPath | None = None
    sheet: Annotated[str, StringConstraints(min_length=1, max_length=100)] | None = None
    range: A1Range | None = None
    pages: Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,5}(-[1-9][0-9]{0,5})?$")] | None = None
    quote: TextQuote | None = None
    label: Annotated[str, StringConstraints(max_length=200)] | None = None


class PartitionPair(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.-]{1,100}$")]
    value: Annotated[str, StringConstraints(min_length=1, max_length=200)]


class DatasetBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    namespace: Annotated[str, StringConstraints(min_length=1, max_length=300)]
    name: Annotated[str, StringConstraints(min_length=1, max_length=1000)]
    partition: Annotated[list[PartitionPair], Field(max_length=10)] | None = None


class ResourceRefBody(BaseModel):
    """Exactly the fields of its kind; the handler refuses a request that lacks them."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["path", "doc", "doc_part", "dataset", "named", "item", "activity"]
    source: SourceId | None = None
    project: ProjectId | None = None
    # More than 100 patterns answers too-many-patterns (the service checks it), not a generic validation problem.
    patterns: Annotated[list[Pattern], Field(min_length=1)] | None = None
    branches: str = "**"
    uri: Annotated[str, StringConstraints(min_length=1, max_length=2048)] | None = None
    document: ProviderId | None = None
    part: PartSelectorBody | None = None
    dataset: DatasetBody | None = None
    named: Annotated[str, StringConstraints(pattern=r"^[a-z0-9-]{1,40}:.{1,159}$")] | None = None
    item: Annotated[str, StringConstraints(pattern=r"^[A-Z]{1,3}-[0-9a-z]{11,13}$")] | None = None
    activity: ActivityId | None = None


class ClaimRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource: ResourceRefBody
    mode: Mode
    reason: Annotated[str, StringConstraints(min_length=1, max_length=500)] | None = None
    wait: bool = False
    wait_minutes: Annotated[int, Field(ge=1, le=480)] | None = None
    session: SessionId | None = None
    lane: LaneId | None = None


class ClaimTokenBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fencing_token: Annotated[int, Field(ge=1)]


class ClaimBreakBody(BaseModel):
    """The reason's length is the break's own rule: a reason outside 10 to 500 characters answers its own problem,
    ``reason-required``, from the claims service (R7.7), not the body's generic one."""

    model_config = ConfigDict(extra="forbid")

    reason: str
    confirm_active: bool = False


class HeldTokenBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim: ClaimId
    fencing_token: Annotated[int, Field(ge=1)]


class CheckRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: SourceId | None = None
    project: ProjectId | None = None
    branch: Annotated[str, StringConstraints(min_length=1, max_length=255)] | None = None
    mode: Mode | None = None
    # More than 10,000 paths answers too-many-paths (the service checks it).
    paths: Annotated[list[Pattern], Field(min_length=1)] | None = None
    resources: Annotated[list[ResourceRefBody], Field(max_length=100)] | None = None
    held_tokens: Annotated[list[HeldTokenBody], Field(max_length=10_000)] | None = None
    session: SessionId | None = None
    auto_claim: bool = False
    own_branch: Annotated[str, StringConstraints(min_length=1, max_length=255)] | None = None
