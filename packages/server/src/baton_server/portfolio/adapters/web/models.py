"""Request bodies of the portfolio's operations, as contracts/openapi.yaml defines them (unknown fields refused)."""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from baton_server.shared.web.representation import ClientTime

ID = r"[0-9a-hjkmnp-tv-z]{26}$"
ProjectId = Annotated[str, StringConstraints(pattern=rf"^prj_{ID}")]
TeamId = Annotated[str, StringConstraints(pattern=rf"^team_{ID}")]
MemberId = Annotated[str, StringConstraints(pattern=rf"^mbr_{ID}")]
ProjectKey = Annotated[str, StringConstraints(pattern=r"^(_local/[a-z0-9._-]+|[a-z0-9._-]+(/[a-z0-9._-]+){1,6})$")]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{1,80}$")]
Name = Annotated[str, StringConstraints(min_length=1, max_length=200)]
Text = Annotated[str, StringConstraints(max_length=20_000)]
Reason = Annotated[str, StringConstraints(min_length=1, max_length=2_000)]
ScopeReason = Annotated[str, StringConstraints(min_length=10, max_length=2_000)]
Url = Annotated[str, StringConstraints(min_length=3, max_length=2_048)]
Branch = Annotated[str, StringConstraints(min_length=1, max_length=255)]
Tag = Annotated[str, StringConstraints(min_length=1, max_length=50)]
Stack = Annotated[str, StringConstraints(min_length=1, max_length=40)]


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: ProjectKey
    name: Name
    team: TeamId | None = None
    visibility: Literal["organization", "team"] | None = None
    remote_url: Url | None = None
    default_branch: Branch | None = None
    stack: list[Stack] | None = None
    commands: dict[str, Any] | None = None
    tags: list[Tag] | None = None


class ProjectUpdate(BaseModel):
    """Absent fields stay; ``milestone`` and ``due_date`` sent as null are cleared."""

    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    team: TeamId | None = None
    visibility: Literal["organization", "team"] | None = None
    status: Literal["active", "paused", "blocked", "done"] | None = None
    priority: Literal["high", "normal", "low"] | None = None
    milestone: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = None
    due_date: dt.date | None = None
    tags: list[Tag] | None = None
    stack: list[Stack] | None = None
    commands: dict[str, Any] | None = None
    default_branch: Branch | None = None
    remote_url: Url | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None
    reason: Reason | None = None
    time_zone: Annotated[str, StringConstraints(min_length=1, max_length=60)] | None = None
    default_item_type: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,39}$")] | None = None
    open_to_take_default: bool | None = None
    work_to: Annotated[str, StringConstraints(pattern=r"^mbr_[0-9a-hjkmnp-tv-z]{26}$")] | None = None


class SourceBind(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: Url
    kind: Literal["git", "documents", "folder", "dataset", "corpus", "uri"]
    path_prefix: Annotated[str, StringConstraints(max_length=1_024)] = ""
    provider: (
        Literal[
            "git",
            "sharepoint",
            "onedrive",
            "google_drive",
            "confluence",
            "notion",
            "web",
            "local",
            "s3",
            "gcs",
            "azure_blob",
            "postgresql",
            "bigquery",
            "snowflake",
            "file",
            "other",
        ]
        | None
    ) = None
    name: Name | None = None
    base_uri: Url | None = None


class CorpusEntryCreate(BaseModel):
    """Exactly one of ``uri`` and ``result`` (a document version)."""

    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, StringConstraints(min_length=1, max_length=300)]
    retrieved_at: ClientTime
    uri: Url | None = None
    result: Annotated[str, StringConstraints(pattern=r"^res_[0-9a-hjkmnp-tv-z]{26}$")] | None = None


class DocumentAliasCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    uri: Url
    provider_id: Annotated[
        str, StringConstraints(pattern=r"^(sharepoint|onedrive|gdrive|confluence|notion):\S{1,300}$")
    ]


class ProjectGrantPut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["viewer", "contributor", "maintainer"]
    reason: ScopeReason
    work_to: MemberId | None = None


class ProjectGrantRevoke(BaseModel):
    """``ProjectGrantRevoke``: the reason's length is the rule's (422 ``reason-required`` outside 10 to 500)."""

    model_config = ConfigDict(extra="forbid")

    reason: Annotated[str, StringConstraints(max_length=2_000)]
    work_to: MemberId | None = None
    keep_viewer: bool = False


class NoteSectionUpdate(BaseModel):
    """A note's or an initiative's section; ``title`` names a section of kind other (the domain checks its line)."""

    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, StringConstraints(max_length=50_000)]
    title: Annotated[str, StringConstraints(min_length=1, max_length=120)] | None = None
    reason: Reason
    base_version: Annotated[int, Field(ge=1)] | None = None


class PolicyPut(BaseModel):
    """The document's keys and ranges are the domain's to check (R8.1), with each error's pointer."""

    model_config = ConfigDict(extra="forbid")

    document: dict[str, Any]
    reason: ScopeReason
    base_version: Annotated[int, Field(ge=1)] | None = None


class DeliveryPolicyPut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document: dict[str, Any]
    reason: ScopeReason
    base_version: Annotated[int, Field(ge=1)] | None = None


class OperationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Annotated[str, StringConstraints(min_length=1, max_length=60)]
    target: Annotated[str, StringConstraints(max_length=300)] | None = None
    project: ProjectId | None = None
    at: ClientTime | None = None


class InitiativeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: Slug
    name: Name
    projects: Annotated[list[ProjectId], Field(min_length=1)]
    goal: Text | None = None
    scope_in: Text | None = None
    scope_out: Text | None = None


class InitiativeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: ScopeReason
    name: Name | None = None
    status: Literal["active", "paused", "done", "archived"] | None = None
    goal: Text | None = None
    scope_in: Text | None = None
    scope_out: Text | None = None
    current_state: Text | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None


class InitiativeJoin(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: ProjectId
    reason: ScopeReason


class WorkstreamPut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: Literal["planned", "active", "blocked", "done"]
    owner: MemberId | None = None
    next_step: Annotated[str, StringConstraints(max_length=2_000)] | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None
    reason: Reason | None = None


class InitiativeContractWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["api", "event", "version"]
    name: Name
    version_label: Annotated[str, StringConstraints(min_length=1, max_length=60)]
    owner_project: ProjectId
    description: Text | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None
    reason: Reason | None = None


class RiskWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Name
    likelihood: Literal["low", "medium", "high"]
    impact: Literal["low", "medium", "high"]
    status: Literal["open", "mitigated", "accepted", "closed"] | None = None
    mitigation: Text | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None
    reason: Reason | None = None


class ArchiveReason(BaseModel):
    """``ArchiveReason``: optional in the body, required by the rule (422 ``reason-required`` without it)."""

    model_config = ConfigDict(extra="forbid")

    reason: Annotated[str, StringConstraints(max_length=500)] | None = None


class MilestoneCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    due_date: dt.date | None = None
    description: Annotated[str, StringConstraints(min_length=1, max_length=2_000)] | None = None


class MilestoneUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(min_length=1, max_length=100)] | None = None
    due_date: dt.date | None = None
    description: Annotated[str, StringConstraints(min_length=1, max_length=2_000)] | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None


class MilestoneTransition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event: Literal["close", "cancel", "reopen"]
    reason: Annotated[str, StringConstraints(min_length=10, max_length=500)] | None = None
    base_version: Annotated[int, Field(ge=1)] | None = None
