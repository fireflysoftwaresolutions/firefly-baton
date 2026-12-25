"""Typed models of the firefly baton REST API, generated from contracts/openapi.yaml.

Do not edit: run ``uv run python packages/sdk/tools/generate_models.py`` after a contract change. Each model is a
``TypedDict``: at run time the plain JSON object the server sends, for the type checker its exact shape.
"""

# ruff: noqa: E501, I001
from __future__ import annotations

from typing import Literal, NotRequired, TypedDict


IdentityProviderKind = Literal["entra_id", "google_workspace", "oidc"]


MemberExportRecords = list[dict[str, object]]


ProblemType = Literal[
    "bad-request",
    "unauthorized",
    "forbidden",
    "not-found",
    "validation",
    "invalid-path",
    "invalid-pattern",
    "too-many-patterns",
    "too-many-paths",
    "claim-conflict",
    "queue-full",
    "claim-no-longer-held",
    "confirmation-required",
    "transition-not-allowed",
    "stale-version",
    "precondition-required",
    "idempotency-key-reuse",
    "reason-required",
    "criteria-unchecked",
    "dependency-cycle",
    "children-open",
    "item-locked",
    "self-approval",
    "archived-project",
    "root-claim-needs-maintainer",
    "carried-elsewhere",
    "already-accepted",
    "surface-disabled",
    "session-required",
    "rate-limited",
    "unavailable",
    "fail-closed",
    "import-chain-broken",
    "legal-hold",
    "token-expired",
    "token-revoked",
    "device-revoked",
    "membership-inactive",
    "binding-overlap",
    "authorization-pending",
    "slow-down",
    "expired-token",
    "access-denied",
    "insufficient-scope",
    "session-not-eligible",
    "recent-sign-in-required",
    "selection-changed",
    "credentials-in-address",
    "alias-conflict",
    "schema-version-unknown",
    "schema-withdrawn",
    "schema-too-expensive",
    "item-type-taken",
    "citation-required",
    "entry-criteria-unmet",
    "exit-criteria-unmet",
    "capability-missing",
    "as-of-in-future",
    "as-of-before-retention",
    "as-of-on-write",
    "verification-running",
    "session-ended",
    "person-required",
    "work-in-progress",
    "work-in-flight",
    "last-lead",
    "person-confirmation-required",
    "provider-required",
    "second-factor-required",
    "domain-taken",
    "domain-unverified",
    "import-open",
    "link-required",
    "already-member",
    "invitation-open",
    "run-in-another-project",
    "invitation-required",
]


SchemaKind = Literal[
    "meta",
    "item-type",
    "playbook",
    "result-kind",
    "check-kind",
    "evidence-kind",
    "capability",
    "handoff-package",
    "briefing",
    "journal-payload",
    "live-event",
    "webhook",
    "mcp-tool",
    "hook-event",
]


SchemaRef = str


SignInReasonText = str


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
    "device_watch",
]


class AccountingExportRow(TypedDict):
    """One row of a month's time or of a project's estimates in an accountingExport, with the figures accountingTime..."""

    scope: Literal["member", "team", "project"]
    id: str
    group: Literal["total", "day", "item", "agent_kind", "estimate"]
    key: str
    wall_minutes: float | None
    agent_minutes: float | None
    kind_of_work: str | None
    estimate_minutes: int | None
    actual_minutes: float | None
    ratio: float | None
    suppressed: str | None


class AccountingTimeScope(TypedDict):
    kind: Literal["session", "activity", "step", "item", "run", "member", "agent", "team", "project"]
    id: str


class AccountingTimeGroupsItem(TypedDict):
    key: str
    wall_minutes: NotRequired[float | None]
    agent_minutes: NotRequired[float | None]
    suppressed: NotRequired[str | None]


AccountingTime = TypedDict(
    "AccountingTime",
    {
        "scope": "AccountingTimeScope",
        "from": "str",
        "to": "str",
        "month": NotRequired["str"],
        "wall_minutes": NotRequired["float | None"],
        "agent_minutes": NotRequired["float | None"],
        "contributors": NotRequired["int | None"],
        "suppressed": NotRequired["Literal['fewer than 3 people'] | None"],
        "groups": NotRequired["list[AccountingTimeGroupsItem]"],
    },
)


class Activity(TypedDict):
    id: str
    session: str
    lane: NotRequired[str | None]
    item: str
    step: NotRequired[str | None]
    title: str
    state: Literal["running", "paused", "succeeded", "failed", "abandoned"]
    started_at: str
    ended_at: NotRequired[str | None]
    active_minutes: NotRequired[float | None]
    results: NotRequired[list[str]]


class ActivityPage(TypedDict):
    items: list[Activity]
    next_cursor: str | None


class ActivityStart(TypedDict):
    item: str
    title: str
    step: NotRequired[str]
    lane: NotRequired[str]
    session: NotRequired[str]


class ActivityTransition(TypedDict):
    event: Literal["pause", "resume", "succeed", "fail", "abandon"]
    reason: NotRequired[str]


class Agent(TypedDict):
    """One host acting for one person, or for an integrating system, on one device or connector (R46.9, D528). It is..."""

    capacity: NotRequired[int]
    id: str
    member: NotRequired[MemberRef | None]
    service_account: NotRequired[str | None]
    host_kind: str
    label: str
    created_at: NotRequired[str]
    version: int
    capabilities: NotRequired[list[str]]
    surfaces: NotRequired[list[str]]
    device: NotRequired[DeviceRef | None]


class AgentNotice(TypedDict):
    """A change of work the session's agent is consulted or informed on, read from the journal (ADR 0057)"""

    kind: Literal["consulted", "informed"]
    ref: str
    summary: str
    at: str


class AgentPage(TypedDict):
    items: list[Agent]
    next_cursor: str | None


class AgentRefServiceAccount(TypedDict):
    """The integrating system of a service account's agent, which names the member it acts for (R46.6)"""

    id: str
    name: str


class AgentRef(TypedDict):
    member: NotRequired[MemberRef | None]
    service_account: NotRequired[AgentRefServiceAccount | None]
    id: str
    host_kind: str
    label: NotRequired[str]
    device: NotRequired[DeviceRef | None]


class AgentUpdate(TypedDict):
    capacity: NotRequired[int]
    label: NotRequired[str]
    capabilities: NotRequired[list[str]]
    surfaces: NotRequired[list[str]]


class Approval(TypedDict):
    id: str
    target_kind: Literal["result", "step", "plan", "item"]
    target: str
    verdict: Literal["approved", "rejected"]
    covers_version: NotRequired[int | None]
    evidence: list[str]
    reason: NotRequired[AuthoredText | None]
    approver: Attribution
    self_approved_single_member: bool
    approver_wrote: ApproverWrote | None
    created_at: str


class ApprovalCreate(TypedDict):
    """The approver differs from the producing member and session (R33.6); rejections need a reason"""

    evidence: NotRequired[list[str]]
    reason: NotRequired[str]
    covers_version: NotRequired[int]
    session: NotRequired[str]


class ApproverInputs(TypedDict):
    """For the member a step approval request is addressed to (ADR 0032 decision 5); the request shows it between th..."""

    member: MemberRef
    inputs: int
    wrote_count: int
    wrote: list[ResultRef]
    produced: list[ResultRef]


class ApproverWroteInputsItem(TypedDict):
    result: ResultRef
    version: int


class ApproverWrote(TypedDict):
    """The inputs the approver wrote, as recorded with the approval (ADR 0032 decision 5); the inputs are those of A..."""

    count: int
    inputs: list[ApproverWroteInputsItem]


class ArchiveReason(TypedDict):
    reason: str


class AssigneeRefLane(TypedDict):
    id: str
    label: str


class AssigneeRef(TypedDict):
    """Who holds a role on a work item or a step (ADR 0044): one person, one team, one agent with its person, or a l..."""

    kind: Literal["person", "team", "agent", "lane"]
    member: MemberRef | None
    team: TeamRef | None
    agent: AgentRef | None
    lane: NotRequired[AssigneeRefLane | None]
    away_until: NotRequired[str | None]


class AssigneeWrite(TypedDict):
    """Exactly one holder; lane only for a step's responsible. An agent whose person may not work in the project ans..."""

    member: NotRequired[str]
    team: NotRequired[str]
    agent: NotRequired[str]
    lane: NotRequired[str]


class AssignmentChange(TypedDict):
    """A change of the RACI roles of one item or step (R54.2 to R54.6). Lanes are never consulted or informed; at mo..."""

    responsible: NotRequired[AssigneeWrite | None]
    accountable: NotRequired[str | None]
    consulted_add: NotRequired[list[AssigneeWrite]]
    consulted_remove: NotRequired[list[AssigneeWrite]]
    informed_add: NotRequired[list[AssigneeWrite]]
    informed_remove: NotRequired[list[AssigneeWrite]]
    reason: NotRequired[str]
    base_version: NotRequired[int]


class AssignmentResult(TypedDict):
    """The unit after the change (exactly one of item and step) and the warnings that never refuse it"""

    item: WorkItem | None
    step: Step | None
    warnings: list[ChangeWarning]


class AttributionLane(TypedDict):
    id: str
    label: str


class AttributionServiceAccount(TypedDict):
    id: str
    name: str


class Attribution(TypedDict):
    """member → agent → device → session (R1.2)"""

    surface: NotRequired[str | None]
    member: MemberRef | None
    agent: AgentRef | None
    device: DeviceRef | None
    session: SessionRef | None
    lane: NotRequired[AttributionLane | None]
    service_account: NotRequired[AttributionServiceAccount | None]
    on_behalf_of: NotRequired[MemberRef | None]
    trust: Trust
    at: str


class AuthoredText(TypedDict):
    """Free text written by a person or agent, with its author (R6.3)"""

    text: str
    author: MemberRef | None
    framed: NotRequired[str]


class AuthorizationStart(TypedDict):
    """The answer of startMyIdentityLink: the URL a first call issues, or {} for a replay"""

    authorization_url: NotRequired[str]


class AvailabilityNext(TypedDict):
    starts_on: str
    ends_on: str


class Availability(TypedDict):
    """Only to readers who share a team or a project with the person (R59.7, D152); notes never here"""

    away: bool
    until: str | None
    next: AvailabilityNext | None


class AwayPeriod(TypedDict):
    id: str
    member: MemberRef
    starts_on: str
    ends_on: str
    note: NotRequired[AuthoredText | None]
    created_at: str


class AwayPeriodCreate(TypedDict):
    """Calendar days in the person's time zone, ends_on not before starts_on, up to one year ahead; at most 20 futur..."""

    starts_on: str
    ends_on: str
    note: NotRequired[str]


class AwayPeriodPage(TypedDict):
    items: list[AwayPeriod]
    next_cursor: str | None


class BoardScope(TypedDict):
    kind: Literal["project", "initiative", "plan", "team", "mine"]
    id: str | None
    label: str


class Board(TypedDict):
    """A work board (R57, ADR 0045); every count and card covers only items the reader may see"""

    scope: BoardScope
    by: Literal["none", "person", "agent", "team", "plan", "milestone", "priority"]
    columns: list[BoardColumn]
    lanes: list[BoardLane]
    read_only: bool
    read_only_reason: NotRequired[Literal["archived_project", "as_of", "viewer"] | None]
    lane_moves: bool
    limits_version: NotRequired[int | None]
    generated_at: str


class BoardCardSource(TypedDict):
    """The item's main source, shown on the card's meta line with its kind (DESIGN.md, Work cards); null when the it..."""

    id: str
    kind: Literal["git", "documents", "folder", "dataset", "corpus", "uri"]
    name: str


class BoardCardPlan(TypedDict):
    """As WorkItem.plan: the plan that holds the item, null when none does and when the reader may not see it (R1.5,..."""

    id: str
    title: str


class BoardCardSteps(TypedDict):
    """For an item with a run, its steps done of counted"""

    done: int
    counted: int


class BoardCardMovesItem(TypedDict):
    event: Literal[
        "refine",
        "defer",
        "start",
        "release",
        "block",
        "unblock",
        "submit",
        "request_changes",
        "done",
        "cancel",
        "reopen",
    ]
    to: Literal["backlog", "ready", "in_progress", "blocked", "in_review", "done", "canceled"]
    needs_reason: bool


class BoardCard(TypedDict):
    id: str
    title: str
    type: str
    source: NotRequired[BoardCardSource | None]
    state: Literal["backlog", "ready", "in_progress", "blocked", "in_review", "done", "canceled"]
    responsible: AssigneeRef | None
    lock_holder: NotRequired[MemberRef | None]
    priority: Literal["high", "normal", "low"]
    due_date: NotRequired[str | None]
    overdue: bool
    due_after_milestone: NotRequired[bool]
    blocked_by: NotRequired[list[str]]
    milestone: NotRequired[MilestoneRef | None]
    plan: NotRequired[BoardCardPlan | None]
    labels: list[str]
    more_labels: int
    steps: NotRequired[BoardCardSteps | None]
    marks: list[ResultMark]
    take_requested: bool
    take_requested_by: NotRequired[MemberRef | None]
    rank: str
    version: int
    moves: list[BoardCardMovesItem]


class BoardCardPage(TypedDict):
    items: list[BoardCard]
    next_cursor: str | None


class BoardCell(TypedDict):
    state: Literal["backlog", "ready", "in_progress", "blocked", "in_review", "done", "canceled"]
    count: int
    lane_limit: NotRequired[int | None]
    over_limit: bool
    cards: list[BoardCard]
    next_cursor: str | None


class BoardColumn(TypedDict):
    state: Literal["backlog", "ready", "in_progress", "blocked", "in_review", "done", "canceled"]
    label: str
    count: int
    limit: int | None
    lane_limit: NotRequired[int | None]
    over_limit: bool


class BoardLane(TypedDict):
    key: str
    kind: Literal["all", "unassigned", "person", "agent", "team", "plan", "milestone", "priority"]
    label: str
    holder: NotRequired[AssigneeRef | None]
    load: NotRequired[Load | None]
    cells: list[BoardCell]


class BoardLimitsScope(TypedDict):
    kind: Literal["project", "plan", "team"]
    id: str


class BoardLimitsColumnsItem(TypedDict):
    state: Literal["backlog", "ready", "in_progress", "blocked", "in_review", "done"]
    limit: int
    lane_limit: NotRequired[int | None]


class BoardLimits(TypedDict):
    scope: BoardLimitsScope
    columns: list[BoardLimitsColumnsItem]
    version: int


class BoardLimitsPutColumnsItem(TypedDict):
    state: Literal["backlog", "ready", "in_progress", "blocked", "in_review", "done"]
    limit: int
    lane_limit: NotRequired[int | None]


class BoardLimitsPut(TypedDict):
    columns: list[BoardLimitsPutColumnsItem]
    base_version: NotRequired[int]


class BoardMoveBoard(TypedDict):
    """The board the move is made on, whose WIP limits apply; the item's project by default"""

    kind: Literal["project", "plan", "team"]
    id: str


class BoardMove(TypedDict):
    """One move, applied whole or refused whole (R57.7, EC-100); at most one of after and before. Lanes by plan, mil..."""

    event: NotRequired[
        Literal[
            "refine",
            "defer",
            "start",
            "release",
            "block",
            "unblock",
            "submit",
            "request_changes",
            "done",
            "cancel",
            "reopen",
        ]
    ]
    reason: NotRequired[str]
    responsible: NotRequired[AssigneeWrite | None]
    assignment_reason: NotRequired[str]
    after: NotRequired[str]
    before: NotRequired[str]
    board: NotRequired[BoardMoveBoard]
    session: NotRequired[str]
    base_version: NotRequired[int]


class Briefing(TypedDict):
    session: str
    project: NotRequired[str | None]
    coordinated: bool
    text: str
    pending_handoffs: list[Handoff]
    note_current_state: NotRequired[AuthoredText | None]
    now_items: list[WorkItem]
    locked_by_others: list[WorkItem]
    live_sessions: list[Session]
    claims_by_others: list[Conflict]
    lessons: list[LessonRecall]
    recent_decisions: NotRequired[list[Decision]]
    accepted_handoffs: NotRequired[list[Handoff]]
    adopted_claims: NotRequired[list[Claim]]
    agent_notices: NotRequired[list[AgentNotice]]
    counts: dict[str, object]
    ttl_ms: NotRequired[Literal[30000]]


class BrokerConfiguration(TypedDict):
    """OpenID Provider metadata of the broker (OpenID Connect Discovery 1.0), for one client (ADR 0049)"""

    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    response_types_supported: list[Literal["code"]]
    subject_types_supported: list[Literal["public"]]
    id_token_signing_alg_values_supported: list[Literal["ES256"]]
    code_challenge_methods_supported: list[Literal["S256"]]
    token_endpoint_auth_methods_supported: NotRequired[list[Literal["client_secret_basic"]]]
    grant_types_supported: NotRequired[list[Literal["authorization_code"]]]
    scopes_supported: NotRequired[list[Literal["openid"]]]
    claims_supported: NotRequired[list[Literal["iss", "sub", "aud", "exp", "iat", "nonce", "auth_time", "org"]]]
    authorization_response_iss_parameter_supported: NotRequired[Literal[True]]


class BrokerTokenRequest(TypedDict):
    grant_type: Literal["authorization_code"]
    code: str
    redirect_uri: str
    code_verifier: str
    client_id: NotRequired[Literal["baton-broker"]]


class BrokerTokenResponse(TypedDict):
    access_token: str
    token_type: Literal["Bearer"]
    expires_in: Literal[60]
    id_token: str
    scope: NotRequired[Literal["openid"]]


class Calibration(TypedDict):
    """R28.9 with the 3-person minimum of D21"""

    project: NotRequired[str | None]
    kind_of_work: NotRequired[str | None]
    runs_counted: int
    median_ratio: NotRequired[float | None]
    suggested_minutes: NotRequired[int | None]
    suppressed: NotRequired[Literal["fewer than 3 people"] | None]


class Chain(TypedDict):
    id: str
    kind: Literal["organization", "project", "initiative"]
    project: NotRequired[str | None]
    initiative: NotRequired[str | None]
    head_seq: int
    head_hash: str
    first_retained_seq: int
    latest_checkpoint: NotRequired[Checkpoint | None]


class ChainPage(TypedDict):
    items: list[Chain]
    next_cursor: str | None


class ChangeWarning(TypedDict):
    """A warning that never refuses the change (R57.6, R59.5)"""

    code: Literal["over_capacity", "over_wip_limit", "due_after_milestone", "person_away"]
    text: str


class ChangelogChangeOverCapacity(TypedDict):
    """item.assigned: the new responsible was at or over capacity (R54.5)"""

    open: int
    capacity: int


