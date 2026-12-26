"""Request bodies of the hook endpoints, as contracts/openapi.yaml defines them: ``HookEvent``,
``SessionStartRequest``, ``GitEvent`` and ``ReplayBatch``. Unknown fields are refused (``additionalProperties:
false``), so a host-specific field never reaches the server; the handlers read the validated body as plain JSON."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel

SHA = r"^[0-9a-f]{40}([0-9a-f]{24})?$"
SESSION_ID = r"^ses_[0-9a-hjkmnp-tv-z]{26}$"
HOST_KIND = r"^(claude-code|codex|claude-agent-sdk|openai-agents-sdk|direct|mcp:[A-Za-z0-9._:-]{1,120})$"

type Op = Literal["modify", "create", "delete", "move_from", "move_to"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    def wire(self) -> dict[str, Any]:
        """The body as JSON, with the contract's field names."""
        return self.model_dump(mode="json", by_alias=True, exclude_unset=True)


class HeldTokenBody(Strict):
    claim: Annotated[str, Field(pattern=r"^clm_[0-9a-hjkmnp-tv-z]{26}$")]
    fencing_token: Annotated[int, Field(ge=1)]


class HostBody(Strict):
    kind: Literal["claude-code", "codex", "unknown"]
    version: str | None = None
    detected_by: Literal["payload", "environment", "declared"]
    event_name: str
    session_id: Annotated[str, Field(min_length=1, max_length=200)]
    agent_id: str | None = None
    agent_type: str | None = None
    tool_use_id: str | None = None
    turn_id: str | None = None
    source: str | None = None
    permission_mode: str | None = None
    model: str | None = None
    cloud: bool | None = None


class HookRepoBody(Strict):
    remote: str | None = None
    branch: str | None = None
    head: Annotated[str | None, Field(pattern=SHA)] = None
    path: Annotated[str, Field(min_length=1, max_length=4096)] | None = None


class ToolBody(Strict):
    name: str
    kind: Literal["modify", "create", "delete", "move", "notebook", "patch"]


class HookPathBody(Strict):
    path: Annotated[str, Field(min_length=1, max_length=4096)]
    op: Op
    is_dir: bool | None = None


class MoveBody(Strict):
    from_: Annotated[str, Field(alias="from", min_length=1, max_length=4096)]
    to: Annotated[str, Field(min_length=1, max_length=4096)]


class DoneBody(Strict):
    outcome: Literal["ok", "error"]
    duration_ms: Annotated[int, Field(ge=0)] | None = None
    content_hashes: dict[str, Any] | None = None
    moves: list[MoveBody] | None = None


class UsageBody(Strict):
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


class HookClientBody(Strict):
    seq: Annotated[int, Field(ge=1)]
    time: str | None = None
    idempotency_key: Annotated[str, Field(min_length=1, max_length=200)]
    outage: bool | None = None


class HookEventBody(Strict):
    v: Literal[1]
    event: Literal[
        "session.start",
        "turn.start",
        "turn.end",
        "edit.intent",
        "edit.done",
        "agent.start",
        "agent.stop",
        "session.end",
    ]
    host: HostBody
    repo: HookRepoBody | None = None
    tool: ToolBody | None = None
    paths: Annotated[list[HookPathBody], Field(max_length=10_000)] = []
    outside_count: Annotated[int, Field(ge=0)] | None = None
    unknown_keys: Annotated[list[Annotated[str, Field(min_length=1, max_length=100)]], Field(max_length=200)] = []
    held_tokens: Annotated[list[HeldTokenBody], Field(max_length=10_000)] = []
    done: DoneBody | None = None
    usage: UsageBody | None = None
    client: HookClientBody


class StartRepoBody(Strict):
    remote: str | None = None
    branch: str | None = None
    head: Annotated[str | None, Field(pattern=SHA)] = None
    path: Annotated[str, Field(min_length=1, max_length=4096)] | None = None


class StartClientBody(Strict):
    time: str | None = None
    version: str | None = None


class PartBody(Strict):
    kind: Literal["folder", "document", "section", "dataset", "partition", "path", "branch", "other"]
    label: Annotated[str, Field(min_length=1, max_length=300)]


class WorkPlaceBody(Strict):
    """``WorkPlaceWrite``: where the session works, a source and a part of it (ADR 0044 decision 11)."""

    source: Annotated[str, Field(pattern=r"^src_[0-9a-hjkmnp-tv-z]{26}$")] | None = None
    part: PartBody | None = None


class SessionStartBody(Strict):
    place: WorkPlaceBody | None = None
    host_kind: Annotated[str, Field(pattern=HOST_KIND)]
    host_session_id: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    agent_label: Annotated[str, Field(max_length=80)] = ""
    repo: StartRepoBody | None = None
    project: Annotated[str, Field(pattern=r"^prj_[0-9a-hjkmnp-tv-z]{26}$")] | None = None
    source: Literal["startup", "resume", "clear", "compact", "fork"] | None = None
    hooks: Literal["active", "none"] | None = None
    on_behalf_of: Annotated[str, Field(pattern=r"^mbr_[0-9a-hjkmnp-tv-z]{26}$")] | None = None
    client: StartClientBody | None = None


class StartBody(RootModel[HookEventBody | SessionStartBody]):
    """``startSession`` takes the hook's ``session.start`` event or the CLI's, MCP's and the SDK's request."""

    def wire(self) -> dict[str, Any]:
        return self.root.wire()


class GitRepoBody(Strict):
    remote: str
    branch: str
    head: Annotated[str, Field(pattern=SHA)] | None = None


class SessionHintBody(Strict):
    session: Annotated[str | None, Field(pattern=SESSION_ID)] = None
    host_kind: str | None = None
    host_session_id: str | None = None


class GitPathBody(Strict):
    path: Annotated[str, Field(min_length=1, max_length=4096)]
    op: Op


class CommitBody(Strict):
    sha: Annotated[str, Field(pattern=SHA)]
    parents: list[Annotated[str, Field(pattern=SHA)]]
    author_email_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None


class PushBody(Strict):
    remote_ref: str | None = None
    commits: Annotated[list[Annotated[str, Field(pattern=SHA)]], Field(max_length=10_000)] = []


class BatchBody(Strict):
    index: Annotated[int, Field(ge=0)]
    count: Annotated[int, Field(ge=1)]


class GitClientBody(Strict):
    time: str | None = None
    idempotency_key: Annotated[str, Field(min_length=1, max_length=200)]


class GitEventBody(Strict):
    v: Literal[1]
    event: Literal["commit.intent", "commit.done", "push.intent"]
    repo: GitRepoBody
    session_hint: SessionHintBody | None = None
    paths: Annotated[list[GitPathBody], Field(max_length=10_000)]
    held_tokens: Annotated[list[HeldTokenBody], Field(max_length=10_000)] = []
    commit: CommitBody | None = None
    push: PushBody | None = None
    batch: BatchBody
    client: GitClientBody


class ReplaySessionBody(Strict):
    local_key: Annotated[str, Field(min_length=1, max_length=200)]
    server_session: Annotated[str | None, Field(pattern=SESSION_ID)] = None
    start: HookEventBody | None = None
    events: Annotated[list[HookEventBody], Field(max_length=500)]


class GapBody(Strict):
    dropped_events: int
    from_seq: int | None = None
    to_seq: int | None = None


class ReplayBatchBody(Strict):
    install_id_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    sessions: Annotated[list[ReplaySessionBody], Field(max_length=50)]
    gap: GapBody | None = None
