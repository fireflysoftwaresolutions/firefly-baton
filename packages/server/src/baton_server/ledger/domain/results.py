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
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields
from enum import StrEnum
from typing import Any, Final, cast

from pyfly.domain import AggregateRoot, ValueObject

from baton_protocol.canonical import format_time, parse_time
from baton_protocol.paths import InvalidPathError, normalize_document_uri, validate_wire_path
from baton_server.ledger.domain.events import ResultRejected
from baton_server.ledger.domain.refs import NodeRef, NodeType
from baton_server.ledger.domain.values import bounded_text, parse_enum
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import Forbidden, StaleVersion, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import EntryDraft

NATURAL_KEY_LIMIT: Final = 600
_GIT_OBJECT: Final = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
_DIGEST: Final = re.compile(r"^[0-9a-f]{64}$")
_CONTENT_HASH: Final = re.compile(r"^[0-9A-Za-z:+/=_-]{8,160}$")


class ResultKind(StrEnum):
    COMMIT = "commit"
    PULL_REQUEST = "pull_request"
    CI_RUN = "ci_run"
    RELEASE_TAG = "release_tag"
    DEPLOYMENT = "deployment"
    DOCUMENT_VERSION = "document_version"
    FILE = "file"
    TEST_REPORT = "test_report"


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


# The details each kind carries (R33.1): the fields its natural key needs, then the ones it may add.
_KIND_FIELDS: Final[dict[ResultKind, tuple[frozenset[str], frozenset[str]]]] = {
    ResultKind.COMMIT: (
        frozenset({"repository", "sha"}),
        frozenset({"branch", "parents", "paths_changed", "author"}),
    ),
    ResultKind.PULL_REQUEST: (frozenset({"url"}), frozenset({"number", "pr_state"})),
    ResultKind.CI_RUN: (frozenset({"system", "run_id"}), frozenset({"url", "ci_outcome"})),
    ResultKind.RELEASE_TAG: (frozenset({"repository", "tag"}), frozenset({"tag_target"})),
    ResultKind.DEPLOYMENT: (frozenset({"environment", "deploy_version", "deployed_at"}), frozenset()),
    ResultKind.DOCUMENT_VERSION: (frozenset({"uri", "document_version_id"}), frozenset({"content_hash"})),
    ResultKind.FILE: (frozenset({"repository", "path", "content_hash"}), frozenset()),
    ResultKind.TEST_REPORT: (frozenset({"digest"}), frozenset({"format", "passed", "failed", "skipped"})),
}
_PR_STATES: Final = frozenset({"open", "merged", "closed"})
_CI_OUTCOMES: Final = frozenset({"passed", "failed", "canceled", "partial"})
_REPORT_FORMATS: Final = frozenset({"junit", "pytest", "tap", "other"})


def _bad(field_name: str, message: str) -> ValidationFailed:
    return ValidationFailed(message, errors=[(f"/details/{field_name}", message)])


def _short(value: str | None, name: str, maximum: int) -> None:
    if value is not None:
        bounded_text(value, pointer=f"/details/{name}", minimum=1, maximum=maximum)


def _count(value: int | None, name: str) -> None:
    if value is not None and value < 0:
        raise _bad(name, "a count of zero or more")