class ChangelogChangeWip(TypedDict):
    """item.transitioned: the move went over the column's WIP limit (D140)"""

    limit: int
    count: int


ChangelogChange = TypedDict(
    "ChangelogChange",
    {
        "version": NotRequired["int | None"],
        "event": NotRequired["str"],
        "from": NotRequired["str"],
        "to": NotRequired["str"],
        "changed": NotRequired["list[str]"],
        "via": NotRequired[
            "Literal['assign', 'update', 'delegate', 'take', 'team_take', 'board', 'distribution', 'hand_back', 'handoff'] | None"
        ],
        "assignee_from": NotRequired["AssigneeRef | None"],
        "assignee_to": NotRequired["AssigneeRef | None"],
        "over_capacity": NotRequired["ChangelogChangeOverCapacity"],
        "wip": NotRequired["ChangelogChangeWip"],
        "merge_commit": NotRequired["str"],
        "pull_request": NotRequired["str"],
    },
)


class ChangelogEntry(TypedDict):
    version: NotRequired[int | None]
    at: str
    attribution: Attribution
    type: str
    change: ChangelogChange
    reason: NotRequired[AuthoredText | None]
    original_time: NotRequired[str | None]
    original_actor: NotRequired[str | None]
    entry: str


class ChangelogEntryPage(TypedDict):
    items: list[ChangelogEntry]
    next_cursor: str | None


class CheckCreate(TypedDict):
    """command is required for kind tests and ci, and holds the kind key otherwise"""

    command: NotRequired[str]
    outcome: Literal["passed", "partial", "failed"]
    output_sha256: NotRequired[str]
    summary: NotRequired[str]
    session: NotRequired[str]
    kind: NotRequired[str]
    kind_ref: NotRequired[object]
    evidence: NotRequired[dict[str, object]]


class CheckRequest(TypedDict):
    """Paths (with source or project and branch) or other resources"""

    source: NotRequired[str]
    project: NotRequired[str]
    branch: NotRequired[str]
    mode: NotRequired[Literal["exclusive", "shared", "intent"]]
    paths: NotRequired[list[str]]
    resources: NotRequired[list[ResourceRef]]
    held_tokens: NotRequired[list[HeldToken]]
    session: NotRequired[str]
    auto_claim: NotRequired[bool]
    own_branch: NotRequired[str]


class CheckResultResultsItem(TypedDict):
    path: NotRequired[str | None]
    resource: NotRequired[ResourceRef | None]
    status: Literal["ok", "held", "conflict", "listed", "exempt", "not_coordinated", "no_claim_required"]
    conflicts: list[Conflict]
    granted: NotRequired[HeldToken | None]


class CheckResult(TypedDict):
    results: list[CheckResultResultsItem]
    lost: list[LostClaim]
    decision: Literal["allow", "warn", "deny"]
    enforcement: Literal["advise", "enforce"]
    text: str


class CheckpointSignature(TypedDict):
    algorithm: Literal["ed25519"]
    key_ref: str
    value: str


class Checkpoint(TypedDict):
    id: str
    chain: str
    reason: Literal["hourly", "count", "retention", "export", "import"]
    body: dict[str, object]
    digest: str
    signature: NotRequired[CheckpointSignature | None]
    sink_ref: NotRequired[str | None]
    issued_at: str


class CheckpointCreate(TypedDict):
    note: str
    session: NotRequired[str]


class CheckpointPage(TypedDict):
    items: list[Checkpoint]
    next_cursor: str | None


class Citation(TypedDict):
    id: str
    ordinal: int
    uri: NotRequired[str | None]
    doi: NotRequired[str | None]
    result: NotRequired[str | None]
    part: NotRequired[PartSelector | None]
    retrieved_at: str
    etag: NotRequired[str | None]
    last_modified: NotRequired[str | None]
    quote: NotRequired[TextQuoteSelector | None]
    quote_sha256: str
    archive_url: NotRequired[str | None]
    archive_datetime: NotRequired[str | None]
    latest_check: NotRequired[Literal["unchanged", "changed", "gone", "unreachable"] | None]
    latest_check_at: NotRequired[str | None]


class CitationCreate(TypedDict):
    """Exactly one of uri, doi and result"""

    uri: NotRequired[str]
    doi: NotRequired[str]
    result: NotRequired[str]
    part: NotRequired[PartSelector]
    retrieved_at: str
    etag: NotRequired[str]
    last_modified: NotRequired[str]
    selector: TextQuoteSelector
    quote_sha256: NotRequired[str]
    archive_url: NotRequired[str]
    archive_datetime: NotRequired[str]


class ClaimSource(TypedDict):
    """The source the claimed resource belongs to, as BoardCard.source: a path claim's git or folder source, a docum..."""

    id: str
    kind: Literal["git", "documents", "folder", "dataset", "corpus", "uri"]
    name: str


class Claim(TypedDict):
    requested_at: NotRequired[str | None]
    id: str
    resource: ResourceRef
    resource_key: str
    source: NotRequired[ClaimSource | None]
    mode: Literal["exclusive", "shared", "intent"]
    state: Literal["waiting", "granted", "released", "expired", "transferred", "broken", "denied"]
    lease_class: Literal["session", "member", "parked", "connector"]
    holder: HolderSummary
    parked_from_handoff: NotRequired[str | None]
    reason: NotRequired[AuthoredText | None]
    fencing_token: NotRequired[int | None]
    granted_at: NotRequired[str | None]
    lease_end: NotRequired[Seconds | None]
    hold_until: NotRequired[Seconds | None]
    queue_position: NotRequired[int | None]
    queue_length: int
    wait_until: NotRequired[str | None]
    linked_branch: NotRequired[str | None]
    carried_by: NotRequired[str | None]
    ended_at: NotRequired[str | None]
    ended_reason: NotRequired[str | None]
    successor: NotRequired[str | None]
    auto: bool
    project: NotRequired[str | None]
    enforcement: NotRequired[Literal["enforced", "advisory"]]


class ClaimBreak(TypedDict):
    reason: str
    confirm_active: NotRequired[bool]


class ClaimOutcome(TypedDict):
    outcome: Literal["granted", "renewed", "covered", "upgraded", "waiting", "denied", "advised"]
    claim: Claim
    conflicts: list[Conflict]
    listed: list[Conflict]
    options: list[Literal["wait", "request_handoff", "pick_other_work"]]
    would_be_position: NotRequired[int | None]
    text: str


class ClaimPage(TypedDict):
    items: list[Claim]
    next_cursor: str | None


class ClaimRequest(TypedDict):
    resource: ResourceRef
    mode: Literal["exclusive", "shared", "intent"]
    reason: NotRequired[str]
    wait: NotRequired[bool]
    wait_minutes: NotRequired[int]
    session: NotRequired[str]
    lane: NotRequired[str]


class ClaimTokenBody(TypedDict):
    fencing_token: int


class ClaimsMap(TypedDict):
    next_cursor: NotRequired[str | None]
    project: str
    source: str
    root: str
    root_claims: NotRequired[list[ClaimsMapClaim]]
    nodes: list[ClaimsMapNode]
    built_from: Literal["claims and journaled paths of the last 30 days"]


class ClaimsMapClaim(TypedDict):
    """A claim on the claims map, on a node or over its root"""

    claim: str
    mode: str
    holder: HolderSummary
    lease_end: Seconds
    queue_length: int


class ClaimsMapNode(TypedDict):
    recently_touched_by: NotRequired[Attribution | None]
    path: str
    kind: Literal["dir", "file", "pattern"]
    claims: list[ClaimsMapClaim]
    recently_touched_at: NotRequired[str | None]
    children: int


class CloudEvent(TypedDict):
    """CloudEvents 1.0 structured event (contracts/events.md)"""

    specversion: Literal["1.0"]
    id: str
    source: str
    type: str
    subject: NotRequired[str]
    time: str
    datacontenttype: NotRequired[Literal["application/json"]]
    dataschema: NotRequired[str]
    batonchain: NotRequired[str | None]
    batonseq: NotRequired[int | None]
    batontrust: NotRequired[str | None]
    batonposition: NotRequired[int | None]
    data: dict[str, object]


class CommentMentionsItem(TypedDict):
    member: NotRequired[MemberRef | None]
    team: NotRequired[str | None]


class Comment(TypedDict):
    id: str
    item: str
    text: AuthoredText
    attribution: Attribution
    mentions: NotRequired[list[CommentMentionsItem]]
    created_at: str
    edited_at: NotRequired[str | None]
    deleted: bool
    version: int


class CommentPage(TypedDict):
    items: list[Comment]
    next_cursor: str | None


class CommentWrite(TypedDict):
    """Mentions are written @member-handle or @team-name and resolved at write time to ids (the mentions list). A me..."""

    text: str
    base_version: NotRequired[int]


class ConflictParkedProject(TypedDict):
    """For a parked claim, the project whose next session of the holder member takes it, so the text reads "parked f..."""

    id: str
    name: str


class ConflictCarriedBy(TypedDict):
    """A claim a pending handoff carries: it waits for the handoff's receiver until the handoff is answered or expir..."""

    handoff: str
    receiver: str | None


class Conflict(TypedDict):
    """One conflicting or listed claim (R6.1)"""

    claim: str
    holder: HolderSummary
    mode: Literal["exclusive", "shared", "intent"]
    patterns: list[str]
    reason: NotRequired[AuthoredText | None]
    granted_at: str
    lease_end: Seconds
    lease_class: NotRequired[Literal["session", "member", "parked", "connector"]]
    queue_length: int
    parked_project: NotRequired[ConflictParkedProject | None]
    overlap: NotRequired[Literal["certain", "possible"]]
    carried_by: NotRequired[ConflictCarriedBy | None]


class ConnectorTokenCreate(TypedDict):
    """A Claude connector header token (kind connector, 30 days, no rotation, one connector device)"""

    name: str
    scopes: list[Literal["read", "claims", "work", "plans", "ledger", "handoffs", "inbox", "journal:read"]]
    project_ids: NotRequired[list[str]]


class CorpusEntry(TypedDict):
    id: str
    uri: NotRequired[str | None]
    result: NotRequired[str | None]
    title: str
    retrieved_at: str
    added_in_version: int
    removed_in_version: NotRequired[int | None]
    added_by: Attribution
    added_at: str


class CorpusEntryCreate(TypedDict):
    """Exactly one of uri and result (a document version)"""

    uri: NotRequired[str]
    result: NotRequired[str]
    title: str
    retrieved_at: str


class CorpusEntryPage(TypedDict):
    items: list[CorpusEntry]
    corpus_version: int
    next_cursor: str | None


class Criterion(TypedDict):
    text: AuthoredText
    checked: bool


class CriterionWrite(TypedDict):
    text: str
    checked: NotRequired[bool]


CspReportCspReport = TypedDict(
    "CspReportCspReport",
    {
        "document-uri": NotRequired["str"],
        "effective-directive": NotRequired["str"],
        "violated-directive": NotRequired["str"],
        "disposition": NotRequired["Literal['enforce', 'report']"],
        "blocked-uri": NotRequired["str"],
        "source-file": NotRequired["str"],
        "line-number": NotRequired["int"],
        "column-number": NotRequired["int"],
        "status-code": NotRequired["int"],
    },
)


CspReport = TypedDict("CspReport", {"csp-report": "CspReportCspReport"})


class DataRequest(TypedDict):
    id: str
    kind: Literal["export", "erasure"]
    member: MemberRef
    state: Literal["requested", "approved", "running", "completed", "refused", "failed"]
    due_at: str
    completed_at: NotRequired[str | None]
    download_until: NotRequired[str | None]
    downloaded_at: NotRequired[str | None]
    created_at: str


class DataRequestCreate(TypedDict):
    """member defaults to the caller"""

    kind: Literal["export", "erasure"]
    member: NotRequired[str]
    reason: NotRequired[str]


class DataRequestLink(TypedDict):
    url: str
    expires_at: str


class DataRequestPage(TypedDict):
    items: list[DataRequest]
    next_cursor: str | None


class DatasetRefPartitionItem(TypedDict):
    key: str
    value: str


class DatasetRef(TypedDict):
    """An OpenLineage dataset name with an optional partition (ADR 0031); never credentials (R42.5)"""

    namespace: str
    name: str
    partition: NotRequired[list[DatasetRefPartitionItem]]


class Decide(TypedDict):
    chosen: Literal["A", "B", "C", "D"]
    reason: NotRequired[str]
    base_version: NotRequired[int]


class DecisionOptionsItem(TypedDict):
    letter: Literal["A", "B", "C", "D"]
    text: str
    author: NotRequired[MemberRef | None]
    framed: NotRequired[str]


class Decision(TypedDict):
    id: str
    run: NotRequired[str | None]
    project: NotRequired[str | None]
    initiative: NotRequired[str | None]
    question: AuthoredText
    options: list[DecisionOptionsItem]
    recommended: Literal["A", "B", "C", "D"]
    mode: Literal["auto", "guided"]
    addressee: NotRequired[MemberRef | None]
    state: Literal["open", "taken", "withdrawn"]
    chosen: NotRequired[Literal["A", "B", "C", "D"] | None]
    automatic: bool
    decided_by: NotRequired[MemberRef | None]
    decided_at: NotRequired[str | None]
    approves_steps: NotRequired[list[str]]
    due_at: str | None
    created_at: str
    version: int


class DecisionCreateOptionsItem(TypedDict):
    letter: Literal["A", "B", "C", "D"]
    text: str


class DecisionCreate(TypedDict):
    """mode defaults to the run's mode; auto takes the recommendation at once (R28.7)"""

    run: NotRequired[str]
    project: NotRequired[str]
    initiative: NotRequired[str]
    question: str
    options: list[DecisionCreateOptionsItem]
    recommended: Literal["A", "B", "C", "D"]
    mode: NotRequired[Literal["auto", "guided"]]
    addressee: NotRequired[str]
    approves_steps: NotRequired[list[str]]
    due_at: NotRequired[str]


class DecisionPage(TypedDict):
    items: list[Decision]
    next_cursor: str | None


class Delegation(TypedDict):
    id: str
    member: MemberRef
    service_account: str
    scopes: list[
        Literal[
            "read", "claims", "work", "plans", "ledger", "handoffs", "inbox", "journal:read", "journal:export", "import"
        ]
    ]
    projects: list[str]
    expires_at: str
    revoked_at: NotRequired[str | None]


class DelegationCreate(TypedDict):
    service_account: str
    scopes: list[
        Literal[
            "read", "claims", "work", "plans", "ledger", "handoffs", "inbox", "journal:read", "journal:export", "import"
        ]
    ]
    projects: list[str]
    expires_in_days: int


class DelegationPage(TypedDict):
    items: list[Delegation]
    next_cursor: str | None


class DeliveryPolicyScope(TypedDict):
    project: NotRequired[str | None]
    initiative: NotRequired[str | None]


class DeliveryPolicy(TypedDict):
    scope: DeliveryPolicyScope
    version: int
    document: dict[str, object]
    sha256: str
    reason: NotRequired[AuthoredText]
    imported: NotRequired[bool]
    created_at: str


class DeliveryPolicyPut(TypedDict):
    document: dict[str, object]
    base_version: NotRequired[int]
    reason: str


class Dependency(TypedDict):
    blocker: str
    blocked: str
    blocker_state: Literal["backlog", "ready", "in_progress", "blocked", "in_review", "done", "canceled"]
    created_at: NotRequired[str]


class DependencyCreate(TypedDict):
    blocker: str


class Device(TypedDict):
    id: str
    member: NotRequired[MemberRef | None]
    kind: Literal["local", "cloud", "connector"]
    name: str
    platform: NotRequired[Literal["macos", "windows", "linux", "cloud", "connector"] | None]
    os_version: NotRequired[str | None]
    connector_host: NotRequired[str | None]
    runner_platform: NotRequired[str | None]
    status: Literal["active", "lost", "revoked"]
    created_at: NotRequired[str]
    last_seen_at: NotRequired[str | None]
    version: int


class DeviceApproval(TypedDict):
    user_code: str
    approve: bool
    device_name: NotRequired[str]


class DeviceApprovalView(TypedDict):
    state: NotRequired[Literal["pending", "approved", "denied", "expired", "used"]]
    used_at: NotRequired[str | None]
    locked: NotRequired[bool]
    user_code: str
    device_name: str
    platform: str
    ip_country: NotRequired[str | None]
    created_at: str
    expires_at: str
    reuses_device: NotRequired[Device | None]
    purpose: NotRequired[Literal["device", "admin"]]


class DeviceCodeRequest(TypedDict):
    """RFC 8628 device authorization request (form-encoded)"""

    client_id: Literal["baton-cli"]
    device_name: str
    platform: Literal["macos", "windows", "linux"]
    os_version: NotRequired[str]
    install_id_hash: str
    organization: NotRequired[str]
    purpose: NotRequired[Literal["device", "admin"]]


class DeviceCodeResponse(TypedDict):
    device_code: str
    user_code: str
    verification_uri: str
    verification_uri_complete: NotRequired[str]
    expires_in: int
    interval: int


class DevicePage(TypedDict):
    items: list[Device]
    next_cursor: str | None


class DeviceRef(TypedDict):
    id: NotRequired[str | None]
    name: str
    kind: Literal["local", "cloud", "connector", "web_console"]
    platform: NotRequired[str | None]


class DeviceRevoke(TypedDict):
    lost: NotRequired[bool]
    reason: str


class DeviceTokenRequest(TypedDict):
    grant_type: Literal["urn:ietf:params:oauth:grant-type:device_code"]
    device_code: str
    client_id: Literal["baton-cli"]


class DeviceTokenResponseOrganization(TypedDict):
    id: str
    slug: str
    name: str


class DeviceTokenResponse(TypedDict):
    access_token: str
    token_type: Literal["Bearer"]
    expires_in: int
    token_kind: NotRequired[Literal["device", "admin"]]
    device: Device
    organization: DeviceTokenResponseOrganization


class DeviceUpdate(TypedDict):
    name: str


class DistributionApplyChangesItem(TypedDict):
    unit: str
    responsible: AssigneeWrite


class DistributionApply(TypedDict):
    basis: DistributionBasis
    changes: list[DistributionApplyChangesItem]
    reason: str


class DistributionBasis(TypedDict):
    position: int
    by: list[Literal["hand", "capability", "load"]]
    reassign_not_started: bool
    inputs_sha256: str


class DistributionPreview(TypedDict):
    plan: str
    basis: DistributionBasis
    units: list[DistributionUnit]
    remaining: int
    message: str | None
    can_apply: bool


class DistributionResult(TypedDict):
    distribution: str
    applied: int
    units: list[WorkUnit]
    warnings: list[ChangeWarning]


class DistributionUnitCandidatesItem(TypedDict):
    holder: AssigneeRef
    free_capacity: int
    load: Load


