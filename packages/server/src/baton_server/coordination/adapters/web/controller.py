"""``/v1/claims`` and ``/v1/checks`` (claims.md P1 to P9, P2): each operation sends its command or query on pyfly's
buses, the mutating ones through the command gateway (one unit with the idempotency key). Authorization follows
each operation's ``x-baton-authorization``; who holds a claim, and the project roles a break needs, are the
handlers' to check.

A denied request is committed (its ``claim.denied`` entry and row are the record of the refusal) and answers 409
``claim-conflict`` (or ``queue-full``) with the conflict answer in ``conflicts``, as the contract says.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from pyfly.container import rest_controller
from pyfly.cqrs import QueryBus
from pyfly.security import pre_authorize
from pyfly.web import Body, PathVar, QueryParam, Valid, get_mapping, post_mapping, request_mapping
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from baton_protocol.problems import ProblemType
from baton_server.coordination.adapters.web.models import (
    CheckRequestBody,
    ClaimBreakBody,
    ClaimRequestBody,
    ClaimTokenBody,
    ResourceRefBody,
)
from baton_server.coordination.adapters.web.representation import (
    check_body,
    claim_body,
    claims_body,
    claims_map_body,
    conflict_body,
    outcome_body,
    page_body,
)
from baton_server.coordination.application.claims import ClaimSpec, DatasetSpec, HeldToken, PartSpec
from baton_server.coordination.application.claims_map import MapRequest
from baton_server.coordination.application.commands import (
    BreakClaim,
    CheckAndClaim,
    CheckPaths,
    CheckSpec,
    ClaimQuery,
    GetClaim,
    GetClaimQueue,
    GetClaimsMap,
    ListClaims,
    ReleaseClaim,
    RenewClaim,
    RequestClaim,
    WithdrawClaim,
)
from baton_server.coordination.application.views import ClaimView, OutcomeView
from baton_server.coordination.domain.claims import ClaimState, Mode, ResourceKind
from baton_server.coordination.domain.claims_map import DEFAULT_DEPTH
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.web.as_of import StateReads, parse_as_of
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.problems import PROBLEM_JSON, problem_body, request_id
from baton_server.shared.web.representation import body_id, json_answer, path_id, query_bool, query_id

READ = "hasPermission('scope:read')"
CLAIMS = "hasPermission('scope:claims')"


def claim_spec(resource: ResourceRefBody, pointer: str, **request: Any) -> tuple[ClaimSpec, str | None]:
    """A ``ResourceRef`` as a claim request, and the human id of a work item (resolved by the handler)."""
    kind = ResourceKind(resource.kind)
    named_kind, _, named_name = (resource.named or "").partition(":")
    part = resource.part
    spec = ClaimSpec(
        kind=kind,
        source_id=body_id(resource.source, "src", f"{pointer}/source"),
        project_id=body_id(resource.project, "prj", f"{pointer}/project"),
        patterns=tuple(resource.patterns or ()),
        branch_scope=resource.branches,
        doc_uri=resource.uri,
        document=resource.document,
        part=PartSpec(
            part.scheme,
            id=part.id,
            path=tuple(part.path) if part.path is not None else None,
            sheet=part.sheet,
            range=part.range,
            pages=part.pages,
            quote=part.quote.model_dump(exclude_none=True) if part.quote is not None else None,
            label=part.label,
        )
        if part is not None
        else None,
        dataset=DatasetSpec(
            resource.dataset.namespace,
            resource.dataset.name,
            tuple({"key": pair.key, "value": pair.value} for pair in resource.dataset.partition or ()),
        )
        if resource.dataset is not None
        else None,
        named_kind=named_kind or None,
        named_name=named_name or None,
        activity_id=body_id(resource.activity, "act", f"{pointer}/activity"),
        **request,
    )
    if kind is ResourceKind.ITEM and resource.item is None:
        raise ValidationFailed("An item claim names its item.", errors=[(f"{pointer}/item", "required")])
    return spec, resource.item


def _required_id(value: str, prefix: str, pointer: str) -> uuid.UUID:
    found = body_id(value, prefix, pointer)
    if found is None:
        raise ValidationFailed(f"{pointer} is required.", errors=[(pointer, "required")])
    return found


def outcome_answer(view: OutcomeView) -> Answer:
    """200 with the outcome; a denial 409 with the conflict answer as the problem's ``conflicts``."""
    if view.outcome != "denied":
        return Answer(outcome_body(view))
    queue_full = view.claim.claim.ended_reason == "queue_full"
    slug = ProblemType.QUEUE_FULL if queue_full else ProblemType.CLAIM_CONFLICT
    detail = "The queue of this resource is full." if queue_full else view.text
    body = problem_body(
        slug,
        "Conflict",
        409,
        detail,
        request_id(),
        {"conflicts": [conflict_body(conflict) for conflict in view.conflicts]},
    )
    return Answer(body, 409, {"Content-Type": PROBLEM_JSON})