@dataclass(frozen=True, slots=True)
class ResultDetails(ValueObject):
    """The kind-specific fields of ``ResultDetails`` (contracts/openapi.yaml), ids as UUIDs. No contents."""

    repository: uuid.UUID | None = None
    sha: str | None = None
    branch: str | None = None
    parents: tuple[str, ...] = ()
    paths_changed: int | None = None
    author: uuid.UUID | None = None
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

    def present(self) -> frozenset[str]:
        return frozenset(f.name for f in fields(self) if getattr(self, f.name) not in (None, ()))

    def validate_for(self, kind: ResultKind) -> None:
        """422 for a field the kind needs and lacks, a field of another kind, or a value out of shape."""
        required, optional = _KIND_FIELDS[kind]
        present = self.present()
        for name in sorted(required - present):
            raise _bad(name, f"a {kind.value} result needs {name}")
        for name in sorted(present - required - optional):
            raise _bad(name, f"{name} is not a field of a {kind.value} result")
        for name in ("sha", "tag_target"):
            value = getattr(self, name)
            if value is not None and _GIT_OBJECT.match(value) is None:
                raise _bad(name, "a git object id (40 or 64 lowercase hexadecimal digits)")
        if any(_GIT_OBJECT.match(parent) is None for parent in self.parents) or len(self.parents) > 16:
            raise _bad("parents", "at most 16 git object ids")
        if self.digest is not None and _DIGEST.match(self.digest) is None:
            raise _bad("digest", "a SHA-256 in 64 lowercase hexadecimal digits")
        if self.content_hash is not None and _CONTENT_HASH.match(self.content_hash) is None:
            raise _bad("content_hash", "a hash of 8 to 160 characters")
        if kind is ResultKind.FILE and self.content_hash is not None and _GIT_OBJECT.match(self.content_hash) is None:
            raise _bad("content_hash", "a file's content hash is its git blob hash")
        if self.url is not None and (not self.url.startswith(("https://", "http://")) or len(self.url) > 2_000):
            raise _bad("url", "an http or https URL of at most 2,000 characters")
        if self.pr_state is not None and self.pr_state not in _PR_STATES:
            raise _bad("pr_state", "open, merged or closed")
        if self.ci_outcome is not None and self.ci_outcome not in _CI_OUTCOMES:
            raise _bad("ci_outcome", "passed, failed, canceled or partial")
        if self.format is not None and self.format not in _REPORT_FORMATS:
            raise _bad("format", "junit, pytest, tap or other")
        if self.number is not None and self.number < 1:
            raise _bad("number", "a pull request number of 1 or more")
        if self.deployed_at is not None and self.deployed_at.tzinfo is None:
            raise _bad("deployed_at", "a time with its offset")
        if self.path is not None:
            try:
                validate_wire_path(self.path)
            except InvalidPathError as error:
                raise _bad("path", "a repository-relative path") from error
        for name, maximum in (
            ("branch", 255),
            ("system", 60),
            ("run_id", 200),
            ("tag", 255),
            ("environment", 60),
            ("deploy_version", 120),
            ("uri", 2_000),
            ("document_version_id", 200),
        ):
            _short(getattr(self, name), name, maximum)
        for name in ("paths_changed", "passed", "failed", "skipped"):
            _count(getattr(self, name), name)

    def natural_key(self, kind: ResultKind) -> str:
        """The key one result of this kind has at most once while it is not superseded (``results_natural_uq``)."""
        match kind:
            case ResultKind.COMMIT:
                key = f"commit:{self.repository}:{self.sha}"
            case ResultKind.PULL_REQUEST:
                key = f"pr:{self.url}"
            case ResultKind.CI_RUN:
                key = f"ci:{self.system}:{self.run_id}"
            case ResultKind.RELEASE_TAG:
                key = f"tag:{self.repository}:{self.tag}"
            case ResultKind.DEPLOYMENT:
                deployed = format_time(self.deployed_at) if self.deployed_at is not None else ""
                key = f"deploy:{self.environment}:{self.deploy_version}:{deployed}"
            case ResultKind.DOCUMENT_VERSION:
                key = f"docv:{normalize_document_uri(self.uri or '')}#{self.document_version_id}"
            case ResultKind.FILE:
                key = f"file:{self.repository}:{self.path}:{self.content_hash}"
            case ResultKind.TEST_REPORT:
                key = f"test:{self.digest}"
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
            elif isinstance(value, tuple):
                out[name] = [str(part) for part in cast("tuple[str, ...]", value)]
            else:
                out[name] = value
        return out

    @classmethod
    def from_json(cls, value: Mapping[str, Any]) -> ResultDetails:
        values: dict[str, Any] = {}
        for item in fields(cls):
            if item.name not in value:
                continue
            raw = value[item.name]
            if item.name in ("repository", "author"):
                values[item.name] = uuid.UUID(str(raw))
            elif item.name == "deployed_at":
                values[item.name] = parse_time(str(raw))
            elif item.name == "parents":
                values[item.name] = tuple(str(parent) for parent in cast("list[Any]", raw))
            else:
                values[item.name] = raw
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

    @classmethod
    def record(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        kind: ResultKind | str,
        details: ResultDetails,
        producer: Attribution,
        links: ResultLinks,
        now: dt.datetime,
        claim: HeldClaim | None = None,
    ) -> tuple[Result, list[EntryDraft]]:
        """A new result, observed when baton saw it itself (a git hook, a device hook), reported otherwise (R33.5)."""
        chosen = parse_enum(ResultKind, kind, "/kind")
        details.validate_for(chosen)
        result = cls(
            id=id,
            org_id=org_id,
            kind=chosen,
            natural_key=details.natural_key(chosen),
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
            "natural_key": result.natural_key,
            "source": result.source.value,
            "activity": _uuid(links.activity_id),
            "step": _uuid(links.step_id),
            "item": _uuid(links.item_id),
            "details": details.to_json(),
        }
        return result, [EntryDraft("result.recorded", "result", id, payload)]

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
        """The trace node this result is (ADR 0012): a commit by its SHA, a file by its blob hash, others by id."""
        match self.kind:
            case ResultKind.COMMIT:
                return NodeRef(NodeType.COMMIT, self.details.sha or "")
            case ResultKind.FILE:
                return NodeRef(NodeType.FILE, self.details.content_hash or "")
            case ResultKind.RELEASE_TAG:
                return NodeRef.of(NodeType.RELEASE, self.id)
            case ResultKind.DEPLOYMENT:
                return NodeRef.of(NodeType.DEPLOYMENT, self.id)
            case ResultKind.DOCUMENT_VERSION:
                return NodeRef.of(NodeType.DOCUMENT, self.id)
            case _:
                return NodeRef.of(NodeType.RESULT, self.id)

    @property
    def unattributed(self) -> bool:
        """No producing session: a commit made outside any session counts against coverage (R34.5)."""
        return self.session_id is None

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