class DistributionUnit(TypedDict):
    unit: WorkUnit
    current: AssigneeRef | None
    proposed: AssigneeRef | None
    why: str
    offered: bool
    candidates: list[DistributionUnitCandidatesItem]


class DocumentAlias(TypedDict):
    id: str
    source: str
    uri: str
    provider_id: str
    reported_by: Attribution
    created_at: str


class DocumentAliasCreate(TypedDict):
    uri: str
    provider_id: str


class DocumentAliasPage(TypedDict):
    items: list[DocumentAlias]
    next_cursor: str | None


class EstimatesReportRowsItem(TypedDict):
    ref: str
    kind_of_work: NotRequired[str | None]
    estimate_minutes: NotRequired[int | None]
    actual_minutes: NotRequired[float | None]
    ratio: NotRequired[float | None]
    suppressed: NotRequired[str | None]


class EstimatesReport(TypedDict):
    """Estimates against actuals (R36.3) for one calendar month, as accountingEstimates builds them. Rows, in this o..."""

    scope: str
    rows: list[EstimatesReportRowsItem]
    month: NotRequired[str]
    final_from: NotRequired[str]


class Finding(TypedDict):
    result: Result
    statement: AuthoredText
    confidence: NotRequired[Literal["low", "medium", "high"] | None]
    topic: NotRequired[str | None]
    citations: list[Citation]
    used_by: list[str]


class FindingCreate(TypedDict):
    statement: str
    confidence: NotRequired[Literal["low", "medium", "high"]]
    topic: NotRequired[str]
    citations: list[CitationCreate]
    kind_ref: NotRequired[object]
    project: NotRequired[str]
    item: NotRequired[str]
    step: NotRequired[str]
    activity: NotRequired[str]
    session: NotRequired[str]


class FindingPage(TypedDict):
    items: list[Finding]
    next_cursor: str | None


class GitEventRepo(TypedDict):
    remote: str
    branch: str
    head: NotRequired[str]


class GitEventSessionHint(TypedDict):
    session: NotRequired[str | None]
    host_kind: NotRequired[str | None]
    host_session_id: NotRequired[str | None]


class GitEventPathsItem(TypedDict):
    path: str
    op: Literal["modify", "create", "delete", "move_from", "move_to"]


class GitEventCommit(TypedDict):
    sha: str
    parents: list[str]
    author_email_sha256: NotRequired[str]


class GitEventPush(TypedDict):
    """push.intent only (contracts/hooks.md "Pushed commits"): the ref being pushed and its commits"""

    remote_ref: NotRequired[str]
    commits: NotRequired[list[str]]


class GitEventBatch(TypedDict):
    index: int
    count: int


class GitEventClient(TypedDict):
    time: NotRequired[str]
    idempotency_key: str


class GitEvent(TypedDict):
    v: Literal[1]
    event: Literal["commit.intent", "commit.done", "push.intent"]
    repo: GitEventRepo
    session_hint: NotRequired[GitEventSessionHint]
    paths: list[GitEventPathsItem]
    held_tokens: NotRequired[list[HeldToken]]
    commit: NotRequired[GitEventCommit | None]
    push: NotRequired[GitEventPush | None]
    batch: GitEventBatch
    client: GitEventClient


class GroupMapping(TypedDict):
    id: str
    group: str
    group_name: NotRequired[str | None]
    team: TeamRef
    role: Literal["member", "lead"]


class GroupMappingPut(TypedDict):
    group: str
    group_name: NotRequired[str | None]
    team: str
    role: Literal["member", "lead"]


class GroupMappings(TypedDict):
    items: list[GroupMapping]
    groups_supported: bool
    note: NotRequired[str | None]
    version: int


class GroupMappingsPut(TypedDict):
    items: list[GroupMappingPut]
    reason: SignInReasonText


class HandoffReceiverTeam(TypedDict):
    id: str
    name: str


class HandoffReceiver(TypedDict):
    kind: Literal["session", "member", "next_session", "agent", "team"]
    member: NotRequired[MemberRef | None]
    session: NotRequired[str | None]
    agent: NotRequired[AgentRef | None]
    team: NotRequired[HandoffReceiverTeam | None]


class HandoffContext2(TypedDict):
    current_state: NotRequired[AuthoredText | None]
    next_steps: NotRequired[AuthoredText | None]
    decisions: NotRequired[AuthoredText | None]
    open_questions: NotRequired[AuthoredText | None]
    gotchas: NotRequired[AuthoredText | None]


class Handoff(TypedDict):
    id: str
    project: NotRequired[str | None]
    sender: Attribution
    sender_kind: Literal["session", "member", "agent", "team"]
    receiver: HandoffReceiver
    state: Literal["proposed", "acknowledged", "accepted", "declined", "expired", "withdrawn"]
    claims: list[Claim]
    items: list[str]
    runs: list[str]
    context: HandoffContext2
    evidence: list[ItemLink]
    expires_at: Seconds
    acknowledged_at: NotRequired[str | None]
    decided_at: NotRequired[str | None]
    decided_by: NotRequired[MemberRef | None]
    accepting_session: NotRequired[str | None]
    claims_parked_until: NotRequired[str | None]
    decline_reason: NotRequired[AuthoredText | None]
    created_at: str
    version: int


class HandoffAccept(TypedDict):
    """Where the claims go (each claim its own default, D96). The sessions that may receive them are the accepting m..."""

    park: NotRequired[bool]
    session: NotRequired[str]


class HandoffContext(TypedDict):
    """Together at most 20,000 characters (R35.1)"""

    current_state: NotRequired[str]
    next_steps: NotRequired[str]
    decisions: NotRequired[str]
    open_questions: NotRequired[str]
    gotchas: NotRequired[str]


class HandoffCreateReceiver(TypedDict):
    kind: Literal["session", "member", "next_session", "agent", "team"]
    member: NotRequired[str]
    session: NotRequired[str]
    agent: NotRequired[str]
    team: NotRequired[str]


class HandoffCreate(TypedDict):
    """accept_now: a handoff between two sessions of the same member is accepted at once (R35.10)"""

    receiver: HandoffCreateReceiver
    project: NotRequired[str]
    claims: NotRequired[list[HeldToken]]
    items: NotRequired[list[str]]
    runs: NotRequired[list[str]]
    context: HandoffContext
    evidence: NotRequired[list[ItemLink]]
    window_hours: NotRequired[int]
    session: NotRequired[str]
    accept_now: NotRequired[bool]


class HandoffDecline(TypedDict):
    reason: str


class HandoffPage(TypedDict):
    items: list[Handoff]
    next_cursor: str | None


class Heartbeat(TypedDict):
    place: NotRequired[WorkPlaceWrite]
    activity: NotRequired[bool]
    branch: NotRequired[str]
    turn_started_at: NotRequired[str]


class HeartbeatResult(TypedDict):
    state: str
    lease_end: Seconds
    pending_notices: int


class HeldToken(TypedDict):
    claim: str
    fencing_token: int


class HolderSummary(TypedDict):
    member: MemberRef | None
    your_other_session: bool
    agent: NotRequired[AgentRef | None]
    device: NotRequired[DeviceRef | None]
    session: NotRequired[SessionRef | None]


class HookAnswerGrantedItem(TypedDict):
    path: str
    claim: str
    fencing_token: int
    mode: str


class HookAnswerSession(TypedDict):
    id: str
    state: str
    lease_end: Seconds


class HookAnswer(TypedDict):
    decision: Literal["allow", "warn", "deny"]
    text: str
    conflicts: list[Conflict]
    options: list[Literal["wait", "request_handoff", "pick_other_work"]]
    granted: list[HookAnswerGrantedItem]
    lost: list[LostClaim]
    notices: list[Notice]
    lessons: list[LessonRecall]
    session: HookAnswerSession | None
    policy: PolicySubset | None
    coordinated: bool


class HookEventHost(TypedDict):
    kind: Literal["claude-code", "codex", "unknown"]
    version: NotRequired[str | None]
    detected_by: Literal["payload", "environment", "declared"]
    event_name: str
    session_id: str
    agent_id: NotRequired[str | None]
    agent_type: NotRequired[str | None]
    tool_use_id: NotRequired[str | None]
    turn_id: NotRequired[str | None]
    source: NotRequired[str | None]
    permission_mode: NotRequired[str | None]
    model: NotRequired[str | None]
    cloud: NotRequired[bool]


class HookEventRepo(TypedDict):
    remote: NotRequired[str | None]
    branch: NotRequired[str | None]
    head: NotRequired[str | None]
    path: NotRequired[str | None]


class HookEventTool(TypedDict):
    name: str
    kind: Literal["modify", "create", "delete", "move", "notebook", "patch"]


class HookEventPathsItem(TypedDict):
    path: str
    op: Literal["modify", "create", "delete", "move_from", "move_to"]
    is_dir: NotRequired[bool]


HookEventDoneMovesItem = TypedDict("HookEventDoneMovesItem", {"from": "str", "to": "str"})


class HookEventDone(TypedDict):
    outcome: Literal["ok", "error"]
    duration_ms: NotRequired[int]
    content_hashes: NotRequired[dict[str, object]]
    moves: NotRequired[list[HookEventDoneMovesItem]]


class HookEventUsage(TypedDict):
    model: NotRequired[str | None]
    input_tokens: NotRequired[int | None]
    output_tokens: NotRequired[int | None]


class HookEventClient(TypedDict):
    seq: int
    time: NotRequired[str]
    idempotency_key: str
    outage: NotRequired[bool]


class HookEvent(TypedDict):
    """The canonical hook event (contracts/hooks.md)"""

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
    host: HookEventHost
    repo: NotRequired[HookEventRepo | None]
    tool: NotRequired[HookEventTool | None]
    paths: NotRequired[list[HookEventPathsItem]]
    outside_count: NotRequired[int]
    unknown_keys: NotRequired[list[str]]
    held_tokens: NotRequired[list[HeldToken]]
    done: NotRequired[HookEventDone | None]
    usage: NotRequired[HookEventUsage | None]
    client: HookEventClient


class IdentityLink(TypedDict):
    id: str
    member: MemberRef
    provider: str
    state: Literal["open", "used", "revoked", "expired"]
    url: str
    created_by: MemberRef
    created_at: str
    expires_at: str
    used_at: NotRequired[str | None]


class IdentityLinkPage(TypedDict):
    items: list[IdentityLink]
    next_cursor: str | None


class IdentityLinksCreate(TypedDict):
    """Exactly one of members and all_unlinked (true), else 422"""

    members: NotRequired[list[str]]
    all_unlinked: NotRequired[bool]
    reason: SignInReasonText


class IdentityLinksCreatedSkippedItem(TypedDict):
    member: MemberRef
    reason: Literal["has_open_link", "not_active"]


class IdentityLinksCreated(TypedDict):
    items: list[IdentityLink]
    skipped: list[IdentityLinksCreatedSkippedItem]


class IdentityProvider(TypedDict):
    id: str
    kind: IdentityProviderKind
    name: str
    status: Literal["off", "on", "removed"]
    settings: IdentityProviderSettings
    staged: IdentityProviderSettings | None
    staged_at: NotRequired[str | None]
    last_test: IdentityProviderTestSummary | None
    turn_on_until: NotRequired[str | None]
    callback_uri: str
    turned_on_at: NotRequired[str | None]
    created_at: str
    version: int


class IdentityProviderCreate(TypedDict):
    """Each kind needs its own field (entra_id tenant_id, google_workspace workspace_domain, oidc issuer) and refuse..."""

    kind: IdentityProviderKind
    name: str
    tenant_id: NotRequired[str]
    workspace_domain: NotRequired[str]
    issuer: NotRequired[str]
    client_id: str
    client_secret: str
    client_secret_ends_on: NotRequired[str | None]
    groups_from: NotRequired[Literal["groups", "roles", "claim", "none"]]
    groups_claim: NotRequired[str | None]
    reason: SignInReasonText


class IdentityProviderPage(TypedDict):
    items: list[IdentityProvider]
    next_cursor: str | None


class IdentityProviderSettings(TypedDict):
    issuer: str
    tenant_id: NotRequired[str | None]
    workspace_domain: NotRequired[str | None]
    client_id: str
    client_secret: SecretSummary
    groups_from: Literal["groups", "roles", "claim", "none"]
    groups_claim: NotRequired[str | None]


class IdentityProviderTestStepsItem(TypedDict):
    step: Literal["discovery", "keys", "sign_in", "token", "id_token", "claims"]
    outcome: Literal["passed", "failed", "skipped"]
    message: NotRequired[str | None]
    provider_code: NotRequired[str | None]


class IdentityProviderTestArrived(TypedDict):
    """What the provider sent; deleted 24 hours after the test (personal data of the admin)"""

    issuer: str
    subject: str
    email: NotRequired[str | None]
    email_verified: bool
    name: NotRequired[str | None]
    groups: NotRequired[list[str] | None]
    groups_overage: NotRequired[bool]
    hosted_domain: NotRequired[str | None]
    second_factor: NotRequired[bool | None]


class IdentityProviderTestWouldTeamsItem(TypedDict):
    team: TeamRef
    role: Literal["member", "lead"]


class IdentityProviderTestWould(TypedDict):
    """What baton would do with this sign-in; the test itself signs in and links nobody"""

    link_to: MemberRef | None
    join: NotRequired[Literal["invitation", "domain", "group", "nobody", "link_required"] | None]
    teams: list[IdentityProviderTestWouldTeamsItem]


class IdentityProviderTest(TypedDict):
    id: str
    provider: str
    of: Literal["live", "staged"]
    state: Literal["waiting_for_sign_in", "passed", "failed", "expired"]
    authorization_url: NotRequired[str | None]
    steps: list[IdentityProviderTestStepsItem]
    arrived: NotRequired[IdentityProviderTestArrived | None]
    would: NotRequired[IdentityProviderTestWould | None]
    applied: NotRequired[bool]
    started_by: MemberRef
    started_at: str
    ended_at: NotRequired[str | None]


class IdentityProviderTestSummary(TypedDict):
    id: str
    of: Literal["live", "staged"]
    state: Literal["waiting_for_sign_in", "passed", "failed", "expired"]
    failed_step: NotRequired[Literal["discovery", "keys", "sign_in", "token", "id_token", "claims"] | None]
    ended_at: NotRequired[str | None]


class IdentityProviderUpdate(TypedDict):
    """A field of another kind answers 422; while the provider is on, connection fields are staged (updateIdentityPr..."""

    name: NotRequired[str]
    tenant_id: NotRequired[str]
    workspace_domain: NotRequired[str]
    issuer: NotRequired[str]
    client_id: NotRequired[str]
    client_secret: NotRequired[str]
    client_secret_ends_on: NotRequired[str | None]
    groups_from: NotRequired[Literal["groups", "roles", "claim", "none"]]
    groups_claim: NotRequired[str | None]
    reason: SignInReasonText


class Import(TypedDict):
    """An import, answered only to the member who started it and to admins (listImports lists a member's own, getImp..."""

    id: str
    source_system: Literal["devkit"]
    source_commit: NotRequired[str | None]
    dry_run: bool
    state: Literal["open", "completed", "failed", "abandoned"]
    report: ImportReport
    identity_map: ImportIdentityMap
    created_at: str
    completed_at: NotRequired[str | None]
    version: int


class ImportBatch(TypedDict):
    records: list[ImportRecord]


class ImportCreateChainBreaksItem(TypedDict):
    file: str
    first_bad_line: int
    kind: Literal["edited", "unlinked", "unreadable"]


class ImportCreate(TypedDict):
    source_system: Literal["devkit"]
    source_ref: str
    source_commit: NotRequired[str]
    dry_run: bool
    identity_map: NotRequired[dict[str, object]]
    chain_breaks: NotRequired[list[ImportCreateChainBreaksItem]]
    refuse_unverified: NotRequired[bool]


class ImportIdentityMap(TypedDict):
    """'user@machine' → {member, device_name}, as the import holds it now: the map createImport opened it with, or t..."""


class ImportPage(TypedDict):
    items: list[Import]
    next_cursor: str | None


class ImportRecordChangelogItem(TypedDict):
    version: NotRequired[int | None]
    at: str
    actor: str
    change: str
    why: NotRequired[str | None]


class ImportRecord(TypedDict):
    kind: Literal[
        "project",
        "note",
        "initiative",
        "item",
        "plan",
        "session_line",
        "lesson",
        "delivery_policy",
        "audit_record",
        "operation",
    ]
    source_id: str
    source_version: int
    source_file: str
    source_commit: NotRequired[str]
    payload: dict[str, object]
    changelog: NotRequired[list[ImportRecordChangelogItem]]


class ImportReportSecretsItem(TypedDict):
    source_file: str
    source_id: str
    kind: str
    found_by: Literal["importer", "server"]
    count: int


class ImportReportChainBreaksItem(TypedDict):
    file: str
    first_bad_line: int
    kind: NotRequired[Literal["edited", "unlinked", "unreadable"]]


class ImportReportProblemsItem(TypedDict):
    source_id: str
    message: str


class ImportReportLessonsReach(TypedDict):
    people: int
    projects: list[str]
    organization: bool


class ImportReportLessonsWaiting(TypedDict):
    author_only: int
    placeholder: int


class ImportReportLessons(TypedDict):
    """Whom the imported lessons reach (R32.13, D98), counted when the report runs: by a dry run in its batches, by..."""

    confirmed: int
    archived: int
    reach: ImportReportLessonsReach
    waiting: ImportReportLessonsWaiting


class ImportReport(TypedDict):
    counts: dict[str, object]
    unmapped_identities: list[str]
    secrets_redacted: int
    secrets: list[ImportReportSecretsItem]
    chain_breaks: list[ImportReportChainBreaksItem]
    older_than_retention: int
    unverified_audit_records: int
    problems: list[ImportReportProblemsItem]
    lessons: NotRequired[ImportReportLessons]


class ImportUpdate(TypedDict):
    """The whole new map; base_version, or If-Match, is the version read (updateImport)"""

    identity_map: ImportIdentityMap
    base_version: NotRequired[int]


class InboxItemProject(TypedDict):
    id: str
    key: str


class InboxItemInitiative(TypedDict):
    """The initiative the item is about when it is about a record of an initiative (today a decision asked in one, A..."""

    id: str
    slug: str
    name: str


