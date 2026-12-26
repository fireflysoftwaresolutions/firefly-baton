"""Results and their verification (R33): what work produced, how it was checked, and who approved it.

A result is recorded once per natural key (a commit is its repository and SHA); recording the same key again
answers the result already there. Its state follows the result verification table of the requirements:

| From | Event | To |
| --- | --- | --- |
| — | record | recorded |
| recorded, passed, partial, failed | a check with outcome passed, partial or failed | that outcome |
| passed | approve against named evidence | approved |
| passed, partial, failed | reject with a reason | rejected |
| any non-terminal | a newer result replaces it | superseded |

Approved, rejected and superseded are terminal. Details hold metadata only (R9.7): ids, hashes, URLs, counts.

Kinds are registry data (ADR 0032, ADR 0033): a result names the version of its kind it follows (``kind_ref``), the
registry validates its details against that version, and the version's natural key template decides which results
are one (``{field}`` and ``{field.sub}`` over the stored details; no template: the result's own id). A dataset version
is a reference to the tool that keeps it, never its data; an analysis names its inputs and the SHA-256 of its query
or notebook, never their text (D77); a finding's statement and quotes are erasable texts kept with the finding.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, fields
from enum import StrEnum
from typing import Any, Final, cast

from pyfly.domain import AggregateRoot, ValueObject

from baton_protocol.canonical import format_time, parse_time
from baton_protocol.ids import encode
from baton_protocol.paths import InvalidPathError, normalize_document_uri, validate_wire_path
from baton_server.ledger.domain.events import ResultRejected
from baton_server.ledger.domain.refs import NodeRef, NodeType
from baton_server.ledger.domain.values import parse_enum
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import Forbidden, StaleVersion, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import EntryDraft, PathMention

NATURAL_KEY_LIMIT: Final = 600
_PLACEHOLDER: Final = re.compile(r"\{([a-z_][a-z0-9_]*)(?:\.([a-z_][a-z0-9_]*))?\}")
_PULL_NUMBER: Final = re.compile(r"/(?:pull|pulls|merge_requests|pull-requests|pullrequest)/([1-9][0-9]{0,9})/?$")


class ResultKind(StrEnum):
    COMMIT = "commit"
    PULL_REQUEST = "pull_request"
    CI_RUN = "ci_run"
    RELEASE_TAG = "release_tag"
    DEPLOYMENT = "deployment"
    DOCUMENT_VERSION = "document_version"
    FILE = "file"
    TEST_REPORT = "test_report"
    DATASET_VERSION = "dataset_version"
    ANALYSIS = "analysis"
    FINDING = "finding"
    DECISION = "decision"
    REPORT = "report"
    DECK = "deck"


class ResultSource(StrEnum):
    OBSERVED = "observed"
    REPORTED = "reported"


class ResultState(StrEnum):
    RECORDED = "recorded"
    PASSED = "passed"
    PARTIAL = "partial"
    FAILED = "failed"
    APPROVED = "approved"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"

    @property
    def terminal(self) -> bool:
        return self in (ResultState.APPROVED, ResultState.REJECTED, ResultState.SUPERSEDED)


class CheckOutcome(StrEnum):
    PASSED = "passed"
    PARTIAL = "partial"
    FAILED = "failed"


class SupersedeReason(StrEnum):
    NEWER = "newer"
    REWRITTEN = "rewritten"


@dataclass(frozen=True, slots=True)
class KindDefinition(ValueObject):
    """The registry version of a result kind a result follows, and what its document decides for the result."""

    ref: str
    natural_key: str | None = None
    """``{field}`` and ``{field.sub}`` placeholders over the stored details; None: the result's own id is its key."""
    document_like: bool = False


@dataclass(frozen=True, slots=True)
class DatasetRef(ValueObject):
    """An OpenLineage dataset name with an optional partition (ADR 0031): where the data lives, never the data."""

    namespace: str
    name: str
    partition: tuple[tuple[str, str], ...] = ()

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"namespace": self.namespace, "name": self.name}
        if self.partition:
            out["partition"] = [{"key": key, "value": value} for key, value in self.partition]
        return out

    @classmethod
    def from_json(cls, value: Mapping[str, Any]) -> DatasetRef:
        partition = cast("list[Mapping[str, Any]]", value.get("partition") or [])
        return cls(
            str(value["namespace"]),
            str(value["name"]),
            tuple((str(part["key"]), str(part["value"])) for part in partition),
        )


