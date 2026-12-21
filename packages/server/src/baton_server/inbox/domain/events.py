"""Facts the inbox publishes to other contexts, in the transaction that caused them (shared.kernel.facts)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.principal import Principal


@dataclass(frozen=True, slots=True)
class TeamAssignmentTaken:
    """A member took a team assignment from the inbox (R37.1): the work context makes them the assignee."""

    org_id: uuid.UUID
    ref_type: str
    ref_id: str
    member_id: uuid.UUID
    attribution: Attribution
    agent_id: uuid.UUID | None = None
    """An agent that took the work for itself; None when the member (or an agent for its person) takes it."""
    principal: Principal | None = None
    """Who took it, for the assignment rule the work context runs in the same unit."""


@dataclass(frozen=True, slots=True)
class StepApprovalAnswered:
    """An approver answered a run step's approval request and the ledger recorded the approval (``approval.recorded``).

    Published in the answer's unit, so the execution context's playbook runs close the step in the same transaction:
    the last approval a step needs closes it with the outcome approved, a rejection with the outcome its definition
    gives a rejection (R37.10, ADR 0043 decision 9). ``approvals_needed`` is what was missing before this answer.
    """

    org_id: uuid.UUID
    run_id: uuid.UUID
    step_id: uuid.UUID
    request_id: uuid.UUID
    approval_id: uuid.UUID
    approved: bool
    approvals_needed: int
    approver: Attribution


@dataclass(frozen=True, slots=True)
class TakeAccepted:
    """A decider accepted a take request (D139, R56.4): the context that holds the unit (``item:<id>`` for work,
    ``step:<stp_ id>`` for execution) assigns it to the requester through the assignment rule, in the answer's unit,
    with the request as its reason; a refusal there undoes the answer."""

    org_id: uuid.UUID
    request_id: uuid.UUID
    unit: str
    project_id: uuid.UUID | None
    take_for: str
    """``person``: the requester's person; ``agent``: the requesting agent itself."""
    requester: Attribution
    decider: Attribution
    decider_principal: Principal
    """The decider as they answered, for the assignment rule the unit's context runs in the same unit."""
    confirmed_tool: bool = False
    session_is_own_chat: bool = False


# The language of take requests, shared with the contexts that open them (work's items, execution's steps).


class TakeFor(StrEnum):
    """Who a take request asks the work for: the requester's person, or the requesting agent itself."""

    PERSON = "person"
    AGENT = "agent"


class DeciderBasis(StrEnum):
    """Why baton chose the decider (R56.3): the work's accountable, else the plan's owner, else a maintainer."""

    ACCOUNTABLE = "accountable"
    PLAN_OWNER = "plan_owner"
    MAINTAINER = "maintainer"


class PassReason(StrEnum):
    AWAY = "away"
    NO_ROLE = "no_role"


@dataclass(frozen=True, slots=True)
class PassedOver:
    """A decider a take request passed over, and why: away until a date, or no longer holding the role."""

    member_id: uuid.UUID
    reason: PassReason
    until: dt.date | None = None

    def wire(self) -> dict[str, str | None]:
        return {
            "member": str(self.member_id),
            "reason": self.reason.value,
            "until": self.until.isoformat() if self.until is not None else None,
        }


@dataclass(frozen=True, slots=True)
class Decider:
    """The decider baton chose for a take request, why, and whom it passed over on the way."""

    member_id: uuid.UUID
    basis: DeciderBasis
    passed_over: tuple[PassedOver, ...] = ()


def choose_decider(
    chain: Sequence[tuple[DeciderBasis, uuid.UUID]],
    *,
    away: Mapping[uuid.UUID, dt.date | None],
    with_role: Collection[uuid.UUID],
    requester: uuid.UUID | None = None,
) -> Decider | None:
    """The first of the chain (the work's accountable, its plan's owner, then the project's maintainers in member id
    order) who holds a role in the project and is not away; the requester never decides their own request. ``away``
    maps who is away today to the last day of their absence (R56.3). None when nobody can decide."""
    passed: list[PassedOver] = []
    seen: set[uuid.UUID] = set()
    for basis, member in chain:
        if member in seen or member == requester:
            continue
        seen.add(member)
        if member not in with_role:
            passed.append(PassedOver(member, PassReason.NO_ROLE))
        elif member in away:
            passed.append(PassedOver(member, PassReason.AWAY, away[member]))
        else:
            return Decider(member, basis, tuple(passed))
    return None