class InboxItem(TypedDict):
    id: str
    kind: Literal[
        "request",
        "decision",
        "approval",
        "mention",
        "handoff",
        "delegated_item",
        "team_assignment",
        "contention",
        "break",
        "session_ended",
        "change_not_applied",
        "notice",
        "assignment",
        "consulted",
        "informed",
        "lock_expiring",
    ]
    ref: str
    project: NotRequired[InboxItemProject | None]
    initiative: NotRequired[InboxItemInitiative | None]
    summary: str
    reason: NotRequired[AuthoredText | None]
    created_at: str
    waiting_since: NotRequired[str | None]
    ends_at: NotRequired[str | None]
    taken_by: NotRequired[MemberRef | None]
    done_at: NotRequired[str | None]
    actions: list[
        Literal["open", "accept", "decline", "answer", "decide", "approve", "reject", "take", "done", "renew"]
    ]
    marks: NotRequired[list[ResultMark]]


class InboxItemPage(TypedDict):
    items: list[InboxItem]
    next_cursor: str | None


class InitiativeProgress(TypedDict):
    items_open: int
    items_done: int


class Initiative(TypedDict):
    id: str
    slug: str
    name: str
    status: Literal["active", "paused", "done", "archived"]
    goal: NotRequired[AuthoredText | None]
    scope_in: NotRequired[AuthoredText | None]
    scope_out: NotRequired[AuthoredText | None]
    current_state: NotRequired[AuthoredText | None]
    workstreams: list[Workstream]
    contracts: list[InitiativeContract]
    risks: list[Risk]
    sections: NotRequired[list[NoteSection]]
    progress: NotRequired[InitiativeProgress]
    your_role: NotRequired[Literal["member", "viewer"]]
    version: int


class InitiativeContract(TypedDict):
    id: str
    kind: Literal["api", "event", "version"]
    name: str
    version_label: str
    owner_project: str
    description: NotRequired[AuthoredText | None]
    version: int


class InitiativeContractWrite(TypedDict):
    kind: Literal["api", "event", "version"]
    name: str
    version_label: str
    owner_project: str
    description: NotRequired[str]
    base_version: NotRequired[int]
    reason: NotRequired[str]


class InitiativeCreate(TypedDict):
    slug: str
    name: str
    goal: NotRequired[str]
    scope_in: NotRequired[str]
    scope_out: NotRequired[str]
    projects: list[str]


class InitiativeJoin(TypedDict):
    project: str
    reason: str


class InitiativePage(TypedDict):
    items: list[Initiative]
    next_cursor: str | None


class InitiativeUpdate(TypedDict):
    name: NotRequired[str]
    status: NotRequired[Literal["active", "paused", "done", "archived"]]
    goal: NotRequired[str]
    scope_in: NotRequired[str]
    scope_out: NotRequired[str]
    current_state: NotRequired[str]
    base_version: NotRequired[int]
    reason: str


class Invitation(TypedDict):
    id: str
    email: str
    org_role: Literal["admin", "auditor", "member"]
    team: NotRequired[str | None]
    team_role: NotRequired[Literal["lead", "member", "viewer"] | None]
    expires_at: str
    accepted_at: NotRequired[str | None]
    invited_by: MemberRef | None


class InvitationCreate(TypedDict):
    email: str
    org_role: NotRequired[Literal["admin", "auditor", "member"]]
    team: NotRequired[str]
    team_role: NotRequired[Literal["lead", "member", "viewer"]]


class InvitationPage(TypedDict):
    items: list[Invitation]
    next_cursor: str | None


class ItemDelegate(TypedDict):
    to: str
    reason: str
    base_version: NotRequired[int]


class ItemDescription(TypedDict):
    """Sections by type (R23.1): task context; feature why, scope, out_of_scope; bug symptom, steps, expected_actual..."""

    context: NotRequired[str]
    why: NotRequired[str]
    scope: NotRequired[str]
    out_of_scope: NotRequired[str]
    symptom: NotRequired[str]
    steps: NotRequired[str]
    expected_actual: NotRequired[str]
    environment: NotRequired[str]
    question: NotRequired[str]
    timebox: NotRequired[str]


class ItemFieldDefinition(TypedDict):
    name: str
    label: str
    value_kind: Literal["text", "long_text", "number", "date", "choice", "member", "uri", "boolean"]
    required: bool
    choices: NotRequired[list[str]]
    max_length: NotRequired[int]


class ItemLink(TypedDict):
    kind: Literal["branch", "pull_request", "url", "plan", "requirement", "item", "result"]
    ref: str


class ItemTemplateMove(TypedDict):
    template: SchemaRef
    fields: NotRequired[dict[str, object]]
    base_version: NotRequired[int]
    reason: str


class ItemTransition(TypedDict):
    event: Literal[
        "refine",
        "defer",
        "start",
        "release",
        "block",
        "unblock",
        "submit",
        "request_changes",
        "done",
        "cancel",
        "reopen",
    ]
    reason: NotRequired[str]
    branch: NotRequired[str]
    session: NotRequired[str]
    evidence: NotRequired[list[str]]
    unchecked_ok: NotRequired[list[int]]
    base_version: NotRequired[int]


class ItemTypeSectionsItem(TypedDict):
    name: str
    label: str
    required: bool


class ItemTypeRequiredChecksItem(TypedDict):
    kind: str
    on: NotRequired[str]
    min: NotRequired[int]


class ItemTypeRequiredApprovalsItem(TypedDict):
    count: int
    role: Literal["requester", "contributor", "maintainer", "lead"]


class ItemType(TypedDict):
    """A work item type and its current template (R41.1, R41.2); the template document is in the registry"""

    key: str
    name: str
    prefix: str
    built_in: bool
    hidden: bool
    template: SchemaRef
    fields: list[ItemFieldDefinition]
    sections: list[ItemTypeSectionsItem]
    required_checks: list[ItemTypeRequiredChecksItem]
    required_approvals: list[ItemTypeRequiredApprovalsItem]
    result_kinds: list[str]
    done_when: NotRequired[list[str]]
    procedure: SchemaRef
    version: int


class ItemTypeCreate(TypedDict):
    key: str
    name: str
    prefix: str
    template: dict[str, object]
    reason: str


class ItemTypeUpdate(TypedDict):
    name: NotRequired[str]
    hidden: NotRequired[bool]
    template: NotRequired[dict[str, object]]
    base_version: NotRequired[int]
    reason: str


class JournalEntrySubject(TypedDict):
    type: str
    id: str


class JournalEntryTextsItem(TypedDict):
    field: str
    text: NotRequired[AuthoredText | None]
    commitment: str
    erased: bool


class JournalEntryClient(TypedDict):
    seq: NotRequired[int | None]
    time: NotRequired[str | None]
    outage: bool


class JournalEntry(TypedDict):
    id: str
    chain: str
    seq: int
    type: str
    type_version: int
    recorded_at: str
    subject: JournalEntrySubject
    project: NotRequired[str | None]
    attribution: Attribution
    payload: dict[str, object]
    texts: list[JournalEntryTextsItem]
    client: JournalEntryClient
    prev_hash: str
    hash: str
    annotations: NotRequired[list[str]]


class JournalEntryPage(TypedDict):
    items: list[JournalEntry]
    next_cursor: str | None


class JsonWebKeySetKeysItem(TypedDict):
    kty: Literal["EC"]
    crv: Literal["P-256"]
    x: str
    y: str
    kid: str
    use: Literal["sig"]
    alg: Literal["ES256"]


class JsonWebKeySet(TypedDict):
    keys: list[JsonWebKeySetKeysItem]


class Label(TypedDict):
    id: str
    name: str
    color: NotRequired[str | None]


class LabelCreate(TypedDict):
    name: str
    color: NotRequired[str]


class LabelPage(TypedDict):
    items: list[Label]
    next_cursor: str | None


class Lane(TypedDict):
    id: str
    label: str
    agent_type: NotRequired[str | None]
    step: NotRequired[str | None]
    scope_patterns: NotRequired[list[str]]
    started_at: str
    ended_at: NotRequired[str | None]
    outcome: NotRequired[Literal["done", "unverified", "stopped", "lost"] | None]


class LaneEnd(TypedDict):
    outcome: Literal["done", "unverified", "stopped", "lost"]


class LaneStart(TypedDict):
    label: str
    agent_type: NotRequired[str]
    host_agent_id: NotRequired[str]
    step: NotRequired[str]
    scope_patterns: NotRequired[list[str]]


class LessonScope(TypedDict):
    kind: Literal["global", "project", "initiative"]
    project: NotRequired[str | None]
    initiative: NotRequired[str | None]


class Lesson(TypedDict):
    recorded: NotRequired[Attribution | None]
    recorded_at: NotRequired[str | None]
    imported_at: NotRequired[str | None]
    id: str
    uuid: NotRequired[str]
    scope: LessonScope
    title: str
    kind: str
    severity: Literal["low", "medium", "high", "critical"]
    status: Literal["open", "dormant", "prevented", "retired"]
    occurrences: int
    happened: NotRequired[AuthoredText | None]
    cause: NotRequired[AuthoredText | None]
    fix: NotRequired[AuthoredText | None]
    prevention: NotRequired[AuthoredText | None]
    detection: NotRequired[AuthoredText | None]
    prevention_kind: NotRequired[str | None]
    prevention_ref: NotRequired[str | None]
    anchors: LessonAnchors
    first_seen: str
    last_seen: str
    superseded_by: NotRequired[str | None]
    merged_into: NotRequired[str | None]
    author_label: NotRequired[str | None]
    imported: NotRequired[bool]
    recorded_by: NotRequired[str | None]
    recorded_trust: NotRequired[
        Literal[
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
            "device_watch",
        ]
    ]
    confirmed_by: NotRequired[str | None]
    confirmed_at: NotRequired[str | None]
    shared: NotRequired[bool]
    version: int


class LessonAnchors(TypedDict):
    """Anchors on resources (a dataset, a question or a document a claim or a check names, D535) are later (R29.1, D..."""

    files: NotRequired[list[str]]
    commands: NotRequired[list[str]]
    errors: NotRequired[list[str]]
    activities: NotRequired[list[str]]
    stack: NotRequired[list[str]]


class LessonCreateScope(TypedDict):
    kind: Literal["global", "project", "initiative"]
    project: NotRequired[str]
    initiative: NotRequired[str]


class LessonCreate(TypedDict):
    scope: LessonCreateScope
    title: str
    kind: str
    severity: Literal["low", "medium", "high", "critical"]
    happened: NotRequired[str]
    cause: NotRequired[str]
    fix: NotRequired[str]
    prevention: str
    detection: NotRequired[str]
    anchors: NotRequired[LessonAnchors]


class LessonMerge(TypedDict):
    """Recurs on the kept lesson and supersedes the others (OQ-25 answer)"""

    keep: str
    merge: list[str]
    reason: str


class LessonPage(TypedDict):
    items: list[Lesson]
    next_cursor: str | None
    total: NotRequired[int | None]


class LessonRecall(TypedDict):
    lesson: str
    title: str
    prevention: AuthoredText | None
    prevention_kind: str | None
    prevention_ref: str | None
    anchor_kind: Literal["file", "command", "error", "activity", "stack", "resource"]
    anchor: str
    recorded_trust: NotRequired[
        Literal[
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
            "device_watch",
        ]
    ]
    confirmed_by: NotRequired[str | None]


class LessonRecur(TypedDict):
    evidence: str
    session: NotRequired[str]


class LessonRetire(TypedDict):
    reason: str


class LessonSupersede(TypedDict):
    by: str
    reason: str


class LessonUpdate(TypedDict):
    title: NotRequired[str]
    severity: NotRequired[Literal["low", "medium", "high", "critical"]]
    status: NotRequired[Literal["open", "dormant", "prevented"]]
    happened: NotRequired[str]
    cause: NotRequired[str]
    fix: NotRequired[str]
    prevention: NotRequired[str]
    detection: NotRequired[str]
    prevention_kind: NotRequired[str]
    prevention_ref: NotRequired[str]
    anchors: NotRequired[LessonAnchors]
    base_version: NotRequired[int]
    why: NotRequired[str]


class LessonsConfirm(TypedDict):
    project: str
    recorded_by: NotRequired[str]
    recorded_trust: NotRequired[
        Literal[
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
            "device_watch",
        ]
    ]
    lessons: NotRequired[list[str]]
    expected_count: int


class LessonsConfirmed(TypedDict):
    confirmed: int


class Load(TypedDict):
    """Shown as "3 of 5" (R59.6): counts only projects the reader may see, never measured time, never a ranking (D21..."""

    open: int
    capacity: int
    remaining_estimate_minutes: NotRequired[int | None]


class LostClaim(TypedDict):
    claim: str
    reason: Literal["expired", "broken", "transferred", "released"]
    at: str
    new_holder: NotRequired[HolderSummary | None]
    free: bool
    patterns: NotRequired[list[str]]


class MePrincipal(TypedDict):
    kind: Literal["console", "device", "session", "runner", "delegated", "service", "connector", "admin"]
    token: NotRequired[str | None]
    scopes: list[
        Literal[
            "read",
            "claims",
            "work",
            "plans",
            "ledger",
            "handoffs",
            "inbox",
            "journal:read",
            "journal:export",
            "import",
            "admin",
        ]
    ]
    device: NotRequired[DeviceRef | None]
    session: NotRequired[SessionRef | None]
    agent: NotRequired[AgentRef | None]
    service_account: NotRequired[ServiceAccountRef | None]
    signed_in_at: NotRequired[str | None]
    session_expires_at: NotRequired[str | None]
    session_idle_expires_at: NotRequired[str | None]
    admin_until: NotRequired[str | None]
    recent_sign_in_until: NotRequired[str | None]
    signed_in_through: NotRequired[SignInProviderRef | None]
    break_glass: NotRequired[bool]
    link_only: NotRequired[bool]


class Me(TypedDict):
    member: Member | None
    organization: Organization
    principal: MePrincipal
    csrf_token: NotRequired[str | None]


class MeUpdate(TypedDict):
    """The fields a member changes on their own record (updateMe); never the organization role"""

    display_name: NotRequired[str]
    time_zone: NotRequired[str]


class Member(TypedDict):
    capacity: NotRequired[int]
    capabilities: NotRequired[list[str]]
    availability: NotRequired[Availability | None]
    id: str
    kind: Literal["person", "placeholder"]
    status: Literal["invited", "active", "deactivated", "erased"]
    org_role: Literal["admin", "auditor", "member"]
    display_name: str
    email: NotRequired[str | None]
    time_zone: NotRequired[str]
    teams: NotRequired[list[MemberTeam]]
    placeholder_identity: NotRequired[str | None]
    created_at: NotRequired[str]
    version: int


class MemberDataExportProcessingPurposesItem(TypedDict):
    purpose: str
    legal_basis: str


class MemberDataExportProcessingCategoriesItem(TypedDict):
    category: str
    name: str
    source: str
    retention: str


class MemberDataExportProcessingRecipientsItem(TypedDict):
    recipient: str
    data: str
    why: str


class MemberDataExportProcessing(TypedDict):
    """The information of GDPR article 15(1) and (2), built from the organization's privacy_notice and settings in f..."""

    notice: PrivacyNotice | None
    purposes: list[MemberDataExportProcessingPurposesItem]
    categories: list[MemberDataExportProcessingCategoriesItem]
    recipients: list[MemberDataExportProcessingRecipientsItem]
    rights: list[str]
    automated_decisions: str


class MemberDataExportData(TypedDict):
    """One key per category of the processing notice's inventory that the copy holds, in this order, each a list of..."""

    identity: MemberExportRecords
    devices: MemberExportRecords
    device_requests: MemberExportRecords
    person_confirmations: MemberExportRecords
    agents: MemberExportRecords
    tokens: MemberExportRecords
    sessions: MemberExportRecords
    coordination: MemberExportRecords
    accounting: MemberExportRecords
    texts: MemberExportRecords
    inbox: MemberExportRecords
    imported: MemberExportRecords
    sign_in_records: MemberExportRecords
    data_requests: list[MemberExportDataRequest]
    named_in_work: list[MemberExportNamedRecord]


class MemberDataExport(TypedDict):
    """The member's export artifact (article 15 and 20), downloaded once (downloadDataRequestArtifact)"""

    format: Literal["baton-member-export"]
    v: Literal[1]
    generated_at: str
    member: Member
    processing: MemberDataExportProcessing
    data: MemberDataExportData


class MemberDeactivate(TypedDict):
    """Successor defaults to the lead of the member's first team (UC-22)"""

    successor: NotRequired[str]
    reason: str


class MemberEmailQuery(TypedDict):
    email: str


class MemberExportDataRequest(TypedDict):
    """One of the member's data protection requests (data_requests of MemberDataExport): the requests about her, by..."""

    id: str
    kind: Literal["export", "erasure"]
    state: Literal["requested", "approved", "running", "completed", "refused", "failed"]
    requested_by: str
    approved_by: str | None
    due_at: str
    completed_at: str | None
    download_until: str | None
    downloaded_at: str | None
    attempts: int
    created_at: str
    refusal_reason: str | None


class MemberExportNamedRecord(TypedDict):
    """One record of the work that names the member as its object when the copy is generated (D708): a reference onl..."""

    record: Literal[
        "item", "run_step", "handoff", "request", "decision", "plan", "project", "progress_run", "workstream", "lesson"
    ]
    id: str
    project_id: str | None
    role: Literal[
        "responsible",
        "accountable",
        "consulted",
        "informed",
        "assignee",
        "watcher",
        "receiver",
        "addressee",
        "owner",
        "default_accountable",
        "ended_by",
        "confirmed_by",
    ]
    named_at: str | None


class MemberIdentities(TypedDict):
    items: list[MemberIdentity]


class MemberIdentity(TypedDict):
    id: str
    provider: SignInProviderRef
    issuer: str
    subject: str
    linked_via: Literal["sign_in", "invitation", "domain", "group", "link", "bootstrap", "backfill"]
    linked_at: str
    last_sign_in_at: NotRequired[str | None]


class MemberMerge(TypedDict):
    """Merge a placeholder member into a real member (R32.3)"""

    into: str
    reason: str


class MemberMergePreviewCounts(TypedDict):
    imported_records: int
    items: int
    plans: int
    lessons: int
    lessons_unconfirmed: NotRequired[int]
    comments: int
    session_lines: int


class MemberMergePreview(TypedDict):
    placeholder: MemberRef
    into: MemberRef
    counts: MemberMergePreviewCounts


class MemberPage(TypedDict):
    items: list[Member]
    next_cursor: str | None


class MemberRef(TypedDict):
    """A member as a record names them, resolved at read: a placeholder merged into a member (mergeMember) names tha..."""

    id: str
    display_name: str
    former: NotRequired[bool]


class MemberTeam(TypedDict):
    """One team of a member (Member.teams); Team.members lists the other direction with TeamMember"""

    team: TeamRef
    role: Literal["lead", "member", "viewer"]
    added_at: NotRequired[str]


class MemberUpdate(TypedDict):
    org_role: NotRequired[Literal["admin", "auditor", "member"]]
    display_name: NotRequired[str]
    time_zone: NotRequired[str]