def _bad(field_name: str, message: str) -> ValidationFailed:
    return ValidationFailed(message, errors=[(f"/details/{field_name}", message)])


def pull_request_number(url: str) -> int | None:
    """The number a pull or merge request URL ends with (GitHub, GitLab, Bitbucket, Azure DevOps), or None."""
    found = _PULL_NUMBER.search(url.split("?", 1)[0].split("#", 1)[0])
    return int(found.group(1)) if found is not None else None


# Fields whose stored form is a UUID and whose wire form is a TypeID with this prefix.
COMMITTED: Final = "committed"
"""The path role of a commit's files in its ``result.recorded`` entry (``journal_paths.role``)."""
PUSHED: Final = "pushed"
"""The session resolution of a commit only a push brought to baton (hooks.md "Pushed commits")."""
FIRST_COMMIT_KIND: Final = "baton:result-kind/commit@1"
"""The commit kind's first version, which had no ``pushed`` resolution: a push recorded its commits as ``none``."""

_ID_FIELDS: Final = {"repository": "src", "author": "mbr", "decision": "dec"}
_TIME_FIELDS: Final = frozenset({"deployed_at", "expires_hint"})
_TUPLE_FIELDS: Final = frozenset({"parents", "options"})


@dataclass(frozen=True, slots=True)
class ResultDetails(ValueObject):
    """The fields of ``ResultDetails`` (contracts/openapi.yaml), ids as UUIDs. Which of them a kind has, and their
    shapes, are its registry document's; these are only the slots. No contents."""

    repository: uuid.UUID | None = None
    sha: str | None = None
    branch: str | None = None
    parents: tuple[str, ...] = ()
    paths_changed: int | None = None
    author: uuid.UUID | None = None
    session_resolution: str | None = None
    """How a commit's session was resolved: named, only_live, ambiguous or none for one the post-commit hook records,
    pushed for one only a push brought."""
    session_candidates: tuple[uuid.UUID, ...] = ()
    """An ambiguous commit's candidate sessions, oldest start first. Only baton sets these two (R13.4)."""
    url: str | None = None
    number: int | None = None
    pr_state: str | None = None
    system: str | None = None
    run_id: str | None = None
    ci_outcome: str | None = None
    tag: str | None = None
    tag_target: str | None = None
    environment: str | None = None
    deploy_version: str | None = None
    deployed_at: dt.datetime | None = None
    uri: str | None = None
    document_version_id: str | None = None
    content_hash: str | None = None
    path: str | None = None
    format: str | None = None
    passed: int | None = None
    failed: int | None = None
    skipped: int | None = None
    digest: str | None = None
    provider_id: str | None = None
    document_format: str | None = None
    dataset: DatasetRef | None = None
    tool: str | None = None
    tool_ref: str | None = None
    row_count: int | None = None
    schema_digest: str | None = None
    checksum: str | None = None
    checksum_algorithm: str | None = None
    expires_hint: dt.datetime | None = None
    inputs: tuple[uuid.UUID, ...] = ()
    method_uri: str | None = None
    method_sha256: str | None = None
    language: str | None = None
    output_digest: str | None = None
    question: str | None = None
    options: tuple[str, ...] = ()
    choice: str | None = None
    decision: uuid.UUID | None = None

    def present(self) -> frozenset[str]:
        return frozenset(f.name for f in fields(self) if getattr(self, f.name) not in (None, ()))

    def validate(self) -> None:
        """What baton reads in any kind's details, beyond the kind's schema: a path it walks the trace by is a
        repository-relative wire path, and a time keeps its offset so its canonical form is one instant."""
        if self.path is not None:
            try:
                validate_wire_path(self.path)
            except InvalidPathError as error:
                raise _bad("path", "a repository-relative path") from error
        for name in sorted(_TIME_FIELDS):
            value = cast("dt.datetime | None", getattr(self, name))
            if value is not None and value.tzinfo is None:
                raise _bad(name, "a time with its offset")

    def natural_key(self, kind: ResultKind, definition: KindDefinition, result_id: uuid.UUID) -> str:
        """The key one live result has at most once (``results_natural_uq``): the template filled from the stored
        details, a ``{uri}`` as its normalized document URI (ADR 0031); without a template, the result's own id."""
        if definition.natural_key is None:
            return f"{kind.value}:{result_id}"
        stored = self.to_json()

        def value_of(found: re.Match[str]) -> str:
            name, sub = found.group(1), found.group(2)
            value: Any = stored.get(name)
            if sub is not None:
                value = cast("Mapping[str, Any]", value).get(sub) if isinstance(value, Mapping) else None
            if value is None or isinstance(value, Mapping | list):
                raise _bad(f"{name}/{sub}" if sub else name, f"the {kind.value} key needs this field")
            if name == "uri" and sub is None:
                try:
                    return normalize_document_uri(str(value))
                except ValueError as error:
                    raise _bad("uri", "an absolute URI with a host") from error
            return str(value)

        key = _PLACEHOLDER.sub(value_of, definition.natural_key)
        if len(key) > NATURAL_KEY_LIMIT:
            raise ValidationFailed(
                "The result's identifying fields are longer than 600 characters together.",
                errors=[("/details", "too long")],
            )
        return key

    def to_json(self) -> dict[str, Any]:
        """The stored and journaled form: present fields only, ids as UUID strings, times in canonical form."""
        out: dict[str, Any] = {}
        for name in sorted(self.present()):
            value = getattr(self, name)
            if isinstance(value, uuid.UUID):
                out[name] = str(value)
            elif isinstance(value, dt.datetime):
                out[name] = format_time(value)
            elif isinstance(value, DatasetRef):
                out[name] = value.to_json()
            elif isinstance(value, tuple):
                out[name] = [str(part) for part in cast("tuple[Any, ...]", value)]
            else:
                out[name] = value
        return out

    def to_wire(self) -> dict[str, Any]:
        """The contract's form, which the kind's schema validates and readers get: ids as TypeIDs."""
        out = self.to_json()
        for name, prefix in _ID_FIELDS.items():
            value = getattr(self, name)
            if value is not None:
                out[name] = encode(prefix, value)
        if self.inputs:
            out["inputs"] = [encode("res", result_id) for result_id in self.inputs]
        if self.session_candidates:
            out["session_candidates"] = [encode("ses", session_id) for session_id in self.session_candidates]
        return out

    @classmethod
    def from_json(cls, value: Mapping[str, Any]) -> ResultDetails:
        readers: dict[str, Callable[[Any], Any]] = {
            **{name: lambda raw: uuid.UUID(str(raw)) for name in _ID_FIELDS},
            **{name: lambda raw: parse_time(str(raw)) for name in _TIME_FIELDS},
            **{name: lambda raw: tuple(str(part) for part in cast("list[Any]", raw)) for name in _TUPLE_FIELDS},
            "inputs": lambda raw: tuple(uuid.UUID(str(part)) for part in cast("list[Any]", raw)),
            "session_candidates": lambda raw: tuple(uuid.UUID(str(part)) for part in cast("list[Any]", raw)),
            "dataset": lambda raw: DatasetRef.from_json(cast("Mapping[str, Any]", raw)),
        }
        values: dict[str, Any] = {}
        for item in fields(cls):
            if item.name in value and value[item.name] is not None:
                raw = value[item.name]
                values[item.name] = readers[item.name](raw) if item.name in readers else raw
        return cls(**values)


