"""Coordination's commands and queries on pyfly's CQRS buses, shared by REST, MCP and the hook endpoints (R11.3).

Each message carries the caller's ``Principal`` first; its handler opens the unit of work (``@transactional``) and
answers a view the web adapter renders as the contract's body (``adapters.web.representation``).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from pyfly.cqrs import Command, Query

from baton_server.coordination.application.claims import ClaimSpec, HeldToken
from baton_server.coordination.application.claims_map import ClaimsMapView, MapRequest
from baton_server.coordination.application.views import CheckView, ClaimView, OutcomeView
from baton_server.coordination.domain.claims import Claim, ClaimState, Mode, ResourceKind
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal


@dataclass(frozen=True)
class RequestClaim(Command[OutcomeView]):
    """createClaim (P1): granted, renewed, covered, upgraded, waiting, advised or denied. A work item is named by
    its human id (``item_human_id``), which the handler resolves."""

    principal: Principal
    spec: ClaimSpec
    item_human_id: str | None = None


@dataclass(frozen=True)
class RenewClaim(Command[ClaimView]):
    principal: Principal
    claim_id: uuid.UUID
    fencing_token: int


@dataclass(frozen=True)
class ReleaseClaim(Command[ClaimView]):
    principal: Principal
    claim_id: uuid.UUID
    fencing_token: int


@dataclass(frozen=True)
class WithdrawClaim(Command[ClaimView]):
    principal: Principal
    claim_id: uuid.UUID


@dataclass(frozen=True)
class BreakClaim(Command[ClaimView]):
    principal: Principal
    claim_id: uuid.UUID
    reason: str
    confirm_active: bool = False


@dataclass(frozen=True, slots=True)
class CheckSpec:
    """checkPaths: paths of one source (or of a project's single binding) on one branch, or other resources."""

    source_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    branch: str | None = None
    mode: Mode | None = None
    paths: tuple[str, ...] = ()
    resources: tuple[ClaimSpec, ...] = ()
    held_tokens: tuple[HeldToken, ...] = ()
    auto_claim: bool = False
    reason: str | None = None
    own_branch: str | None = None
    session_id: uuid.UUID | None = None
    """The session the check answers as: the token's own, or a live session of the caller's member (D315)."""


@dataclass(frozen=True)
class CheckPaths(Query[CheckView]):
    """checkPaths without ``auto_claim``: read-only (baton who, the pull request check)."""

    principal: Principal
    check: CheckSpec


@dataclass(frozen=True)
class CheckAndClaim(Command[CheckView]):
    """checkPaths with ``auto_claim``: the paths answered ok are claimed in the same unit."""

    principal: Principal
    check: CheckSpec


@dataclass(frozen=True, slots=True)
class ClaimQuery:
    """listClaims' filters; ``holder`` is a member, a session, or the caller (``me``)."""

    project_id: uuid.UUID | None = None
    source_id: uuid.UUID | None = None
    states: tuple[ClaimState, ...] = ()
    holder_member_id: uuid.UUID | None = None
    holder_session_id: uuid.UUID | None = None
    holder_me: bool = False
    kind: ResourceKind | None = None
    covers: str | None = None
    overlaps: str | None = None
    page: PageRequest = field(default_factory=PageRequest)


@dataclass(frozen=True)
class WaitingBehind(Query[dict[uuid.UUID, list[ClaimView]]]):
    """For each of ``claims`` the reader holds, the waiting claims of its scope that conflict with it, in line order
    and whatever their kind or source: a document claim waits behind the path claim of a folder that syncs its
    library (D75). Waiters of projects the reader may not see are left out (D185); a claim nobody waits behind is
    absent."""

    principal: Principal
    claims: tuple[Claim, ...]


@dataclass(frozen=True)
class BlockingClaims(Query[dict[uuid.UUID, list[ClaimView]]]):
    """For each of ``claims`` the reader waits with, the granted claims of its scope that conflict with it, oldest
    grant first and whatever their kind or source: a path claim of a folder that syncs a library is blocked by a
    granted document claim of that library (D75). Granted claims of projects the reader may not see are left out
    (D185); at most ``GRANTED_PER_SCOPE`` granted claims are read per scope; a claim nothing blocks is absent."""

    principal: Principal
    claims: tuple[Claim, ...]


@dataclass(frozen=True)
class ListClaims(Query[Page[ClaimView]]):
    """``moment``: read as of a past moment (``as_of``, ADR 0036); None reads the present."""

    principal: Principal
    query: ClaimQuery
    moment: AsOf | None = None


@dataclass(frozen=True)
class GetClaim(Query[ClaimView]):
    principal: Principal
    claim_id: uuid.UUID
    moment: AsOf | None = None


@dataclass(frozen=True)
class GetClaimQueue(Query[list[ClaimView]]):
    """The waiting requests that overlap a claim, in queue order."""

    principal: Principal
    claim_id: uuid.UUID
    moment: AsOf | None = None


@dataclass(frozen=True)
class MemberHasClaims(Query[bool]):
    """Whether the caller's member holds or waits for a claim, or ever did, in the organization, in any state and any
    project: the caller's own records only, so no project visibility applies (the board's ``first_time``)."""

    principal: Principal


@dataclass(frozen=True)
class CountSessionClaims(Query[dict[uuid.UUID, int]]):
    """How many live claims each of the sessions holds (0 for none): what an answer that lists a few claims of each
    session says it leaves out."""

    principal: Principal
    session_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True)
class GetClaimsMap(Query[ClaimsMapView]):
    """getClaimsMap: the tree of claimed and journaled paths of one source of a project (OQ-8, ADR 0046)."""

    principal: Principal
    request: MapRequest
    moment: AsOf | None = None