class MemberWorkProfile(TypedDict):
    capacity: NotRequired[int]
    capabilities: NotRequired[list[str]]
    base_version: NotRequired[int]


class MergeReport(TypedDict):
    """Reported by devkit, CI or the post-merge record (R24.7)"""

    project: str
    branch: str
    into: str
    merge_commit: str
    pull_request: NotRequired[str]
    reason: NotRequired[str]


class MergeResult(TypedDict):
    items_closed: list[str]
    results: list[str]


class MetaOrganization(TypedDict):
    """The deployment's organization (one per deployment in v1), for the signed-out sign-in page; null before the bo..."""

    name: str
    slug: str


class MetaAuth(TypedDict):
    oidc_issuer: NotRequired[str]
    device_authorization_endpoint: str
    console_login: NotRequired[str]
    identity_provider_name: NotRequired[str | None]
    mcp_resource: NotRequired[str]
    protected_resource_metadata: NotRequired[str]
    organization_providers: NotRequired[bool]
    organization_provider: NotRequired[SignInProviderRef | None]


class MetaLimits(TypedDict):
    patterns_per_claim: int
    paths_per_check: int
    waiters_per_resource: NotRequired[int]
    page_max: NotRequired[int]


class MetaJournal(TypedDict):
    head_position: int
    oldest_position: int
    oldest_as_of: str
    retention_months: int
    legal_hold: bool


class Meta(TypedDict):
    service: Literal["firefly-baton"]
    version: str
    api_versions: list[str]
    time: str
    organization: NotRequired[MetaOrganization | None]
    auth: MetaAuth
    limits: MetaLimits
    journal: NotRequired[MetaJournal]


class MilestoneProject(TypedDict):
    id: str
    key: str


class MilestoneOpenByState(TypedDict):
    backlog: NotRequired[int]
    ready: NotRequired[int]
    in_progress: NotRequired[int]
    blocked: NotRequired[int]
    in_review: NotRequired[int]


class Milestone(TypedDict):
    """A project's milestone (R58.5, D142); counts cover the items the reader may see"""

    id: str
    project: MilestoneProject
    name: str
    description: NotRequired[AuthoredText | None]
    due_date: NotRequired[str | None]
    state: Literal["open", "done", "canceled"]
    items_done: int
    items_total: int
    open_by_state: MilestoneOpenByState
    overdue_items: int
    closed_at: NotRequired[str | None]
    created_at: str
    version: int


class MilestoneCreate(TypedDict):
    name: str
    due_date: NotRequired[str]
    description: NotRequired[str]


class MilestonePage(TypedDict):
    items: list[Milestone]
    next_cursor: str | None


class MilestoneRef(TypedDict):
    id: str
    name: str
    due_date: NotRequired[str | None]
    state: Literal["open", "done", "canceled"]


class MilestoneTransition(TypedDict):
    event: Literal["close", "cancel", "reopen"]
    reason: NotRequired[str]
    base_version: NotRequired[int]


class MilestoneUpdate(TypedDict):
    name: NotRequired[str]
    due_date: NotRequired[str | None]
    description: NotRequired[str | None]
    base_version: NotRequired[int]


class MoveResult(TypedDict):
    item: WorkItem
    card: BoardCard
    take_request: Request | None
    warnings: list[ChangeWarning]


class MyIdentityLinkOrganization(TypedDict):
    slug: str
    name: str


class MyIdentityLink(TypedDict):
    id: str
    organization: MyIdentityLinkOrganization
    provider: SignInProviderRef
    member: MemberRef
    state: Literal["open", "used", "revoked", "expired"]
    expires_at: str


class Note(TypedDict):
    project: str
    sections: list[NoteSection]
    generated: NoteGenerated


class NoteGenerated(TypedDict):
    """Computed from records, never edited (R21.4)"""

    places: NotRequired[list[WorkPlace]]
    branches: NotRequired[list[str]]
    open_items: int
    now_items: int
    live_sessions: int
    active_claims: int
    latest_commits: NotRequired[list[str]]


class NoteSection(TypedDict):
    reason: NotRequired[AuthoredText | None]
    section: str
    title: NotRequired[str]
    text: AuthoredText
    version: int
    updated_at: str
    updated_by: NotRequired[Attribution | None]


class NoteSectionUpdate(TypedDict):
    """If-Match or base_version required once the section exists (R21.3). The first write of a section of kind other..."""

    text: str
    title: NotRequired[str]
    base_version: NotRequired[int]
    reason: str


class Notice(TypedDict):
    id: str
    kind: Literal[
        "granted_from_queue",
        "claim_lost",
        "broken",
        "lease_warning",
        "max_hold_warning",
        "handoff",
        "request",
        "decision",
        "lesson",
        "conflict_after_outage",
        "policy_changed",
        "message",
        "assignment",
        "take_request",
        "consulted",
        "informed",
        "lock_expiring",
        "conflict_observed",
        "claim_overlap",
    ]
    summary: str
    ref: NotRequired[str | None]
    created_at: str


class OAuthError(TypedDict):
    error: Literal[
        "authorization_pending",
        "slow_down",
        "access_denied",
        "expired_token",
        "invalid_grant",
        "invalid_request",
        "invalid_client",
        "unsupported_grant_type",
    ]
    error_description: NotRequired[str]


class OperationReport(TypedDict):
    kind: str
    target: NotRequired[str]
    project: NotRequired[str]
    at: NotRequired[str]


class Organization(TypedDict):
    time_zone: NotRequired[str | None]
    work_limits: NotRequired[WorkLimits]
    id: str
    slug: str
    name: str
    default_team: str
    retention_months: int
    legal_hold: bool
    stale_end_minutes: int
    idle_after_minutes: NotRequired[int]
    surfaces: SurfaceSwitches
    surface_contact: NotRequired[SurfaceContact]
    member_auto_join_group: NotRequired[str | None]
    privacy_notice: NotRequired[PrivacyNotice | None]
    version: int
    created_at: NotRequired[str]


class OrganizationUpdate(TypedDict):
    time_zone: NotRequired[str | None]
    work_limits: NotRequired[WorkLimits]
    name: NotRequired[str]
    retention_months: NotRequired[int]
    legal_hold: NotRequired[bool]
    legal_hold_reason: NotRequired[str]
    stale_end_minutes: NotRequired[int]
    idle_after_minutes: NotRequired[int]
    surfaces: NotRequired[SurfaceSwitches]
    surface_contact: NotRequired[SurfaceContactWrite]
    member_auto_join_group: NotRequired[str | None]
    privacy_notice: NotRequired[PrivacyNotice]
    reason: str


class OverviewReportProjectsItem(TypedDict):
    project: Project
    now_count: int
    latest_status: NotRequired[StatusBlock | None]
    last_session: NotRequired[SessionLogLine | None]


class OverviewReportInitiativesItem(TypedDict):
    initiative: str
    slug: str
    name: str
    status: str


class OverviewReport(TypedDict):
    projects: list[OverviewReportProjectsItem]
    initiatives: list[OverviewReportInitiativesItem]


class PartSelector(TypedDict):
    """A typed part of one document (ADR 0031); fields by scheme as in docs/architecture/claims.md"""

    scheme: Literal[
        "heading",
        "content_control",
        "bookmark",
        "sheet",
        "range",
        "named_range",
        "slide",
        "page",
        "block",
        "text_quote",
    ]
    id: NotRequired[str]
    path: NotRequired[list[str]]
    sheet: NotRequired[str]
    range: NotRequired[str]
    pages: NotRequired[str]
    quote: NotRequired[TextQuoteSelector]
    label: NotRequired[str]


class PersonConfirmationView(TypedDict):
    """A person-only write the device CLI asked for, waiting for its person (ADR 0047); only its member reads it"""

    id: str
    state: Literal["pending", "approved", "declined", "used", "expired"]
    operation: str
    summary: str
    device: DeviceRef
    created_at: str
    expires_at: str
    decided_at: str | None
    used_at: NotRequired[str | None]
    other_pending: NotRequired[int]


class PlanSettings(TypedDict):
    """null for adr and doc, which hold no work"""

    open_to_take: bool
    default_accountable: MemberRef | None
    milestone: MilestoneRef | None
    version: int


class PlanBodyDrift(TypedDict):
    """Set while the last verifyPlanBody found a body changed without a revision (R26.6); the next revision clears it"""

    detected_at: str
    received_sha256: str


class Plan(TypedDict):
    owner: NotRequired[MemberRef | None]
    owner_active: NotRequired[bool]
    settings: NotRequired[PlanSettings | None]
    approved_at: NotRequired[str | None]
    body_drift: NotRequired[PlanBodyDrift | None]
    id: str
    uuid: NotRequired[str]
    kind: Literal["plan", "spec", "spike", "bugfix", "adr", "doc"]
    project: NotRequired[str | None]
    initiative: NotRequired[str | None]
    title: str
    state: Literal["draft", "approved", "superseded"] | None
    version: int
    sha256: str
    approved_version: NotRequired[int | None]
    approved_by: NotRequired[MemberRef | None]
    superseded_by: NotRequired[str | None]
    path_hint: NotRequired[str | None]
    body: NotRequired[AuthoredText | None]
    anchors: NotRequired[list[PlanAnchor]]
    imported: NotRequired[bool]
    created_at: str
    updated_at: str


class PlanAnchor(TypedDict):
    anchor: str
    ref: str
    heading: NotRequired[str | None]
    first_version: int
    last_version: NotRequired[int | None]


class PlanApprove(TypedDict):
    version: int
    reason: NotRequired[str]


class PlanBodyCheck(TypedDict):
    sha256: str


class PlanBodyCheckResult(TypedDict):
    matches: bool
    recorded_sha256: str
    version: int


class PlanCreate(TypedDict):
    kind: Literal["plan", "spec", "spike", "bugfix", "adr", "doc"]
    project: NotRequired[str]
    initiative: NotRequired[str]
    title: str
    body: NotRequired[str]
    path_hint: NotRequired[str]
    reason: NotRequired[str]


class PlanPage(TypedDict):
    items: list[Plan]
    next_cursor: str | None


class PlanRevise(TypedDict):
    """Every revision needs a reason (R26.2)"""

    body: str
    title: NotRequired[str]
    reason: str
    base_version: NotRequired[int]


class PlanRevision(TypedDict):
    version: int
    sha256: str
    body_changed: bool
    approval_reset_from: NotRequired[int | None]
    reason: AuthoredText
    attribution: Attribution
    created_at: str


class PlanRevisionPage(TypedDict):
    items: list[PlanRevision]
    next_cursor: str | None


class PlanSettingsUpdate(TypedDict):
    owner: NotRequired[str]
    open_to_take: NotRequired[bool]
    default_accountable: NotRequired[str | None]
    milestone: NotRequired[str | None]
    reason: NotRequired[str]
    base_version: NotRequired[int]


class PlanSupersede(TypedDict):
    by: str
    reason: str


class PlanWorkPlan(TypedDict):
    id: str
    title: str
    owner: MemberRef | None
    owner_active: bool
    open_to_take: bool


class PlanWorkTotalsLoadItem(TypedDict):
    person: MemberRef
    load: Load


class PlanWorkTotals(TypedDict):
    by_state: dict[str, object]
    unassigned: int
    overdue: int
    blocked: int
    take_requests_waiting: int
    load: list[PlanWorkTotalsLoadItem]


class PlanWork(TypedDict):
    """A plan's Who does what (R26.10); totals cover the whole plan, units the page"""

    plan: PlanWorkPlan
    units: list[WorkUnit]
    runs: list[str]
    totals: PlanWorkTotals
    next_cursor: str | None


class PlanWorkChange(TypedDict):
    """Items of the plan's project (for an initiative's plan, of the initiative or a member project); an item in ano..."""

    items: NotRequired[list[str]]
    runs: NotRequired[list[str]]
    reason: str


class Playbook(TypedDict):
    summary: PlaybookSummary
    digest: str
    document: dict[str, object]


class PlaybookPage(TypedDict):
    items: list[PlaybookSummary]
    next_cursor: str | None


class PlaybookStart(TypedDict):
    plan: NotRequired[str]
    version: NotRequired[int]
    project: str
    item: NotRequired[str]
    title: NotRequired[str]
    session: NotRequired[str]
    mode: NotRequired[Literal["auto", "guided"]]
    inputs: NotRequired[dict[str, object]]
    assignments: NotRequired[dict[str, object]]
    skip: NotRequired[list[str]]
    reason: NotRequired[str]


class PlaybookSummary(TypedDict):
    ref: SchemaRef
    namespace: Literal["baton", "org"]
    name: str
    version: int
    title: str
    description: str
    item_type: str | None
    project: NotRequired[str | None]
    steps: int
    capabilities: list[str]


class Policy(TypedDict):
    project: NotRequired[str | None]
    version: int
    document: PolicyDocument
    effective: PolicyDocument
    overrides: list[str]
    reason: NotRequired[AuthoredText]
    created_at: str
    created_by: NotRequired[Attribution]


class PolicyDocumentApprovals(TypedDict):
    agent_approvals_for: list[str]
    single_member_self_approval: bool
    plan_approvers: Literal["maintainers", "contributors"]


class PolicyDocument(TypedDict):
    """Project policy values and ranges (R8.1)"""

    kinds_needing_claims: list[Literal["path", "item", "named", "doc", "doc_part", "dataset", "activity"]]
    enforcement: Literal["advise", "enforce"]
    store_quotes: NotRequired[bool]
    lease_minutes: int
    max_hold_minutes: int
    connector_claim_lease_minutes: NotRequired[int]
    wait_minutes: int
    lock_hours: int
    auto_claim: bool
    auto_mode: Literal["exclusive", "shared", "intent"]
    exempt_paths: list[str]
    shared_paths: list[str]
    fail: Literal["open", "closed"]
    fail_closed_contact: NotRequired[str | None]
    handoff_window_hours: int
    request_due_hours: int
    path_case: Literal["insensitive", "sensitive"]
    approvals: PolicyDocumentApprovals


class PolicyDocumentPatchApprovals(TypedDict):
    agent_approvals_for: NotRequired[list[str]]
    single_member_self_approval: NotRequired[bool]
    plan_approvers: NotRequired[Literal["maintainers", "contributors"]]


class PolicyDocumentPatch(TypedDict):
    """A partial PolicyDocument for putProjectPolicy and putPolicyDefaults: every key optional; absent keys inherit..."""

    kinds_needing_claims: NotRequired[list[Literal["path", "item", "named", "doc", "doc_part", "dataset", "activity"]]]
    enforcement: NotRequired[Literal["advise", "enforce"]]
    store_quotes: NotRequired[bool]
    lease_minutes: NotRequired[int]
    max_hold_minutes: NotRequired[int]
    connector_claim_lease_minutes: NotRequired[int]
    wait_minutes: NotRequired[int]
    lock_hours: NotRequired[int]
    auto_claim: NotRequired[bool]
    auto_mode: NotRequired[Literal["exclusive", "shared", "intent"]]
    exempt_paths: NotRequired[list[str]]
    shared_paths: NotRequired[list[str]]
    fail: NotRequired[Literal["open", "closed"]]
    fail_closed_contact: NotRequired[str | None]
    handoff_window_hours: NotRequired[int]
    request_due_hours: NotRequired[int]
    path_case: NotRequired[Literal["insensitive", "sensitive"]]
    approvals: NotRequired[PolicyDocumentPatchApprovals]


class PolicyPage(TypedDict):
    items: list[Policy]
    next_cursor: str | None


class PolicyPut(TypedDict):
    document: PolicyDocumentPatch
    base_version: NotRequired[int]
    reason: str


class PolicySubset(TypedDict):
    version: int
    enforcement: Literal["advise", "enforce"]
    fail: Literal["open", "closed"]
    auto_claim: bool
    auto_mode: NotRequired[str]
    kinds_needing_claims: list[str]
    exempt_paths: list[str]
    shared_paths: list[str]
    path_case: str
    fail_closed_contact: NotRequired[str | None]
    cache_ttl_seconds: int


class PresenceDevicesItem(TypedDict):
    device: DeviceRef
    member: NotRequired[MemberRef | None]
    sessions: list[Session]
    locks: list[Claim]


class Presence(TypedDict):
    """Live presence per device (R27.2): only what sessions report (R27.4)"""

    devices: list[PresenceDevicesItem]


class PrivacyNotice(TypedDict):
    """The fields of the published processing notice (docs/compliance/processing-notice.md) that the member export r..."""

    controller: str
    contact: str
    notice_url: str
    notice_version: str
    hosting: NotRequired[str]
    identity_provider: NotRequired[str]


class ProblemHow(TypedDict):
    """person-required: how the person makes the change themself (R46.7, ADR 0044)"""

    console_path: str
    command: NotRequired[str]


class ProblemConfirmation(TypedDict):
    """person-confirmation-required: the pending confirmation of this request (ADR 0047)"""

    id: str
    console_path: str
    expires_at: str
    poll_interval_seconds: int


class ProblemBlocking(TypedDict):
    """work-in-flight: what keeps a project or a team from being archived (R58.4, R59.1), or a grant from being dele..."""

    claims: NotRequired[list[str]]
    locks: NotRequired[list[str]]
    runs: NotRequired[list[str]]
    projects: NotRequired[list[str]]
    items: NotRequired[list[str]]
    steps: NotRequired[list[str]]


class ProblemOpenImport(TypedDict):
    """import-open: the import already open in the organization (D337)"""

    id: str | None
    source_ref: str | None
    dry_run: bool
    started_by: MemberRef


class ProblemErrorsItemRequiredCheck(TypedDict):
    """publishSchemaVersion of a playbook: a check its item type's template requires on a result kind that no step a..."""

    item_type: str
    kind: str
    on: str


class ProblemErrorsItem(TypedDict):
    pointer: str
    message: str
    required_check: NotRequired[ProblemErrorsItemRequiredCheck]


class ProblemOrganization(TypedDict):
    """surface-disabled, with contact: the organization whose surface is off (D31)"""

    id: str
    name: str


class ProblemContactAdminsItem(TypedDict):
    display_name: str


class ProblemContact(TypedDict):
    """surface-disabled, only to a credential that resolved to an active member of the organization whom the sign-in..."""

    setting: Literal["nobody", "admins", "text"]
    admins: list[ProblemContactAdminsItem]
    text: str | None


class ProblemRunProject(TypedDict):
    """run-in-another-project: the run's own project, where a session may start, close, resume or carry its steps an..."""

    id: str
    key: str
    name: str


