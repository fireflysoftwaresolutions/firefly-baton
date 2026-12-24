"""Request bodies of the ledger's operations, as contracts/openapi.yaml defines them (unknown fields refused)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from baton_server.shared.web.representation import ClientTime

ID = r"[0-9a-hjkmnp-tv-z]{26}$"
GIT_OBJECT = r"^[0-9a-f]{40}([0-9a-f]{24})?$"
DIGEST = r"^[0-9a-f]{64}$"
ProjectId = Annotated[str, StringConstraints(pattern=rf"^prj_{ID}")]
ActivityId = Annotated[str, StringConstraints(pattern=rf"^act_{ID}")]
StepId = Annotated[str, StringConstraints(pattern=rf"^stp_{ID}")]
SessionId = Annotated[str, StringConstraints(pattern=rf"^ses_{ID}")]
ResultId = Annotated[str, StringConstraints(pattern=rf"^res_{ID}")]
CheckId = Annotated[str, StringConstraints(pattern=rf"^chk_{ID}")]
ClaimId = Annotated[str, StringConstraints(pattern=rf"^clm_{ID}")]
SourceId = Annotated[str, StringConstraints(pattern=rf"^src_{ID}")]
ItemHumanId = Annotated[str, StringConstraints(pattern=r"^[A-Z]{1,3}-[0-9a-z]{11,13}$")]
GitObject = Annotated[str, StringConstraints(pattern=GIT_OBJECT)]
Digest = Annotated[str, StringConstraints(pattern=DIGEST)]

ResultKindName = Literal[
    "commit",
    "pull_request",
    "ci_run",
    "release_tag",
    "deployment",
    "document_version",
    "file",
    "test_report",
    "dataset_version",
    "analysis",
    "finding",
    "decision",
    "report",
    "deck",
]


SchemaRef = Annotated[str, StringConstraints(pattern=r"^(baton|org):[a-z-]+/[a-z][a-z0-9_-]{0,62}@[1-9][0-9]{0,8}$")]
"""A registry reference ``<namespace>:<kind>/<name>@<version>`` (R48.2)."""
Doi = Annotated[str, StringConstraints(pattern=r"^10\.[0-9]{4,9}/\S{1,300}$")]
Topic = Annotated[str, StringConstraints(pattern=r"^(question|topic):.{1,159}$")]


class ResultDetailsBody(BaseModel):
    """The contract's fields (R33.1, R44.1); each kind's exact set is its registry version's schema."""

    # author, session_resolution and session_candidates are left out on purpose: only baton sets them, on a commit
    # the post-commit hook records, so a reported result naming one answers 422 validation (contracts/hooks.md).
    model_config = ConfigDict(extra="forbid")

    repository: SourceId | None = None
    sha: GitObject | None = None
    branch: str | None = None
    parents: list[GitObject] | None = None
    paths_changed: int | None = None
    url: str | None = None
    number: int | None = None
    pr_state: Literal["open", "merged", "closed"] | None = None
    system: str | None = None
    run_id: str | None = None
    ci_outcome: Literal["passed", "failed", "canceled", "partial"] | None = None
    tag: str | None = None
    tag_target: GitObject | None = None
    environment: str | None = None
    deploy_version: str | None = None
    deployed_at: ClientTime | None = None
    uri: str | None = None
    document_version_id: str | None = None
    content_hash: str | None = None
    path: Annotated[str, StringConstraints(min_length=1, max_length=4096)] | None = None
    format: Literal["junit", "pytest", "tap", "other"] | None = None
    passed: int | None = None
    failed: int | None = None
    skipped: int | None = None
    digest: Digest | None = None
    provider_id: str | None = None
    document_format: str | None = None
    dataset: dict[str, Any] | None = None
    tool: str | None = None
    tool_ref: str | None = None
    row_count: Annotated[int, Field(ge=0)] | None = None
    schema_digest: Digest | None = None
    checksum: str | None = None
    checksum_algorithm: str | None = None
    expires_hint: ClientTime | None = None
    inputs: list[ResultId] | None = None
    method_uri: str | None = None
    method_sha256: Digest | None = None
    language: str | None = None
    output_digest: Digest | None = None
    question: str | None = None
    options: list[str] | None = None
    choice: str | None = None
    decision: Annotated[str, StringConstraints(pattern=rf"^dec_{ID}")] | None = None


class HeldToken(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim: ClaimId
    fencing_token: Annotated[int, Field(ge=1)]


class ResultCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: ResultKindName
    details: ResultDetailsBody
    project: ProjectId | None = None
    activity: ActivityId | None = None
    step: StepId | None = None
    item: ItemHumanId | None = None
    session: SessionId | None = None
    claim: HeldToken | None = None
    supersedes: ResultId | None = None
    kind_ref: SchemaRef | None = None


class CheckCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Literal["passed", "partial", "failed"]
    command: Annotated[str, StringConstraints(min_length=1, max_length=300)] | None = None
    output_sha256: Digest | None = None
    summary: Annotated[str, StringConstraints(max_length=2_000)] | None = None
    session: SessionId | None = None
    kind: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")] | None = None
    kind_ref: SchemaRef | None = None
    evidence: dict[str, Any] | None = None


class TextQuoteSelector(BaseModel):
    """W3C Web Annotation ``TextQuoteSelector``; stored as erasable texts (D89)."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["TextQuoteSelector"]
    exact: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    prefix: Annotated[str, StringConstraints(max_length=64)] | None = None
    suffix: Annotated[str, StringConstraints(max_length=64)] | None = None


class CitationCreate(BaseModel):
    """Exactly one of ``uri``, ``doi`` and ``result``; ``retrieved_at`` and the HTTP validators are what the client
    reports."""

    model_config = ConfigDict(extra="forbid")

    uri: Annotated[str, StringConstraints(min_length=3, max_length=2048)] | None = None
    doi: Doi | None = None
    result: ResultId | None = None
    part: dict[str, Any] | None = None
    retrieved_at: ClientTime
    etag: Annotated[str, StringConstraints(max_length=300)] | None = None
    last_modified: Annotated[str, StringConstraints(max_length=100)] | None = None
    selector: TextQuoteSelector
    quote_sha256: Digest | None = None
    archive_url: Annotated[str, StringConstraints(max_length=2048)] | None = None
    archive_datetime: ClientTime | None = None


class FindingCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    statement: Annotated[str, StringConstraints(min_length=1, max_length=2000)]
    confidence: Literal["low", "medium", "high"] | None = None
    topic: Topic | None = None
    citations: Annotated[list[CitationCreate], Field(min_length=0, max_length=50)]
    kind_ref: SchemaRef | None = None
    project: ProjectId | None = None
    item: ItemHumanId | None = None
    step: StepId | None = None
    activity: ActivityId | None = None
    session: SessionId | None = None


class ApprovalCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence: Annotated[list[CheckId], Field(max_length=50)] | None = None
    reason: Annotated[str, StringConstraints(max_length=2_000)] | None = None
    covers_version: Annotated[int, Field(ge=1)] | None = None
    session: SessionId | None = None


class TraceLinkCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    from_: Annotated[str, StringConstraints(min_length=3, max_length=300)] = Field(alias="from")
    relation: Literal["used", "baton:implements", "baton:partOf", "wasDerivedFrom"]
    to: Annotated[str, StringConstraints(min_length=3, max_length=300)]
    reason: Annotated[str, StringConstraints(max_length=500)] | None = None