def claim_answer(view: ClaimView) -> Answer:
    return Answer(claim_body(view))


def _states(state: str | None, live: bool | None) -> tuple[ClaimState, ...]:
    if state is not None:
        try:
            chosen = ClaimState(state)
        except ValueError:
            raise ValidationFailed("state is a claim state.", errors=[("/query/state", "unknown state")]) from None
        return (chosen,)
    if live is True:
        return (ClaimState.GRANTED, ClaimState.WAITING)
    if live is False:
        return tuple(state for state in ClaimState if state.terminal)
    return ()


@rest_controller
@request_mapping("/v1")
class ClaimController:
    def __init__(self, gateway: CommandGateway, queries: QueryBus, reads: StateReads) -> None:
        self._gateway = gateway
        self._queries = queries
        self._reads = reads

    @get_mapping("/claims")
    @pre_authorize(READ)
    async def list_claims(
        self,
        project: QueryParam[str | None] = None,
        source: QueryParam[str | None] = None,
        state: QueryParam[str | None] = None,
        live: QueryParam[str | None] = None,
        holder: QueryParam[str | None] = None,
        kind: QueryParam[str | None] = None,
        covers: QueryParam[str | None] = None,
        overlaps: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        member = session = None
        me = holder == "me"
        if holder is not None and not me:
            if holder.startswith("ses_"):
                session = query_id(holder, "ses", "holder")
            else:
                member = query_id(holder, "mbr", "holder")
        try:
            chosen_kind = ResourceKind(kind) if kind is not None else None
        except ValueError:
            raise ValidationFailed("kind is a resource kind.", errors=[("/query/kind", "unknown kind")]) from None
        query = ClaimQuery(
            project_id=query_id(project, "prj", "project"),
            source_id=query_id(source, "src", "source"),
            states=_states(state, query_bool(live, "live")),
            holder_member_id=member,
            holder_session_id=session,
            holder_me=me,
            kind=chosen_kind,
            covers=covers,
            overlaps=overlaps,
            page=PageRequest.of(limit, cursor),
        )
        principal = current_principal()
        page, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(ListClaims(principal, query, moment))
        )
        return JSONResponse(page_body(page), headers=at.headers())

    @post_mapping("/claims")
    @pre_authorize(CLAIMS)
    async def create_claim(self, request: Request, body: Valid[Body[ClaimRequestBody]]) -> Response:
        spec, item = claim_spec(
            body.resource,
            "/resource",
            mode=Mode(body.mode),
            reason=body.reason,
            wait=body.wait,
            wait_time=dt.timedelta(minutes=body.wait_minutes) if body.wait_minutes is not None else None,
            created_via="api",
            session_id=body_id(body.session, "ses", "/session"),
            lane_id=body_id(body.lane, "lan", "/lane"),
        )
        return await self._gateway.send(request, RequestClaim(current_principal(), spec, item), outcome_answer)

    @get_mapping("/claims/{claim_id}")
    @pre_authorize(READ)
    async def get_claim(self, claim_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal, found = current_principal(), path_id(claim_id, "clm", "claim")
        view, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(GetClaim(principal, found, moment))
        )
        return JSONResponse(claim_body(view), headers=at.headers())

    @get_mapping("/claims/{claim_id}/queue")
    @pre_authorize(READ)
    async def get_claim_queue(self, claim_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal, found = current_principal(), path_id(claim_id, "clm", "claim")
        views, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(GetClaimQueue(principal, found, moment))
        )
        return JSONResponse(claims_body(views), headers=at.headers())

    @get_mapping("/projects/{project_id}/claims-map")
    @pre_authorize(READ)
    async def get_claims_map(
        self,
        project_id: PathVar[str],
        source: QueryParam[str | None] = None,
        under: QueryParam[str | None] = None,
        depth: QueryParam[int | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        request = MapRequest(
            project_id=path_id(project_id, "prj", "project"),
            source_id=query_id(source, "src", "source"),
            under=under,
            depth=DEFAULT_DEPTH if depth is None else depth,
            page=PageRequest.of(limit, cursor),
        )
        view, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(GetClaimsMap(principal, request, moment))
        )
        return JSONResponse(claims_map_body(view), headers=at.headers())

    @post_mapping("/claims/{claim_id}:renew")
    @pre_authorize(CLAIMS)
    async def renew_claim(
        self, request: Request, claim_id: PathVar[str], body: Valid[Body[ClaimTokenBody]]
    ) -> Response:
        command = RenewClaim(current_principal(), path_id(claim_id, "clm", "claim"), body.fencing_token)
        return await self._gateway.send(request, command, claim_answer)

    @post_mapping("/claims/{claim_id}:release")
    @pre_authorize(CLAIMS)
    async def release_claim(
        self, request: Request, claim_id: PathVar[str], body: Valid[Body[ClaimTokenBody]]
    ) -> Response:
        command = ReleaseClaim(current_principal(), path_id(claim_id, "clm", "claim"), body.fencing_token)
        return await self._gateway.send(request, command, claim_answer)

    @post_mapping("/claims/{claim_id}:withdraw")
    @pre_authorize(CLAIMS)
    async def withdraw_claim(self, request: Request, claim_id: PathVar[str]) -> Response:
        command = WithdrawClaim(current_principal(), path_id(claim_id, "clm", "claim"))
        return await self._gateway.send(request, command, claim_answer)

    @post_mapping("/claims/{claim_id}:break")
    @pre_authorize(CLAIMS)
    async def break_claim(
        self, request: Request, claim_id: PathVar[str], body: Valid[Body[ClaimBreakBody]]
    ) -> Response:
        command = BreakClaim(
            current_principal(), path_id(claim_id, "clm", "claim"), body.reason, confirm_active=body.confirm_active
        )
        return await self._gateway.send(request, command, claim_answer)


@rest_controller
@request_mapping("/v1")
class CheckController:
    def __init__(self, gateway: CommandGateway, queries: QueryBus) -> None:
        self._gateway = gateway
        self._queries = queries

    @post_mapping("/checks")
    @pre_authorize(READ)
    async def check_paths(self, request: Request, body: Valid[Body[CheckRequestBody]]) -> Response:
        principal = current_principal()
        check = check_spec(principal, body)
        if body.auto_claim:
            return await self._gateway.send(
                request, CheckAndClaim(principal, check), lambda view: Answer(check_body(view))
            )
        return json_answer(check_body(await self._queries.query(CheckPaths(principal, check))))


def check_spec(principal: Principal, body: CheckRequestBody) -> CheckSpec:
    """A ``CheckRequest`` as the check the handlers run; a session other than the token's is refused."""
    session = body_id(body.session, "ses", "/session")
    if session is not None and session != principal.session_id:
        raise ValidationFailed(
            "A check names the session of its token.", errors=[("/session", "not the token's session")]
        )
    return CheckSpec(
        source_id=body_id(body.source, "src", "/source"),
        project_id=body_id(body.project, "prj", "/project"),
        branch=body.branch,
        mode=Mode(body.mode) if body.mode is not None else None,
        paths=tuple(body.paths or ()),
        resources=tuple(
            claim_spec(resource, f"/resources/{index}")[0] for index, resource in enumerate(body.resources or ())
        ),
        held_tokens=tuple(
            HeldToken(_required_id(held.claim, "clm", f"/held_tokens/{index}/claim"), held.fencing_token)
            for index, held in enumerate(body.held_tokens or ())
        ),
        auto_claim=body.auto_claim,
        own_branch=body.own_branch,
    )