class Problem(TypedDict):
    """RFC 9457 problem details with baton extension members"""

    how: NotRequired[ProblemHow]
    confirmation: NotRequired[ProblemConfirmation]
    session: NotRequired[SessionRef | None]
    blocking: NotRequired[ProblemBlocking]
    preview: NotRequired[DistributionPreview]
    differences: NotRequired[list[str]]
    open_requests: NotRequired[list[str]]
    person: NotRequired[MemberRef]
    open_import: NotRequired[ProblemOpenImport]
    source_id: NotRequired[str]
    chain: NotRequired[str]
    position: NotRequired[int]
    file: NotRequired[str]
    first_bad_line: NotRequired[int]
    invitation: NotRequired[str]
    type: str
    title: str
    status: int
    detail: NotRequired[str]
    instance: NotRequired[str]
    conflicts: NotRequired[list[Conflict]]
    allowed_transitions: NotRequired[list[str]]
    current: NotRequired[dict[str, object]]
    holder: NotRequired[HolderSummary]
    claim_state: NotRequired[str]
    successor_claim: NotRequired[str | None]
    errors: NotRequired[list[ProblemErrorsItem]]
    retry_after: NotRequired[int]
    surface: NotRequired[str]
    organization: NotRequired[ProblemOrganization]
    contact: NotRequired[ProblemContact]
    children: NotRequired[list[str]]
    current_count: NotRequired[int]
    did_not_exist_as_of: NotRequired[str]
    existed_from: NotRequired[str]
    existed_from_position: NotRequired[int]
    oldest_as_of: NotRequired[str]
    fixed_by: NotRequired[SchemaRef]
    criterion: NotRequired[dict[str, object]]
    missing: NotRequired[list[str]]
    capability: NotRequired[str]
    run_project: NotRequired[ProblemRunProject]
    slug: NotRequired[ProblemType]


class ProjectArchived(TypedDict):
    at: str
    by: Attribution
    reason: AuthoredText
    from_status: Literal["active", "paused", "blocked", "done"]


class ProjectTeam(TypedDict):
    id: str
    name: str


class Project(TypedDict):
    time_zone: NotRequired[str | None]
    default_item_type: NotRequired[str | None]
    open_to_take_default: NotRequired[bool]
    next_milestone: NotRequired[MilestoneRef | None]
    archived: NotRequired[ProjectArchived | None]
    team_leads: NotRequired[list[MemberRef]]
    id: str
    key: str
    name: str
    team: ProjectTeam
    visibility: Literal["organization", "team"]
    status: Literal["active", "paused", "blocked", "done", "archived"]
    priority: Literal["high", "normal", "low"]
    milestone: NotRequired[str | None]
    due_date: NotRequired[str | None]
    tags: list[str]
    stack: NotRequired[list[str]]
    commands: NotRequired[dict[str, object]]
    remote_url: NotRequired[str | None]
    default_branch: NotRequired[str | None]
    your_role: Literal["maintainer", "contributor", "viewer"]
    imported: NotRequired[bool]
    latest_status: NotRequired[StatusBlock | None]
    last_session: NotRequired[SessionLogLine | None]
    generated: NotRequired[NoteGenerated]
    created_at: NotRequired[str]
    version: int


class ProjectCreate(TypedDict):
    """team is required (R2.8, AC-139): a create without it answers 422 validation at /team. A new organization work..."""

    time_zone: NotRequired[str]
    default_item_type: NotRequired[str]
    open_to_take_default: NotRequired[bool]
    key: str
    name: str
    team: str
    visibility: NotRequired[Literal["organization", "team"]]
    remote_url: NotRequired[str]
    default_branch: NotRequired[str]
    stack: NotRequired[list[str]]
    commands: NotRequired[dict[str, object]]
    tags: NotRequired[list[str]]


class ProjectGrant(TypedDict):
    member: MemberRef
    role: Literal["viewer", "contributor", "maintainer"]
    granted_by: NotRequired[MemberRef]
    granted_at: NotRequired[str]
    reason: NotRequired[AuthoredText | None]


class ProjectGrantPut(TypedDict):
    role: Literal["viewer", "contributor", "maintainer"]
    reason: str
    work_to: NotRequired[str]


class ProjectGrantRevoke(TypedDict):
    reason: str
    work_to: NotRequired[str]
    keep_viewer: NotRequired[bool]


class ProjectOverviewProject(TypedDict):
    id: str
    key: str
    name: str
    status: Literal["active", "paused", "blocked", "done", "archived"]
    priority: Literal["high", "normal", "low"]
    health: Literal["on_track", "at_risk", "off_track"]
    health_reason: str
    time_zone: str


class ProjectOverviewOpenByPersonItemAgentsItem(TypedDict):
    agent: AgentRef
    items: int


class ProjectOverviewOpenByPersonItem(TypedDict):
    person: MemberRef
    items: int
    agents: list[ProjectOverviewOpenByPersonItemAgentsItem]


class ProjectOverviewTakeRequestsWaitingItem(TypedDict):
    request: str
    age_hours: int


class ProjectOverviewStepApprovalsWaitingItem(TypedDict):
    request: str
    age_hours: int


class ProjectOverview(TypedDict):
    """The overview a lead reads (R31.7, R58.9); counts cover what the reader may see"""

    project: ProjectOverviewProject
    milestones: list[Milestone]
    open_by_state: dict[str, object]
    open_by_person: list[ProjectOverviewOpenByPersonItem]
    unassigned_items: int
    unassigned_steps: int
    overdue_items: int
    blocked_items: int
    over_limit_columns: list[BoardColumn]
    take_requests_waiting: list[ProjectOverviewTakeRequestsWaitingItem]
    step_approvals_waiting: list[ProjectOverviewStepApprovalsWaitingItem]
    runs_active: list[str]
    needs_new_responsible: list[WorkUnit]
    live_sessions: int
    latest_status: StatusBlock | None


class ProjectPage(TypedDict):
    items: list[Project]
    next_cursor: str | None


class ProjectReportScope(TypedDict):
    project: NotRequired[str | None]
    initiative: NotRequired[str | None]


class ProjectReportProgress(TypedDict):
    done: int
    in_progress: int
    next: int


class ProjectReportJournalCoverage(TypedDict):
    """The journal coverage metric (R13.7, R34.5, ADR 0057): of the commit results recorded in the report's window (..."""

    commits: int
    with_session: int
    share: float | None


class ProjectReport(TypedDict):
    scope: ProjectReportScope
    days: int
    health: Literal["on_track", "at_risk", "off_track"]
    health_reason: str
    progress: ProjectReportProgress
    done: NotRequired[list[str]]
    in_progress: NotRequired[list[str]]
    next: NotRequired[list[str]]
    blockers: NotRequired[list[str]]
    risks: NotRequired[list[Risk]]
    team: NotRequired[list[MemberRef]]
    journal_coverage: NotRequired[ProjectReportJournalCoverage]
    handoffs: NotRequired[int]


class ProjectResolution(TypedDict):
    project: Project | None
    source: NotRequired[Source | None]
    binding: NotRequired[SourceBinding | None]
    coordinated: bool


class ProjectUpdate(TypedDict):
    time_zone: NotRequired[str | None]
    default_item_type: NotRequired[str | None]
    open_to_take_default: NotRequired[bool]
    work_to: NotRequired[str]
    name: NotRequired[str]
    team: NotRequired[str]
    visibility: NotRequired[Literal["organization", "team"]]
    status: NotRequired[Literal["active", "paused", "blocked", "done"]]
    priority: NotRequired[Literal["high", "normal", "low"]]
    milestone: NotRequired[str | None]
    due_date: NotRequired[str | None]
    tags: NotRequired[list[str]]
    stack: NotRequired[list[str]]
    commands: NotRequired[dict[str, object]]
    default_branch: NotRequired[str]
    remote_url: NotRequired[str]
    base_version: NotRequired[int]
    reason: NotRequired[str]


class ProtectedResourceMetadata(TypedDict):
    """OAuth 2.0 protected resource metadata (RFC 9728) of baton's MCP endpoint (contracts/mcp-auth.md, Discovery)"""

    resource: str
    authorization_servers: list[str]
    scopes_supported: list[
        Literal[
            "baton.read",
            "baton.claims",
            "baton.work",
            "baton.ledger",
            "baton.handoffs",
            "baton.inbox",
            "offline_access",
        ]
    ]
    bearer_methods_supported: list[Literal["header"]]
    resource_name: NotRequired[str]
    resource_documentation: NotRequired[str]


class RecallRequest(TypedDict):
    session: NotRequired[str]
    project: NotRequired[str]
    paths: NotRequired[list[str]]
    commands: NotRequired[list[str]]
    errors: NotRequired[list[str]]
    kind_of_work: NotRequired[str]
    limit: NotRequired[int]


class RecallResult(TypedDict):
    lessons: list[LessonRecall]


class ReconcileApply(TypedDict):
    fix_locks: NotRequired[bool]
    close_merged: NotRequired[bool]
    reason: str


class ReconcileReportOpenOnMergedBranchItem(TypedDict):
    item: str
    branch: str
    merge_commit: str


class ReconcileReport(TypedDict):
    project: str
    in_progress_without_lock: list[str]
    open_on_merged_branch: list[ReconcileReportOpenOnMergedBranchItem]
    duplicates: list[list[str]]


class ReplayBatchSessionsItem(TypedDict):
    local_key: str
    server_session: NotRequired[str | None]
    start: NotRequired[HookEvent | None]
    events: list[HookEvent]


class ReplayBatchGap(TypedDict):
    dropped_events: int
    from_seq: NotRequired[int]
    to_seq: NotRequired[int]


class ReplayBatch(TypedDict):
    """Outage replay (contracts/hooks.md): at most 500 events per call across its sessions (422 validation otherwise..."""

    install_id_hash: str
    sessions: list[ReplayBatchSessionsItem]
    gap: NotRequired[ReplayBatchGap | None]


class ReplayResultSessionsItem(TypedDict):
    local_key: str
    session: str


class ReplayResultConflictsAfterOutageItem(TypedDict):
    path: str
    claims: list[str]


class ReplayResultNotAppliedItem(TypedDict):
    ref: str
    reason: str


class ReplayResult(TypedDict):
    accepted: int
    duplicates: int
    sessions: list[ReplayResultSessionsItem]
    conflicts_after_outage: list[ReplayResultConflictsAfterOutageItem]
    not_applied: list[ReplayResultNotAppliedItem]


class RequestTakePassedOverItem(TypedDict):
    member: MemberRef
    reason: Literal["away", "no_role"]
    until: NotRequired[str | None]


RequestTake = TypedDict(
    "RequestTake",
    {
        "unit": "str",
        "for": "Literal['person', 'agent']",
        "requester_load": NotRequired["Load | None"],
        "decider_basis": "Literal['accountable', 'plan_owner', 'maintainer']",
        "passed_over": "list[RequestTakePassedOverItem]",
    },
)


class RequestToTeam(TypedDict):
    id: str
    name: str


class RequestTo(TypedDict):
    member: NotRequired[MemberRef | None]
    team: NotRequired[RequestToTeam | None]
    agent: NotRequired[AgentRef | None]


Request = TypedDict(
    "Request",
    {
        "take": NotRequired["RequestTake | None"],
        "id": "str",
        "kind": "Literal['question', 'review', 'approval', 'handoff', 'take']",
        "project": NotRequired["str | None"],
        "subject": NotRequired["str | None"],
        "run": "str | None",
        "approver_inputs": NotRequired["ApproverInputs | None"],
        "from": "Attribution",
        "to": "RequestTo",
        "text": "AuthoredText",
        "due_at": "str",
        "state": "Literal['open', 'answered', 'declined', 'expired', 'withdrawn']",
        "answer": NotRequired["AuthoredText | None"],
        "answered_by": NotRequired["Attribution | None"],
        "answered_at": NotRequired["str | None"],
        "created_at": "str",
        "version": "int",
    },
)


class RequestAnswer(TypedDict):
    accept: NotRequired[bool]
    text: NotRequired[str]
    approve: NotRequired[bool]
    evidence: NotRequired[list[str]]


class RequestCreate(TypedDict):
    """Exactly one of to_member, to_team, to_agent"""

    kind: Literal["question", "review", "approval", "handoff"]
    to_member: NotRequired[str]
    to_team: NotRequired[str]
    to_agent: NotRequired[str]
    project: NotRequired[str]
    subject: NotRequired[str]
    text: str
    due_hours: NotRequired[int]
    session: NotRequired[str]


class RequestDecline(TypedDict):
    reason: str


class RequestPage(TypedDict):
    items: list[Request]
    next_cursor: str | None


class ResourceRef(TypedDict):
    """Exactly the fields of its kind: path → source or project, patterns, branches (folder sources: branches **); d..."""

    kind: Literal["path", "doc", "doc_part", "dataset", "named", "item", "activity"]
    source: NotRequired[str]
    project: NotRequired[str]
    patterns: NotRequired[list[str]]
    branches: NotRequired[str]
    uri: NotRequired[str]
    document: NotRequired[str]
    part: NotRequired[PartSelector]
    dataset: NotRequired[DatasetRef]
    named: NotRequired[str]
    item: NotRequired[str]
    activity: NotRequired[str]