@dataclass(frozen=True, slots=True)
class ResultLinks(ValueObject):
    """The work a result belongs to (R33.2); the session, agent, device and member come from the producer."""

    project_id: uuid.UUID | None = None
    activity_id: uuid.UUID | None = None
    step_id: uuid.UUID | None = None
    item_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class HeldClaim(ValueObject):
    """The claim and fencing token the producer held while it made the result, when one applies."""

    claim_id: uuid.UUID
    fencing_token: int


def _uuid(value: uuid.UUID | None) -> str | None:
    return str(value) if value is not None else None


_ALLOWED: Final[dict[ResultState, tuple[str, ...]]] = {
    ResultState.RECORDED: ("check", "supersede"),
    ResultState.PASSED: ("approve", "check", "reject", "supersede"),
    ResultState.PARTIAL: ("check", "reject", "supersede"),
    ResultState.FAILED: ("check", "reject", "supersede"),
    ResultState.APPROVED: (),
    ResultState.REJECTED: (),
    ResultState.SUPERSEDED: (),
}


@dataclass(slots=True, eq=False)
class Result(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    kind: ResultKind
    natural_key: str
    source: ResultSource
    details: ResultDetails
    recorded_at: dt.datetime
    state: ResultState = ResultState.RECORDED
    project_id: uuid.UUID | None = None
    activity_id: uuid.UUID | None = None
    step_id: uuid.UUID | None = None
    item_id: uuid.UUID | None = None
    producer: Attribution | None = None
    """Who recorded it, whole (data-model.md, "Attribution columns"); None only for rows imported without one."""
    claim_id: uuid.UUID | None = None
    fencing_token: int | None = None
    superseded_by_result_id: uuid.UUID | None = None
    self_approved_single_member: bool = False
    version: int = 1
    kind_ref: str | None = None
    """The registry version its details follow; None only for rows recorded before kinds were registry data."""

    @classmethod
    def record(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        kind: ResultKind | str,
        definition: KindDefinition,
        details: ResultDetails,
        producer: Attribution,
        links: ResultLinks,
        now: dt.datetime,
        claim: HeldClaim | None = None,
        committed: Sequence[PathMention] = (),
    ) -> tuple[Result, list[EntryDraft]]:
        """A new result of a kind whose registry version ``definition`` names (the registry validated its details),
        observed when baton saw it itself (a git hook, a device hook), reported otherwise (R33.5). ``committed``: a
        commit's files, each a ``committed`` path of its ``result.recorded`` entry, so the journal finds the commit
        by any of them; no other kind names files."""
        chosen = parse_enum(ResultKind, kind, "/kind")
        details.validate()
        if committed and (chosen is not ResultKind.COMMIT or any(m.role != COMMITTED for m in committed)):
            raise ValueError("only a commit names files, each as a committed path")
        result = cls(
            id=id,
            org_id=org_id,
            kind=chosen,
            kind_ref=definition.ref,
            natural_key=details.natural_key(chosen, definition, id),
            source=ResultSource.OBSERVED if producer.trust.observed else ResultSource.REPORTED,
            details=details,
            recorded_at=now,
            project_id=links.project_id,
            activity_id=links.activity_id,
            step_id=links.step_id,
            item_id=links.item_id,
            producer=producer,
            claim_id=claim.claim_id if claim is not None else None,
            fencing_token=claim.fencing_token if claim is not None else None,
        )
        payload: dict[str, Any] = {
            "kind": chosen.value,
            "kind_ref": definition.ref,
            "natural_key": result.natural_key,
            "source": result.source.value,
            "activity": _uuid(links.activity_id),
            "step": _uuid(links.step_id),
            "item": _uuid(links.item_id),
            "details": details.to_json(),
        }
        return result, [EntryDraft("result.recorded", "result", id, payload, paths=tuple(committed))]

    @property
    def session_id(self) -> uuid.UUID | None:
        return self.producer.session_id if self.producer is not None else None

    @property
    def lane_id(self) -> uuid.UUID | None:
        return self.producer.lane_id if self.producer is not None else None

    @property
    def member_id(self) -> uuid.UUID | None:
        """The member the result was produced for: the producer, or whom a service account acted for."""
        if self.producer is None:
            return None
        return self.producer.member_id or self.producer.on_behalf_of

    @property
    def agent_id(self) -> uuid.UUID | None:
        return self.producer.agent_id if self.producer is not None else None

    @property
    def device_id(self) -> uuid.UUID | None:
        return self.producer.device_id if self.producer is not None else None

    @property
    def node(self) -> NodeRef:
        """The trace node this result is (ADR 0012, ADR 0032): a commit by its SHA, a file by its blob hash, a
        document version, report or deck as a document, a finding as a finding, others as results, by id."""
        match self.kind:
            case ResultKind.COMMIT:
                return NodeRef(NodeType.COMMIT, self.details.sha or "")
            case ResultKind.FILE:
                return NodeRef(NodeType.FILE, self.details.content_hash or "")
            case ResultKind.RELEASE_TAG:
                return NodeRef.of(NodeType.RELEASE, self.id)
            case ResultKind.DEPLOYMENT:
                return NodeRef.of(NodeType.DEPLOYMENT, self.id)
            case ResultKind.DOCUMENT_VERSION | ResultKind.REPORT | ResultKind.DECK:
                return NodeRef.of(NodeType.DOCUMENT, self.id)
            case ResultKind.FINDING:
                return NodeRef.of(NodeType.FINDING, self.id)
            case _:
                return NodeRef.of(NodeType.RESULT, self.id)

    @property
    def unattributed(self) -> bool:
        """No producing session: a commit made outside any session counts against coverage (R34.5)."""
        return self.session_id is None

    @property
    def brought_by_push(self) -> bool:
        """A commit only a push brought to baton (hooks.md "Pushed commits"): its session resolution says ``pushed``.
        Its member pushed it, which makes it nobody's work in person reports; a commit a hook recorded outside any
        session keeps counting as its member's, an empty first commit too. A commit of the commit kind's first
        version, which had no ``pushed``, reads as pushed when it has the shape the push gave it then: no session,
        resolution ``none``, no author, no parents and no paths."""
        if self.kind is not ResultKind.COMMIT:
            return False
        details = self.details
        if details.session_resolution == PUSHED:
            return True
        return (
            self.kind_ref == FIRST_COMMIT_KIND
            and self.session_id is None
            and details.session_resolution == "none"
            and details.author is None
            and not details.parents
            and not details.paths_changed
        )

    def allowed_events(self) -> list[str]:
        return list(_ALLOWED[self.state])

    def _require(self, event: str) -> None:
        if event not in _ALLOWED[self.state]:
            raise TransitionNotAllowed("result", self.state.value, event, self.allowed_events())

    def apply_check(self, check_id: uuid.UUID, outcome: CheckOutcome) -> list[EntryDraft]:
        """A check's outcome becomes the state; a newer outcome replaces an older one, and both stay (R33.7)."""
        self._require("check")
        target = ResultState(outcome.value)
        if target is self.state:
            return []
        previous = self.state
        self.state = target
        self.version += 1
        payload = {"from": previous.value, "to": target.value, "check": str(check_id)}
        return [EntryDraft("result.verification_changed", "result", self.id, payload)]

    def require_version(self, covers_version: int | None) -> None:
        """An approval that names the version it covers needs that version to be the current one (412)."""
        if covers_version is not None and covers_version != self.version:
            raise StaleVersion(self.version)

    def approve(
        self, *, evidence: Sequence[uuid.UUID], checks: frozenset[uuid.UUID], self_approved_single_member: bool
    ) -> None:
        """Approve against named checks of this result; the approval's own entry records it (approval.recorded)."""
        self._require("approve")
        if not evidence:
            raise ValidationFailed(
                "An approval names the checks it relied on.", errors=[("/evidence", "at least one check")]
            )
        for index, check_id in enumerate(evidence):
            if check_id not in checks:
                raise ValidationFailed(
                    "The evidence names a check that is not one of this result's.",
                    errors=[(f"/evidence/{index}", "not a check of this result")],
                )
        self.state = ResultState.APPROVED
        self.self_approved_single_member = self_approved_single_member
        self.version += 1

    def reject(self, *, approval_id: uuid.UUID, by_member_id: uuid.UUID) -> None:
        """Reject with a reason (checked by the approval); the producer hears of it through ``ResultRejected``."""
        self._require("reject")
        self.state = ResultState.REJECTED
        self.version += 1
        self.raise_event(
            ResultRejected(
                org_id=self.org_id,
                result_id=self.id,
                approval_id=approval_id,
                producer_member_id=self.member_id,
                rejected_by_member_id=by_member_id,
                project_id=self.project_id,
                kind=self.kind.value,
            )
        )

    def supersede(self, by_result_id: uuid.UUID, reason: SupersedeReason, *, actor: Attribution) -> list[EntryDraft]:
        """A newer result replaces this one: only its producing session or baton's own git hooks may say so."""
        self._require("supersede")
        producing = actor.session_id is not None and actor.session_id == self.session_id
        if not producing and actor.trust not in (TrustLevel.GIT_HOOK, TrustLevel.SYSTEM):
            raise Forbidden("Only the producing session or a git hook replaces a result.")
        self.state = ResultState.SUPERSEDED
        self.superseded_by_result_id = by_result_id
        self.version += 1
        payload = {"by": str(by_result_id), "reason": reason.value}
        return [EntryDraft("result.superseded", "result", self.id, payload)]
