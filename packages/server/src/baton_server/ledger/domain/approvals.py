"""Approvals (R33.6, R33.8, D10): a verdict on a result, a step, a plan or an item, against named evidence.

The approver is never the member on whose behalf the work was done, nor the session that produced it. In an
organization with exactly one member, that member's approval from another session is allowed when policy keeps
the default, and every view labels it "self-approved (one-member organization)". An agent approves only kinds of
work the policy lists (OQ-11); any other approval through a token an agent holds, the device token without a used
person confirmation included, answers 403 ``person-required`` (ADR 0047).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final, cast

from pyfly.domain import AggregateRoot, ValueObject

from baton_protocol.problems import ProblemType
from baton_server.ledger.domain.values import REASON_LIMIT, require_reason
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import Forbidden, PersonRequired, ValidationFailed
from baton_server.shared.kernel.events import EntryDraft, TextField

EVIDENCE_LIMIT: Final = 50
SELF_APPROVED_LABEL: Final = "self-approved (one-member organization)"
"""How every view names an approval the only member of a one-member organization gave through an agent (R33.8)."""


class TargetKind(StrEnum):
    RESULT = "result"
    STEP = "step"
    PLAN = "plan"
    ITEM = "item"


class Verdict(StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"


class EvidenceKind(StrEnum):
    """What an approval relies on: checks, or for a run step that requires no check the results it produced (D124)."""

    CHECK = "check"
    RESULT = "result"


@dataclass(frozen=True, slots=True)
class Producer(ValueObject):
    """Who made what is being approved: the member it was done for and the session that did it."""

    member_id: uuid.UUID | None
    session_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class ApprovalRules(ValueObject):
    """The policy's approvals section and the organization's size, as the approval needs them."""

    single_member_organization: bool
    single_member_self_approval: bool = True
    agent_approvals_for: frozenset[str] = frozenset()
    kind_of_work: str | None = None

    @property
    def agents_may_approve(self) -> bool:
        return self.kind_of_work is not None and self.kind_of_work in self.agent_approvals_for


def self_approved(
    approver: Attribution,
    producer: Producer,
    rules: ApprovalRules,
    *,
    as_person: bool,
    console_path: str = "/inbox",
) -> bool:
    """Whether a result's approval is the one-member organization's self-approval; 403 when it may not be made.

    ``as_person``: the call acts as the person (``channel_of`` is not ``AGENT``: the console, an admin token, the
    device token with a used person confirmation, or a host-confirmed chat answer) and names no agent's session.
    The caller decides it from the principal, never from ``approver.agent_id`` alone, which a device token leaves
    empty. Anything else is an agent, which approves only the kinds of work the policy lists (``person-required``
    with ``console_path`` otherwise).

    Plans and steps are checked by the contexts that own them (who may approve a plan is the plan's rule); they
    record their approval with the flag this function, or their own rule, gave.
    """
    if approver.member_id is None:
        raise Forbidden("Approvals are made by a member or that member's agent.")
    if approver.session_id is not None and approver.session_id == producer.session_id:
        raise Forbidden("The session that produced the work cannot approve it.", slug=ProblemType.SELF_APPROVAL)
    own = producer.member_id is not None and approver.member_id == producer.member_id
    single = rules.single_member_organization and rules.single_member_self_approval
    if own and not single:
        raise Forbidden(
            "The member the work was done for cannot approve it; ask another member.", slug=ProblemType.SELF_APPROVAL
        )
    if not as_person and not (own and single) and not rules.agents_may_approve:
        raise PersonRequired(
            "The policy does not let agents approve this kind of work; your person approves it.",
            console_path=console_path,
        )
    return own and single


WROTE_TARGETS: Final = frozenset({TargetKind.RESULT, TargetKind.STEP})
"""What an approval keeps its approver's inputs for: a result or a run step, never a plan or an item."""
WROTE_LISTED: Final = 20
"""``ApproverWrote.inputs`` names at most this many."""


@dataclass(frozen=True, slots=True)
class ApproverWrote(ValueObject):
    """The inputs of what an approval approved that its approver wrote, as they were when it was given (D454): how many,
    and the first 20, oldest first, each by its result id and the version it had then. Never changed afterwards."""

    count: int
    inputs: tuple[tuple[uuid.UUID, int], ...] = ()

    def __post_init__(self) -> None:
        if len(self.inputs) > WROTE_LISTED or self.count < len(self.inputs):
            raise ValueError("an approval keeps the count and at most 20 of the inputs its approver wrote")

    def stored(self) -> dict[str, Any]:
        """``approvals.approver_wrote``: result ids and versions, never titles or text."""
        return {"count": self.count, "inputs": [{"result_id": str(r), "version": v} for r, v in self.inputs]}

    def payload(self) -> dict[str, Any]:
        """``approval.recorded.approver_wrote`` (contracts/events.md)."""
        return {"count": self.count, "inputs": [{"result": str(r), "version": v} for r, v in self.inputs]}

    @classmethod
    def from_stored(cls, value: Mapping[str, Any]) -> ApproverWrote:
        inputs = cast("list[Mapping[str, Any]]", value.get("inputs") or [])
        return cls(int(value["count"]), tuple((uuid.UUID(str(i["result_id"])), int(i["version"])) for i in inputs))


@dataclass(slots=True, eq=False)
class Approval(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    target_kind: TargetKind
    target_id: uuid.UUID
    verdict: Verdict
    approver: Attribution
    """Who approved or rejected, whole (data-model.md, "Attribution columns"); always a member or its agent."""
    created_at: dt.datetime
    covers_version: int | None = None
    evidence_check_ids: tuple[uuid.UUID, ...] = field(default_factory=tuple[uuid.UUID, ...])
    reason: TextField | None = None
    self_approved_single_member: bool = False
    evidence_result_ids: tuple[uuid.UUID, ...] = field(default_factory=tuple[uuid.UUID, ...])
    """For a run step that requires no check: the results it produced (D124); then ``evidence_check_ids`` is empty."""
    approver_wrote: ApproverWrote | None = None
    """An approval of a result or a run step: the inputs its approver wrote (D454); None for a rejection, a plan or an
    item."""

    @property
    def evidence_kind(self) -> EvidenceKind:
        return EvidenceKind.RESULT if self.evidence_result_ids else EvidenceKind.CHECK

    @property
    def evidence(self) -> tuple[uuid.UUID, ...]:
        return self.evidence_result_ids or self.evidence_check_ids

    @property
    def approver_member_id(self) -> uuid.UUID:
        member = self.approver.member_id
        if member is None:
            raise ValueError("an approval is made by a member")
        return member

    @property
    def approver_agent_id(self) -> uuid.UUID | None:
        return self.approver.agent_id

    @property
    def approver_session_id(self) -> uuid.UUID | None:
        return self.approver.session_id

    @classmethod
    def record(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        target_kind: TargetKind,
        target_id: uuid.UUID,
        verdict: Verdict,
        approver: Attribution,
        now: dt.datetime,
        self_approved_single_member: bool = False,
        covers_version: int | None = None,
        evidence: Sequence[uuid.UUID] = (),
        reason: TextField | None = None,
        evidence_kind: EvidenceKind = EvidenceKind.CHECK,
        approver_wrote: ApproverWrote | None = None,
    ) -> tuple[Approval, list[EntryDraft]]:
        """``approver_wrote`` is kept only with an approval of a result or a run step, never with a rejection."""
        if len(evidence) > EVIDENCE_LIMIT:
            raise ValidationFailed(
                "An approval names at most 50 pieces of evidence.", errors=[("/evidence", "too many")]
            )
        if len(set(evidence)) != len(evidence):
            raise ValidationFailed("The evidence names one record twice.", errors=[("/evidence", "duplicates")])
        if reason is not None and len(reason.text) > REASON_LIMIT:
            raise ValidationFailed("A reason is at most 2,000 characters.", errors=[("/reason", "too long")])
        if verdict is Verdict.REJECTED:
            reason = require_reason(reason)
        flagged = self_approved_single_member
        if approver.member_id is None:
            raise Forbidden("Approvals are made by a member or that member's agent.")
        kept = approver_wrote if verdict is Verdict.APPROVED and target_kind in WROTE_TARGETS else None
        approval = cls(
            id=id,
            org_id=org_id,
            target_kind=target_kind,
            target_id=target_id,
            verdict=verdict,
            approver=approver,
            created_at=now,
            covers_version=covers_version,
            evidence_check_ids=tuple(evidence) if evidence_kind is EvidenceKind.CHECK else (),
            evidence_result_ids=tuple(evidence) if evidence_kind is EvidenceKind.RESULT else (),
            reason=reason if reason is not None and reason.text else None,
            self_approved_single_member=flagged,
            approver_wrote=kept,
        )
        payload: dict[str, Any] = {
            "target_kind": target_kind.value,
            "target": str(target_id),
            "verdict": verdict.value,
            "covers_version": covers_version,
            "evidence": [str(record) for record in evidence],
            "evidence_kind": evidence_kind.value,
            "self_approved_single_member": flagged,
        }
        if kept is not None:
            payload["approver_wrote"] = kept.payload()
        texts = (approval.reason,) if approval.reason is not None else ()
        return approval, [EntryDraft("approval.recorded", "approval", id, payload, texts)]