class Result(TypedDict):
    id: str
    kind: Literal[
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
    natural_key: str
    source: Literal["observed", "reported"]
    state: Literal["recorded", "passed", "partial", "failed", "approved", "rejected", "superseded"]
    details: ResultDetails
    project: NotRequired[str | None]
    activity: NotRequired[str | None]
    step: NotRequired[str | None]
    run: str | None
    item: NotRequired[str | None]
    attribution: NotRequired[Attribution | None]
    unattributed: bool
    checks: NotRequired[list[ResultCheck]]
    approvals: NotRequired[list[Approval]]
    superseded_by: NotRequired[str | None]
    self_approved_single_member: NotRequired[bool]
    recorded_at: str
    version: int
    kind_ref: NotRequired[object]
    marks: NotRequired[list[ResultMark]]


class ResultCheck(TypedDict):
    id: str
    result: str
    command: str
    outcome: Literal["passed", "partial", "failed"]
    output_sha256: NotRequired[str | None]
    summary: NotRequired[AuthoredText | None]
    ran_by: Attribution
    ran_at: str
    kind: NotRequired[str]
    kind_ref: NotRequired[object]
    evidence: NotRequired[dict[str, object]]
    independent: NotRequired[bool]


class ResultCreate(TypedDict):
    kind: Literal[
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
    details: ResultDetails
    project: NotRequired[str]
    activity: NotRequired[str]
    step: NotRequired[str]
    item: NotRequired[str]
    session: NotRequired[str]
    claim: NotRequired[HeldToken]
    supersedes: NotRequired[str]
    kind_ref: NotRequired[object]


class ResultDetails(TypedDict):
    """Fields by kind (R33.1): commit repository, sha, branch, parents, author, session_resolution, session_candidat..."""

    repository: NotRequired[str]
    sha: NotRequired[str]
    branch: NotRequired[str]
    parents: NotRequired[list[str]]
    paths_changed: NotRequired[int]
    author: NotRequired[str | None]
    session_resolution: NotRequired[Literal["named", "only_live", "ambiguous", "none", "pushed"]]
    session_candidates: NotRequired[list[str]]
    url: NotRequired[str]
    number: NotRequired[int]
    pr_state: NotRequired[Literal["open", "merged", "closed"]]
    system: NotRequired[str]
    run_id: NotRequired[str]
    ci_outcome: NotRequired[Literal["passed", "failed", "canceled", "partial"]]
    tag: NotRequired[str]
    tag_target: NotRequired[str]
    environment: NotRequired[str]
    deploy_version: NotRequired[str]
    deployed_at: NotRequired[str]
    uri: NotRequired[str]
    document_version_id: NotRequired[str]
    content_hash: NotRequired[str]
    path: NotRequired[str]
    format: NotRequired[Literal["junit", "pytest", "tap", "other"]]
    passed: NotRequired[int]
    failed: NotRequired[int]
    skipped: NotRequired[int]
    digest: NotRequired[str]
    provider_id: NotRequired[str]
    document_format: NotRequired[Literal["docx", "pdf", "md", "html", "gdoc", "pptx", "key", "gslides", "other"]]
    dataset: NotRequired[DatasetRef]
    tool: NotRequired[
        Literal[
            "lakefs",
            "delta",
            "iceberg",
            "dvc",
            "dbt",
            "s3",
            "gcs",
            "azure_blob",
            "postgresql",
            "bigquery",
            "snowflake",
            "file",
            "other",
        ]
    ]
    tool_ref: NotRequired[str]
    row_count: NotRequired[int]
    schema_digest: NotRequired[str]
    checksum: NotRequired[str]
    checksum_algorithm: NotRequired[Literal["sha256", "md5", "etag", "crc32c", "other"]]
    expires_hint: NotRequired[str]
    inputs: NotRequired[list[str]]
    method_uri: NotRequired[str]
    method_sha256: NotRequired[str]
    language: NotRequired[Literal["sql", "python", "r", "notebook", "spreadsheet", "other"]]
    output_digest: NotRequired[str]
    question: NotRequired[str]
    options: NotRequired[list[str]]
    choice: NotRequired[str]
    decision: NotRequired[str]


class ResultMark(TypedDict):
    """Computed at read time from the trace and the latest versions and checks (R44.4, R44.5); each mark once per ma..."""

    mark: Literal["input_changed", "source_changed", "source_missing"]
    because: str
    since: str
    result: ResultRef


class ResultPage(TypedDict):
    items: list[Result]
    next_cursor: str | None


class ResultRef(TypedDict):
    """A result as people name it, beside its id"""

    id: str
    kind: Literal[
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
    title: str | None


class Risk(TypedDict):
    id: str
    title: str
    likelihood: Literal["low", "medium", "high"]
    impact: Literal["low", "medium", "high"]
    status: Literal["open", "mitigated", "accepted", "closed"]
    mitigation: NotRequired[AuthoredText | None]
    version: int


class RiskWrite(TypedDict):
    title: str
    likelihood: Literal["low", "medium", "high"]
    impact: Literal["low", "medium", "high"]
    status: NotRequired[Literal["open", "mitigated", "accepted", "closed"]]
    mitigation: NotRequired[str]
    base_version: NotRequired[int]
    reason: NotRequired[str]


class RunProgress(TypedDict):
    done: int
    counted: int
    skipped: int
    running: list[int]
    active_minutes: float
    eta_low_minutes: NotRequired[float | None]
    eta_high_minutes: NotRequired[float | None]


class Run(TypedDict):
    plan: NotRequired[str | None]
    id: str
    session: str | None
    owner: MemberRef
    started_by: NotRequired[Attribution | None]
    project: NotRequired[str | None]
    goal: AuthoredText
    mode: Literal["auto", "guided"]
    kind_of_work: NotRequired[str | None]
    estimate_minutes: NotRequired[int | None]
    calibration: NotRequired[Calibration | None]
    state: Literal["running", "blocked", "done", "ended", "orphaned"]
    steps: list[Step]
    decisions_waiting: NotRequired[int]
    approvals_missing: NotRequired[list[str]]
    headline: str
    progress: RunProgress
    started_at: str
    ended_at: NotRequired[str | None]
    ended_by: MemberRef | None
    end_reason: AuthoredText | None
    version: int
    playbook: NotRequired[SchemaRef | None]
    playbook_withdrawn_by: SchemaRef | None
    playbook_digest: NotRequired[str | None]
    item: NotRequired[str | None]
    inputs: NotRequired[dict[str, object]]
    unassigned_steps: NotRequired[list[str]]


class RunCarry(TypedDict):
    session: str


class RunEnd(TypedDict):
    reason: NotRequired[str]
    base_version: NotRequired[int]


RunMessage = TypedDict(
    "RunMessage",
    {
        "id": "str",
        "run": "str",
        "kind": "Literal['question', 'answer', 'notice']",
        "from": "Attribution",
        "to_lane": NotRequired["str | None"],
        "to_member": NotRequired["MemberRef | None"],
        "in_reply_to": NotRequired["str | None"],
        "text": "AuthoredText",
        "created_at": "str",
        "acknowledged_at": NotRequired["str | None"],
    },
)


class RunMessagePage(TypedDict):
    items: list[RunMessage]
    next_cursor: str | None


class RunMessageSend(TypedDict):
    kind: Literal["question", "answer", "notice"]
    to_lane: NotRequired[str]
    to_member: NotRequired[str]
    in_reply_to: NotRequired[str]
    text: str


class RunNote(TypedDict):
    text: str
    next: NotRequired[str]


class RunPage(TypedDict):
    items: list[Run]
    next_cursor: str | None
    total: NotRequired[int]


class RunStart(TypedDict):
    plan: NotRequired[str]
    goal: str
    mode: NotRequired[Literal["auto", "guided"]]
    kind_of_work: NotRequired[str]
    estimate_minutes: NotRequired[int]
    project: NotRequired[str]
    session: NotRequired[str]
    steps: NotRequired[list[StepCreate]]


class RunStepRefRun(TypedDict):
    id: str
    goal: AuthoredText


class RunStepRef(TypedDict):
    """The running step a session row names (R16.24, D547): WhoReport.sessions[].run_step and the MCP live board's B..."""

    run: RunStepRefRun
    id: str
    number: int
    name: str
    of: int
    more: int


class RunnerEnvironment(TypedDict):
    id: str
    platform: Literal["claude-code-self-hosted", "codex-cloud"]
    name: str
    issuer: str
    audience: str
    jwks_uri: str
    environment_claim: str
    environment_value: str
    member_claim: Literal["email", "sub"]
    enabled: bool
    version: int


class RunnerEnvironmentCreate(TypedDict):
    platform: Literal["claude-code-self-hosted", "codex-cloud"]
    name: str
    issuer: str
    audience: str
    jwks_uri: str
    environment_claim: str
    environment_value: str
    member_claim: NotRequired[Literal["email", "sub"]]


class RunnerEnvironmentPage(TypedDict):
    items: list[RunnerEnvironment]
    next_cursor: str | None


class RunnerEnvironmentUpdate(TypedDict):
    enabled: NotRequired[bool]
    name: NotRequired[str]
    reason: str


class SchemaPublish(TypedDict):
    document: dict[str, object]
    project: NotRequired[str]
    based_on: NotRequired[SchemaRef]
    reason: str


class SchemaValidation(TypedDict):
    schema: SchemaRef
    pointer: NotRequired[str]
    instance: object


class SchemaValidationResultErrorsItem(TypedDict):
    pointer: str
    message: str


class SchemaValidationResult(TypedDict):
    valid: bool
    schema: SchemaRef
    errors: list[SchemaValidationResultErrorsItem]


class SchemaVersion(TypedDict):
    ref: SchemaRef
    namespace: Literal["baton", "org"]
    kind: SchemaKind
    name: str
    version: int
    project: NotRequired[str | None]
    title: str
    digest: str
    meta: NotRequired[SchemaRef]
    published_at: str
    published_by: NotRequired[MemberRef | None]
    withdrawn_at: NotRequired[str | None]
    withdrawn_by: NotRequired[SchemaRef | None]
    withdraw_reason: NotRequired[AuthoredText | None]
    document: NotRequired[dict[str, object]]


class SchemaVersionPage(TypedDict):
    items: list[SchemaVersion]
    next_cursor: str | None


class SchemaWithdraw(TypedDict):
    fixed_by: SchemaRef
    reason: str


class SearchHit(TypedDict):
    kind: Literal["item", "note_section", "plan", "lesson", "comment", "initiative"]
    ref: str
    title: str
    snippet: str
    project: NotRequired[str | None]
    rank: float


class SearchHitPage(TypedDict):
    items: list[SearchHit]
    next_cursor: str | None


class Seconds(TypedDict):
    """A server time and the seconds left, so clients never compare clocks (R4.1)"""

    at: str
    seconds_remaining: int


class SecretSummary(TypedDict):
    """What baton shows of a client secret; the secret itself is never answered (D292)"""

    last4: str
    ends_on: NotRequired[str | None]
    set_at: str
    ending: bool


class ServiceAccount(TypedDict):
    id: str
    name: str
    status: Literal["active", "disabled"]
    created_at: NotRequired[str]
    version: int


class ServiceAccountCreate(TypedDict):
    name: str


class ServiceAccountPage(TypedDict):
    items: list[ServiceAccount]
    next_cursor: str | None


class ServiceAccountRef(TypedDict):
    id: str
    name: str


class ServiceAccountUpdate(TypedDict):
    status: Literal["active", "disabled"]
    reason: str


class ServiceTokenCreate(TypedDict):
    scopes: list[
        Literal[
            "read", "claims", "work", "plans", "ledger", "handoffs", "inbox", "journal:read", "journal:export", "import"
        ]
    ]
    project_ids: NotRequired[list[str]]
    expires_in_days: int


class SessionProject(TypedDict):
    id: str
    key: str


class SessionRun(TypedDict):
    id: str
    goal: NotRequired[str]
    headline: str


class Session(TypedDict):
    place: NotRequired[WorkPlace | None]
    id: str
    member: NotRequired[MemberRef | None]
    service_account: NotRequired[str | None]
    on_behalf_of: NotRequired[MemberRef | None]
    agent: AgentRef
    device: DeviceRef
    project: NotRequired[SessionProject | None]
    host_kind: str
    host_detected: NotRequired[str]
    surface: NotRequired[str]
    hooks_state: Literal["active", "inactive", "unknown", "none"]
    liveness: Literal["heartbeat", "calls"]
    enforcement_cap: NotRequired[Literal["none", "advise"]]
    trust: Trust
    branch: NotRequired[str | None]
    state: Literal["active", "idle", "stale", "ended"]
    started_at: str
    last_seen_at: str
    turn_started_at: NotRequired[str | None]
    lease_end: Seconds
    ended_at: NotRequired[str | None]
    end_reason: NotRequired[str | None]
    lanes: NotRequired[list[Lane]]
    current_activity: NotRequired[Activity | None]
    latest_status: NotRequired[StatusBlock | None]
    run: NotRequired[SessionRun | None]
    claims_held: int


class SessionEnd(TypedDict):
    reason: NotRequired[Literal["host_end", "cli", "admin"]]
    admin_reason: NotRequired[str]
    outcome: NotRequired[str]


class SessionLogLine(TypedDict):
    place: NotRequired[WorkPlace | None]
    id: str
    project: str
    session: NotRequired[str | None]
    attribution: Attribution
    branch: NotRequired[str | None]
    outcome: AuthoredText
    commits: list[str]
    at: str
    imported: NotRequired[bool]


class SessionLogLinePage(TypedDict):
    items: list[SessionLogLine]
    next_cursor: str | None


class SessionLogWrite(TypedDict):
    place: NotRequired[WorkPlaceWrite]
    project: str
    outcome: str
    branch: NotRequired[str]
    commits: NotRequired[list[str]]


class SessionPage(TypedDict):
    items: list[Session]
    next_cursor: str | None
    withheld: NotRequired[str | None]


class SessionRef(TypedDict):
    surface: NotRequired[str | None]
    id: str
    host_kind: str
    started_at: str
    state: NotRequired[Literal["active", "idle", "stale", "ended"]]


class SessionStartRequestRepo(TypedDict):
    """Git only: the repository a coding session runs in; place says where any session works"""

    remote: NotRequired[str]
    branch: NotRequired[str]
    head: NotRequired[str]
    path: NotRequired[str]


class SessionStartRequestClient(TypedDict):
    time: NotRequired[str]
    version: NotRequired[str]


class SessionStartRequest(TypedDict):
    """Session start from the CLI, SDK or MCP; hooks send a HookEvent of session.start instead"""

    place: NotRequired[WorkPlaceWrite]
    host_kind: str
    host_session_id: NotRequired[str]
    agent_label: NotRequired[str]
    repo: NotRequired[SessionStartRequestRepo]
    project: NotRequired[str]
    source: NotRequired[Literal["startup", "resume", "clear", "compact", "fork"]]
    hooks: NotRequired[Literal["active", "none"]]
    on_behalf_of: NotRequired[str]
    client: NotRequired[SessionStartRequestClient]


class SessionStarted(TypedDict):
    session: Session
    session_token: NotRequired[TokenSecret | None]
    answer: HookAnswer
    briefing: Briefing
    resumed: bool
    lost_claims: list[LostClaim]


class SignInChangeReason(TypedDict):
    reason: SignInReasonText


class SignInChosenOrganization(TypedDict):
    slug: str
    name: str


class SignInChosen(TypedDict):
    organization: SignInChosenOrganization
    return_to: str


class SignInNotice(TypedDict):
    kind: Literal[
        "secret_ending", "secret_ended", "domain_failing", "domain_lapsed", "groups_overage", "break_glass_used"
    ]
    text: str
    at: str


class SignInOrganizationsItemsItem(TypedDict):
    slug: str
    name: str


class SignInOrganizations(TypedDict):
    items: list[SignInOrganizationsItemsItem]
    email: NotRequired[str]


class SignInPolicy(TypedDict):
    required: bool
    break_glass_admins: list[MemberRef]
    suspend_after_days: int
    version: int
    changed_at: NotRequired[str | None]
    required_since: str | None


class SignInPolicyPreview(TypedDict):
    suspend_after_days: int
    stopped_at_once: int
    warned_at_once: int
    members: list[MemberRef]


class SignInPolicyPut(TypedDict):
    required: bool
    break_glass_admins: list[str]
    suspend_after_days: int
    reason: SignInReasonText


class SignInProviderRef(TypedDict):
    id: str | None
    kind: Literal["deployment", "entra_id", "google_workspace", "oidc"]
    name: str


class SignInSettings(TypedDict):
    policy: SignInPolicy
    provider: IdentityProvider | None
    deployment_provider: SignInProviderRef
    domains: list[VerifiedDomain]
    callback_uri: str
    notices: list[SignInNotice]
    version: int


class Source(TypedDict):
    id: str
    kind: Literal["git", "documents", "folder", "dataset", "corpus", "uri"]
    normalized_url: str
    display_url: str
    provider: NotRequired[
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
    ]
    path_case: NotRequired[Literal["sensitive", "insensitive"]]
    base_uri: NotRequired[str | None]
    corpus_version: NotRequired[int | None]


class SourceBind(TypedDict):
    """url is the remote, document base URI, dataset namespace and name (namespace/name), or for folder and corpus s..."""

    url: str
    kind: Literal["git", "documents", "folder", "dataset", "corpus", "uri"]
    path_prefix: NotRequired[str]
    provider: NotRequired[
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
    ]
    name: NotRequired[str]
    base_uri: NotRequired[str]


class SourceBinding(TypedDict):
    id: str
    project: str
    source: Source
    path_prefix: str
    created_at: NotRequired[str]


class StandupReportEntriesItem(TypedDict):
    member: NotRequired[MemberRef | None]
    project: NotRequired[str | None]
    closed: list[str]
    started: list[str]
    blocked: list[str]
    results: list[str]
    handoffs: list[str]
    session_lines: list[SessionLogLine]


class StandupReport(TypedDict):
    since: str
    time_zone: str
    entries: list[StandupReportEntriesItem]
    titles: NotRequired[dict[str, object]]


class StandupTitle(TypedDict):
    """One id of a StandupReport as a reader sees it (StandupReport.titles): its kind, its title, and the facts a st..."""

    kind: Literal["item", "result", "handoff"]
    title: str | None
    item_type: NotRequired[str]
    item_state: NotRequired[Literal["backlog", "ready", "in_progress", "blocked", "in_review", "done", "canceled"]]
    result_kind: NotRequired[
        Literal[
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
    ]
    handoff_state: NotRequired[Literal["proposed", "acknowledged", "accepted", "declined", "expired", "withdrawn"]]
    sender: NotRequired[MemberRef | None]
    receiver: NotRequired[MemberRef | None]
    receiver_team: NotRequired[TeamRef | None]


class StateVerificationRequest(TypedDict):
    families: NotRequired[list[Literal["claims", "work_items", "handoffs", "runs"]]]
    project: NotRequired[str]
    up_to_position: NotRequired[int]


class StateVerificationResultChecked(TypedDict):
    claims: NotRequired[int]
    work_items: NotRequired[int]
    handoffs: NotRequired[int]
    runs: NotRequired[int]


class StateVerificationResultDifference(TypedDict):
    family: Literal["claims", "work_items", "handoffs", "runs"]
    subject: str
    field: str | None
    journal_value: NotRequired[object]
    state_value: NotRequired[object]
    missing_in: NotRequired[Literal["journal", "state"] | None]
    journal_position: int


class StateVerificationResult(TypedDict):
    agree: bool
    position: int
    checked: StateVerificationResultChecked
    difference: StateVerificationResultDifference | None
    entry: NotRequired[str]


class StatusBlock(TypedDict):
    id: str
    session: str
    project: NotRequired[str | None]
    text: AuthoredText
    posted_at: str


class StatusBlockPost(TypedDict):
    text: str


class StepAssignee(TypedDict):
    kind: NotRequired[Literal["person", "team", "agent", "lane"]]
    team: NotRequired[TeamRef | None]
    member: NotRequired[MemberRef | None]
    agent: NotRequired[AgentRef | None]
    lane: NotRequired[str | None]


class StepEvidence(TypedDict):
    glyph: Literal["✓", "⚠", "✗"]
    text: AuthoredText
    results: list[str]


class StepPerformer(TypedDict):
    role: NotRequired[str]
    capability: NotRequired[str]


class StepTransitionsItemTo(TypedDict):
    """The run's step the outcome lands on, as the run follows it: the step that holds the target key, or, when the..."""

    number: int
    name: str


class StepTransitionsItem(TypedDict):
    outcome: str
    to: StepTransitionsItemTo | None


class StepNeedsItem(TypedDict):
    type: str
    detail: str


class Step(TypedDict):
    accountable: NotRequired[MemberRef | None]
    consulted: NotRequired[list[AssigneeRef]]
    informed: NotRequired[list[AssigneeRef]]
    take_requests_open: NotRequired[int]
    id: str
    number: int
    name: str
    kind_of_work: NotRequired[str | None]
    estimate_minutes: NotRequired[int | None]
    state: Literal["pending", "running", "blocked", "done", "skipped", "unverified"]
    assignee: NotRequired[StepAssignee | None]
    scope_patterns: NotRequired[list[str]]
    depends_on: list[int]
    evidence: NotRequired[StepEvidence | None]
    needs_recheck: bool
    active_minutes: NotRequired[float | None]
    version: int
    definition_key: NotRequired[str | None]
    instance: NotRequired[int | None]
    part: NotRequired[str | None]
    performer: NotRequired[StepPerformer | None]
    outcomes: NotRequired[list[str]]
    outcome: NotRequired[str | None]
    transitions: NotRequired[list[StepTransitionsItem]]
    started_at: NotRequired[str | None]
    ended_at: NotRequired[str | None]
    optional: NotRequired[bool]
    needs: NotRequired[list[StepNeedsItem]]
    marks: NotRequired[list[ResultMark]]
    last_checkpoint: NotRequired[StepCheckpoint | None]
    approvals: NotRequired[list[Approval]]
    results: NotRequired[list[str]]
    skip_reason: AuthoredText | None


class StepCheckpoint(TypedDict):
    """The state of a running step or activity at a moment, from which it resumes (R52.7)"""

    id: str
    step: NotRequired[str | None]
    activity: NotRequired[str | None]
    cause: Literal["note", "result", "claim", "resume_note", "session_ended"]
    note: NotRequired[AuthoredText | None]
    results: list[str]
    claims: list[str]
    session: NotRequired[str | None]
    recorded_at: str


class StepCheckpointPage(TypedDict):
    items: list[StepCheckpoint]
    next_cursor: str | None


class StepCreate(TypedDict):
    assignee_team: NotRequired[str]
    accountable: NotRequired[str]
    name: str
    kind_of_work: NotRequired[str]
    estimate_minutes: NotRequired[int]
    depends_on: NotRequired[list[int]]
    assignee_member: NotRequired[str]
    assignee_agent: NotRequired[str]
    scope_patterns: NotRequired[list[str]]


class StepReassign(TypedDict):
    """Exactly one of assignee_member, assignee_team and assignee_agent; an agent without the step's capability answ..."""

    assignee_team: NotRequired[str]
    assignee_member: NotRequired[str]
    assignee_agent: NotRequired[str]
    base_version: NotRequired[int]
    reason: str


class StepResume(TypedDict):
    session: str
    base_version: NotRequired[int]


class StepTransition(TypedDict):
    """close needs glyph and text or results (R28.2); skip and reopen need a reason"""

    event: Literal["start", "block", "unblock", "close", "unverify", "review_pass", "skip", "reopen"]
    glyph: NotRequired[Literal["✓", "⚠", "✗"]]
    text: NotRequired[str]
    results: NotRequired[list[str]]
    reason: NotRequired[str]
    base_version: NotRequired[int]
    outcome: NotRequired[str]
    parts: NotRequired[list[str]]


class StepUpdate(TypedDict):
    name: NotRequired[str]
    estimate_minutes: NotRequired[int]
    assignee_member: NotRequired[str | None]
    assignee_agent: NotRequired[str | None]
    assignee_lane: NotRequired[str | None]
    scope_patterns: NotRequired[list[str]]
    base_version: NotRequired[int]
    why: NotRequired[str]


class StepsAdd(TypedDict):
    steps: list[StepCreate]


class SurfaceContact(TypedDict):
    """An organization's whom-to-ask setting for surface-disabled (D521); read by every member with the organization..."""

    setting: Literal["nobody", "admins", "text"]
    text: str | None


class SurfaceContactWrite(TypedDict):
    """The whom-to-ask setting as updateOrganization takes it; read back as SurfaceContact"""

    setting: Literal["nobody", "admins", "text"]
    text: str | None


class SurfaceSwitches(TypedDict):
    """Surface families, each off by default (R38.13, D31)"""

    claude_connectors: bool
    chatgpt_app: bool
    api_tokens: bool


TakeInboxItem = TypedDict("TakeInboxItem", {"for": NotRequired["Literal['self', 'person']"]})


TakeRequestCreate = TypedDict(
    "TakeRequestCreate",
    {"for": NotRequired["Literal['self', 'person']"], "note": NotRequired["str"], "base_version": NotRequired["int"]},
)


class TakeResultPassedOverItem(TypedDict):
    member: MemberRef
    reason: Literal["away", "no_role"]
    until: NotRequired[str | None]


class TakeResult(TypedDict):
    outcome: Literal["taken", "requested"]
    unit: WorkUnit
    request: Request | None
    decider: MemberRef | None
    passed_over: list[TakeResultPassedOverItem]
    warnings: list[ChangeWarning]


class Team(TypedDict):
    id: str
    name: str
    archived: bool
    members: NotRequired[list[TeamMember]]
    version: int


class TeamCreate(TypedDict):
    leads: NotRequired[list[str]]
    name: str


class TeamMember(TypedDict):
    member: MemberRef
    role: Literal["lead", "member", "viewer"]
    added_at: NotRequired[str]


class TeamMemberPut(TypedDict):
    role: Literal["lead", "member", "viewer"]
    reason: NotRequired[str]
    work_to: NotRequired[str]


class TeamMemberRemove(TypedDict):
    reason: str
    work_to: NotRequired[str]


class TeamPage(TypedDict):
    items: list[Team]
    next_cursor: str | None


class TeamRef(TypedDict):
    id: str
    name: str
    archived: NotRequired[bool]


class TeamUpdate(TypedDict):
    name: NotRequired[str]
    archived: NotRequired[bool]


class TeamViewRowsItemAgentsItem(TypedDict):
    agent: Agent
    live_sessions: list[SessionRef]


class TeamViewRowsItemNow(TypedDict):
    items_in_progress: list[str]
    steps_running: list[str]
    claims_held: int


class TeamViewRowsItem(TypedDict):
    member: MemberRef
    role: Literal["lead", "member", "viewer"]
    capabilities: list[str]
    agents: list[TeamViewRowsItemAgentsItem]
    availability: Availability | None
    load: Load
    now: TeamViewRowsItemNow


class TeamView(TypedDict):
    team: TeamRef
    rows: list[TeamViewRowsItem]


class TextQuoteSelector(TypedDict):
    """W3C Web Annotation TextQuoteSelector; stored as erasable texts (D89)"""

    type: Literal["TextQuoteSelector"]
    exact: str
    prefix: NotRequired[str]
    suffix: NotRequired[str]


class Token(TypedDict):
    id: str
    kind: Literal["device", "session", "runner", "delegated", "service", "connector", "admin"]
    scopes: list[
        Literal[
            "read",
            "claims",
            "work",
            "plans",
            "ledger",
            "handoffs",
            "inbox",
            "journal:read",
            "journal:export",
            "import",
            "admin",
        ]
    ]
    device: NotRequired[str | None]
    session: NotRequired[str | None]
    created_at: str
    expires_at: str
    last_used_at: NotRequired[str | None]
    revoked_at: NotRequired[str | None]
    revoked_reason: NotRequired[str | None]


class TokenExchangeRequest(TypedDict):
    """RFC 8693 exchange of a platform workload token for a runner token (R38.8)"""

    grant_type: Literal["urn:ietf:params:oauth:grant-type:token-exchange"]
    subject_token: str
    subject_token_type: Literal["urn:ietf:params:oauth:token-type:jwt"]
    requested_token_type: NotRequired[Literal["urn:baton:token-type:runner"]]


class TokenExchangeResponse(TypedDict):
    access_token: str
    issued_token_type: Literal["urn:baton:token-type:runner"]
    token_type: Literal["Bearer"]
    expires_in: int
    device: Device
    member: MemberRef


class TokenPage(TypedDict):
    items: list[Token]
    next_cursor: str | None


class TokenRevoke(TypedDict):
    """compromised adds the annotation of EC-13 naming the usable period"""

    compromised: NotRequired[bool]
    usable_from: NotRequired[str]
    reason: str


class TokenSecret(TypedDict):
    token: str
    token_info: Token


TraceEdge = TypedDict(
    "TraceEdge",
    {
        "id": "str",
        "from": "str",
        "relation": "Literal['wasGeneratedBy', 'used', 'wasAssociatedWith', 'actedOnBehalfOf', 'wasAttributedTo', 'wasDerivedFrom', 'wasInformedBy', 'baton:implements', 'baton:partOf', 'baton:checks', 'baton:approves', 'baton:decides', 'baton:carries', 'baton:ranOn', 'baton:retracts', 'wasQuotedFrom', 'hadPrimarySource', 'baton:cites']",
        "to": "str",
        "plan": NotRequired["str | None"],
        "depth": "int",
        "created_at": "str",
    },
)


TraceLinkCreate = TypedDict(
    "TraceLinkCreate",
    {
        "from": "str",
        "relation": "Literal['used', 'baton:implements', 'baton:partOf', 'wasDerivedFrom']",
        "to": "str",
        "reason": NotRequired["str"],
    },
)


class TraceNodeImportedChecks(TypedDict):
    """For an item or plan node that imported devkit audit records name (imported.audit_record.target): whether bato..."""

    hash_checked: bool
    link_checked: bool


class TraceNode(TypedDict):
    entry: NotRequired[str | None]
    ref: str
    type: Literal[
        "initiative",
        "plan",
        "requirement",
        "item",
        "activity",
        "step",
        "run",
        "session",
        "agent",
        "device",
        "member",
        "result",
        "commit",
        "release",
        "deployment",
        "document",
        "file",
        "check",
        "approval",
        "decision",
        "handoff",
        "claim",
        "service_account",
        "project",
        "finding",
        "citation",
        "dataset",
        "source",
        "uri",
        "playbook",
    ]
    label: str
    state: NotRequired[str | None]
    attribution: NotRequired[Attribution | None]
    unattributed: bool
    restricted: NotRequired[bool]
    imported_checks: NotRequired[TraceNodeImportedChecks | None]


class TracePage(TypedDict):
    start: TraceNode
    nodes: list[TraceNode]
    edges: list[TraceEdge]
    next_cursor: str | None


class VerificationRequest(TypedDict):
    chain: NotRequired[str]
    project: NotRequired[str]
    from_seq: NotRequired[int]
    to_seq: NotRequired[int]


class VerificationResult(TypedDict):
    chain: str
    verified: bool
    entries: int
    first_seq: int
    last_seq: int
    last_hash: str
    anchored_by: NotRequired[str | None]
    checkpoints_checked: NotRequired[int]
    failure: NotRequired[
        Literal[
            "altered",
            "missing",
            "reordered",
            "head_mismatch",
            "checkpoint_mismatch",
            "checkpoint_chain_broken",
            "sink_unreadable",
        ]
        | None
    ]
    at_seq: NotRequired[int | None]
    at_checkpoint: NotRequired[str | None]
    verified_at: str


class VerifiedDomainRecord(TypedDict):
    type: Literal["TXT"]
    name: str
    value: str


class VerifiedDomain(TypedDict):
    id: str
    domain: str
    status: Literal["pending", "verified", "failing", "lapsed"]
    join: bool
    record: VerifiedDomainRecord
    verified_at: NotRequired[str | None]
    last_checked_at: NotRequired[str | None]
    failing_since: NotRequired[str | None]
    created_at: str
    version: int


class VerifiedDomainCreate(TypedDict):
    domain: str
    join: NotRequired[bool]
    reason: SignInReasonText


class VerifiedDomainPage(TypedDict):
    items: list[VerifiedDomain]
    next_cursor: str | None


class VerifiedDomainUpdate(TypedDict):
    join: bool
    reason: SignInReasonText


class WatchEventBatch(TypedDict):
    observations: list[WatchObservation]


class WatchObservation(TypedDict):
    client_seq: int
    source: str
    event: Literal["saved", "created", "renamed", "deleted", "metadata_changed"]
    path: str
    from_path: NotRequired[str]
    content_hash: NotRequired[str]
    size: NotRequired[int]
    placeholder: NotRequired[bool]
    signal: Literal["agent_report", "agent_claim", "office_lock", "sync_client", "unattributed"]
    session: NotRequired[str]
    client_time: NotRequired[str]
    outage: NotRequired[bool]


class WatchResultConflictsItem(TypedDict):
    client_seq: int
    path: str
    conflict: Conflict
    notification: str


class WatchResult(TypedDict):
    accepted: int
    duplicates: int
    conflicts: list[WatchResultConflictsItem]
    ignored: list[int]


class WhoReportSessionsItem(TypedDict):
    session: Session
    step: NotRequired[str | None]
    run_step: NotRequired[RunStepRef | None]
    claims: list[Claim]


class WhoReport(TypedDict):
    generated_at: str
    sessions: list[WhoReportSessionsItem]


class Withdraw(TypedDict):
    reason: str


class WithdrawNote(TypedDict):
    reason: NotRequired[str]


class WorkItemPlan(TypedDict):
    """The one plan that holds it (R26.9, ADR 0044); null when no plan holds it, and null as well when the reader ma..."""

    id: str
    title: str


class WorkItemProject(TypedDict):
    id: str
    key: str


class WorkItemInitiative(TypedDict):
    id: str
    slug: str


class WorkItemAssigneeTeam(TypedDict):
    id: str
    name: str


class WorkItemAssignee(TypedDict):
    kind: NotRequired[Literal["person", "team", "agent"]]
    member: NotRequired[MemberRef | None]
    team: NotRequired[WorkItemAssigneeTeam | None]
    agent: NotRequired[AgentRef | None]


class WorkItemLock(TypedDict):
    """The item's work item lock while it is granted and its lease has not ended (R24); null otherwise. Read as_of,..."""

    last_renewed_at: NotRequired[str | None]
    renewed_by: NotRequired[Literal["activity", "step", "claim", "branch", "action", "watch"] | None]
    claim: str
    holder: MemberRef
    linked_branch: NotRequired[str | None]
    lease_end: Seconds


class WorkItemDescription(TypedDict):
    """The item's sections, as ItemDescription takes them: the ten listed names and every section the item's templat..."""

    context: NotRequired[AuthoredText]
    why: NotRequired[AuthoredText]
    scope: NotRequired[AuthoredText]
    out_of_scope: NotRequired[AuthoredText]
    symptom: NotRequired[AuthoredText]
    steps: NotRequired[AuthoredText]
    expected_actual: NotRequired[AuthoredText]
    environment: NotRequired[AuthoredText]
    question: NotRequired[AuthoredText]
    timebox: NotRequired[AuthoredText]


class WorkItem(TypedDict):
    plan: NotRequired[WorkItemPlan | None]
    milestone: NotRequired[MilestoneRef | None]
    accountable: NotRequired[MemberRef | None]
    consulted: NotRequired[list[AssigneeRef]]
    informed: NotRequired[list[AssigneeRef]]
    capability: NotRequired[str | None]
    rank: NotRequired[str]
    overdue: NotRequired[bool]
    take_requests_open: NotRequired[int]
    id: str
    uuid: NotRequired[str]
    type: str
    project: NotRequired[WorkItemProject | None]
    initiative: NotRequired[WorkItemInitiative | None]
    title: str
    state: Literal["backlog", "ready", "in_progress", "blocked", "in_review", "done", "canceled"]
    bucket: Literal["now", "next", "later"]
    priority: Literal["high", "normal", "low"]
    assignee: NotRequired[WorkItemAssignee | None]
    lock: NotRequired[WorkItemLock | None]
    due_date: NotRequired[str | None]
    description: NotRequired[WorkItemDescription]
    criteria: list[Criterion]
    estimate_minutes: NotRequired[int | None]
    spent_minutes: NotRequired[int | None]
    parent: NotRequired[str | None]
    children_open: NotRequired[int]
    blocked_by_open: NotRequired[list[str]]
    labels: NotRequired[list[str]]
    external_refs: NotRequired[list[str]]
    links: NotRequired[list[ItemLink]]
    watching: NotRequired[bool]
    allowed_transitions: list[
        Literal[
            "refine",
            "defer",
            "start",
            "release",
            "block",
            "unblock",
            "submit",
            "request_changes",
            "done",
            "cancel",
            "reopen",
        ]
    ]
    imported: NotRequired[bool]
    closed_at: NotRequired[str | None]
    closed_by: NotRequired[MemberRef | None]
    created_at: str
    updated_at: str
    version: int
    template: NotRequired[object]
    fields: NotRequired[dict[str, object]]


class WorkItemCreate(TypedDict):
    """project or initiative is required"""

    plan: NotRequired[str]
    milestone: NotRequired[str]
    accountable: NotRequired[str]
    capability: NotRequired[str]
    type: str
    project: NotRequired[str]
    initiative: NotRequired[str]
    title: str
    state: NotRequired[Literal["backlog", "ready"]]
    bucket: NotRequired[Literal["now", "next", "later"]]
    priority: NotRequired[Literal["high", "normal", "low"]]
    assignee_member: NotRequired[str]
    assignee_team: NotRequired[str]
    assignee_agent: NotRequired[str]
    due_date: NotRequired[str]
    description: NotRequired[ItemDescription]
    criteria: NotRequired[list[CriterionWrite]]
    estimate_minutes: NotRequired[int]
    parent: NotRequired[str]
    labels: NotRequired[list[str]]
    external_refs: NotRequired[list[str]]
    links: NotRequired[list[ItemLink]]
    reason: NotRequired[str]
    template: NotRequired[object]
    fields: NotRequired[dict[str, object]]


class WorkItemPage(TypedDict):
    items: list[WorkItem]
    next_cursor: str | None
    total: NotRequired[int]


class WorkItemUpdate(TypedDict):
    """A change of scope (title, description, bucket, initiative) needs a reason of 10+ characters (R23.3). The assi..."""

    milestone: NotRequired[str | None]
    capability: NotRequired[str | None]
    title: NotRequired[str]
    bucket: NotRequired[Literal["now", "next", "later"]]
    priority: NotRequired[Literal["high", "normal", "low"]]
    assignee_member: NotRequired[str | None]
    assignee_team: NotRequired[str | None]
    assignee_agent: NotRequired[str | None]
    due_date: NotRequired[str | None]
    description: NotRequired[ItemDescription]
    criteria: NotRequired[list[CriterionWrite]]
    estimate_minutes: NotRequired[int | None]
    parent: NotRequired[str | None]
    initiative: NotRequired[str | None]
    labels: NotRequired[list[str]]
    external_refs: NotRequired[list[str]]
    links: NotRequired[list[ItemLink]]
    base_version: NotRequired[int]
    reason: NotRequired[str]
    fields: NotRequired[dict[str, object]]


class WorkLimits(TypedDict):
    """Open take requests per requester in a project (R56.7), and the units one distribution covers (ADR 0044); orga..."""

    take_requests_per_person: NotRequired[int]
    take_requests_per_agent: NotRequired[int]
    distribution_units: NotRequired[int]


class WorkPlaceSource(TypedDict):
    id: str
    kind: Literal["git", "documents", "folder", "dataset", "corpus", "uri"]
    name: str


class WorkPlacePart(TypedDict):
    kind: Literal["folder", "document", "section", "dataset", "partition", "path", "branch", "other"]
    label: str


class WorkPlace(TypedDict):
    """Where a session works (ADR 0044): a source and a part of it, either null; a git branch is one kind of part"""

    source: WorkPlaceSource | None
    part: WorkPlacePart | None


class WorkPlaceWritePart(TypedDict):
    kind: Literal["folder", "document", "section", "dataset", "partition", "path", "branch", "other"]
    label: str


class WorkPlaceWrite(TypedDict):
    source: NotRequired[str]
    part: NotRequired[WorkPlaceWritePart]


class WorkToHandOverPeopleItem(TypedDict):
    member: MemberRef
    items: list[str]
    locks: list[str]
    claims: list[str]
    parked_claims: list[str]
    running_steps: list[str]
    take_requests: list[str]


class WorkToHandOver(TypedDict):
    people: list[WorkToHandOverPeopleItem]


class WorkUnitItemType(TypedDict):
    """An item's type: its key and the display name the organization gives it (ItemType.key and ItemType.name, R41.1..."""

    key: str
    name: str


class WorkUnitItem(TypedDict):
    """A step's run's item, whose title the step's row shows (R57.15); null for an item, for a step of a run with no..."""

    id: str
    title: str


class WorkUnitWaitsFor(TypedDict):
    """The first step not yet closed that a pending step waits for, read from its run's own steps in number order ("..."""

    number: int
    name: str


class WorkUnit(TypedDict):
    """One item or step with its roles (R26.10, R54.2); the person first on every agent (R46.5). Every answer that l..."""

    unit: str
    kind: Literal["item", "step"]
    id: str
    number: NotRequired[int | None]
    title: str
    run: NotRequired[str | None]
    item_type: NotRequired[WorkUnitItemType | None]
    item: WorkUnitItem | None
    run_goal: AuthoredText | None
    waits_for: WorkUnitWaitsFor | None
    project: NotRequired[str | None]
    plan: NotRequired[str | None]
    state: str
    responsible: AssigneeRef | None
    accountable: MemberRef | None
    consulted: list[AssigneeRef]
    informed: list[AssigneeRef]
    due_date: NotRequired[str | None]
    overdue: bool
    milestone: NotRequired[MilestoneRef | None]
    capability: NotRequired[str | None]
    estimate_minutes: NotRequired[int | None]
    take_requests_open: int
    version: int


class WorkUnitCounts(TypedDict):
    """My work's context line (R57.16): items and steps count the units the list shows, with the same filters, and e..."""

    items: int
    steps: int
    team_items: int
    team_steps: int


class WorkUnitPage(TypedDict):
    items: list[WorkUnit]
    next_cursor: str | None
    counts: NotRequired[WorkUnitCounts | None]


class WorkstreamProject(TypedDict):
    id: str
    key: str


class Workstream(TypedDict):
    project: WorkstreamProject
    owner: NotRequired[MemberRef | None]
    state: Literal["planned", "active", "blocked", "done"]
    next_step: NotRequired[AuthoredText | None]
    version: int


class WorkstreamPut(TypedDict):
    owner: NotRequired[str]
    state: Literal["planned", "active", "blocked", "done"]
    next_step: NotRequired[str]
    base_version: NotRequired[int]
    reason: NotRequired[str]
