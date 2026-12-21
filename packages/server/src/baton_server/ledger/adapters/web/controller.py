"""``/v1/results``, ``/v1/trace`` and ``/v1/accounting`` (R33, R34, R36): each operation sends its command or query
on pyfly's buses, the mutating ones through the command gateway (one unit with the idempotency key). Authorization
follows each operation's ``x-baton-authorization``; who may approve, and what a reader may see, is the handler's.

Registry kinds of revision three (``kind_ref``, check kinds other than tests and ci, a check's ``evidence``) answer
422 until the schema registry validates them.
"""

from __future__ import annotations

from typing import Any

from pyfly.container import rest_controller
from pyfly.cqrs import QueryBus
from pyfly.security import pre_authorize
from pyfly.web import Body, PathVar, QueryParam, Valid, get_mapping, post_mapping, request_mapping
from starlette.requests import Request
from starlette.responses import Response

from baton_server.ledger.adapters.web.models import (
    ApprovalCreate,
    CheckCreate,
    ResultCreate,
    ResultDetailsBody,
    TraceLinkCreate,
)
from baton_server.ledger.application.commands import (
    AccountingEstimates,
    AccountingExport,
    AccountingTime,
    ApproveResult,
    CreateTraceLink,
    GetResult,
    ListResults,
    RecordCheck,
    RecordResult,
    RejectResult,
    WalkTrace,
)
from baton_server.ledger.domain.results import HeldClaim, ResultDetails
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.representation import (
    body_id,
    body_ids,
    json_answer,
    path_id,
    query_bool,
    query_id,
    query_time,
)

READ = "hasPermission('scope:read')"
LEDGER = "hasPermission('scope:ledger')"
CHECK_KINDS = frozenset({"tests", "ci"})


def _not_yet(pointer: str) -> ValidationFailed:
    return ValidationFailed(
        f"{pointer.removeprefix('/')} comes with the schema registry; leave it out for now.",
        errors=[(pointer, "not supported yet")],
    )


def details_of(body: ResultDetailsBody) -> ResultDetails:
    """The domain's details from the contract's: TypeIDs to UUIDs; fields of the registry's kinds are refused."""
    sent = body.model_dump(exclude_none=True)
    known = set(ResultDetails.__dataclass_fields__)
    for name in sorted(sent.keys() - known):
        raise ValidationFailed(f"{name} is not a field of this result kind.", errors=[(f"/details/{name}", "unknown")])
    sent["repository"] = body_id(body.repository, "src", "/details/repository")
    sent["author"] = body_id(body.author, "mbr", "/details/author")
    sent["parents"] = tuple(body.parents or ())
    return ResultDetails(**{name: value for name, value in sent.items() if value is not None})


def _created(body: dict[str, Any]) -> Answer:
    headers = {"ETag": f'"{body["version"]}"'} if "version" in body else {}
    return Answer(body, 201, headers)


@rest_controller
@request_mapping("/v1")
class LedgerController:
    def __init__(self, gateway: CommandGateway, queries: QueryBus) -> None:
        self._gateway = gateway
        self._queries = queries

    # -- results -------------------------------------------------------------------------------------------------

    @get_mapping("/results")
    @pre_authorize(READ)
    async def list_results(
        self,
        project: QueryParam[str | None] = None,
        item: QueryParam[str | None] = None,
        activity: QueryParam[str | None] = None,
        kind: QueryParam[str | None] = None,
        state: QueryParam[str | None] = None,
        unattributed: QueryParam[str | None] = None,
        sha: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
    ) -> Response:
        query = ListResults(
            current_principal(),
            PageRequest.of(limit, cursor),
            project_id=query_id(project, "prj", "project"),
            item=item,
            activity_id=query_id(activity, "act", "activity"),
            kind=kind,
            state=state,
            unattributed=query_bool(unattributed, "unattributed"),
            sha=sha,
        )
        return json_answer(await self._queries.query(query))

    @post_mapping("/results")
    @pre_authorize(LEDGER)
    async def record_result(self, request: Request, body: Valid[Body[ResultCreate]]) -> Response:
        if body.kind_ref is not None:
            raise _not_yet("/kind_ref")
        claim = None
        if body.claim is not None:
            claim_id = body_id(body.claim.claim, "clm", "/claim/claim")
            if claim_id is not None:
                claim = HeldClaim(claim_id, body.claim.fencing_token)
        command = RecordResult(
            current_principal(),
            body.kind,
            details_of(body.details),
            project_id=body_id(body.project, "prj", "/project"),
            activity_id=body_id(body.activity, "act", "/activity"),
            step_id=body_id(body.step, "stp", "/step"),
            item=body.item,
            session_id=body_id(body.session, "ses", "/session"),
            claim=claim,
            supersedes=body_id(body.supersedes, "res", "/supersedes"),
        )
        return await self._gateway.send(request, command, _created)

    @get_mapping("/results/{result_id}")
    @pre_authorize(READ)
    async def get_result(self, result_id: PathVar[str]) -> Response:
        body = await self._queries.query(GetResult(current_principal(), path_id(result_id, "res", "result")))
        return json_answer(body, version=body["version"])

    @post_mapping("/results/{result_id}/checks")
    @pre_authorize(LEDGER)
    async def record_check(self, request: Request, result_id: PathVar[str], body: Valid[Body[CheckCreate]]) -> Response:
        if body.kind is not None and body.kind not in CHECK_KINDS:
            raise _not_yet("/kind")
        if body.kind_ref is not None:
            raise _not_yet("/kind_ref")
        if body.evidence is not None:
            raise _not_yet("/evidence")
        if body.command is None:
            raise ValidationFailed("A tests or ci check names its command.", errors=[("/command", "required")])
        command = RecordCheck(
            current_principal(),
            path_id(result_id, "res", "result"),
            body.command,
            body.outcome,
            output_sha256=body.output_sha256,
            summary=body.summary,
            session_id=body_id(body.session, "ses", "/session"),
        )
        return await self._gateway.send(request, command, _created)

    @post_mapping("/results/{result_id}:approve")
    @pre_authorize(LEDGER)
    async def approve_result(
        self, request: Request, result_id: PathVar[str], body: Valid[Body[ApprovalCreate]]
    ) -> Response:
        command = ApproveResult(
            current_principal(),
            path_id(result_id, "res", "result"),
            evidence=body_ids(body.evidence or [], "chk", "/evidence"),
            reason=body.reason,
            covers_version=body.covers_version,
            session_id=body_id(body.session, "ses", "/session"),
        )
        return await self._gateway.send(request, command, _created)

    @post_mapping("/results/{result_id}:reject")
    @pre_authorize(LEDGER)
    async def reject_result(
        self, request: Request, result_id: PathVar[str], body: Valid[Body[ApprovalCreate]]
    ) -> Response:
        command = RejectResult(
            current_principal(),
            path_id(result_id, "res", "result"),
            reason=body.reason,
            evidence=body_ids(body.evidence or [], "chk", "/evidence"),
            covers_version=body.covers_version,
            session_id=body_id(body.session, "ses", "/session"),
        )
        return await self._gateway.send(request, command, _created)

    # -- trace ---------------------------------------------------------------------------------------------------

    @get_mapping("/trace")
    @pre_authorize(READ)
    async def walk_trace(
        self,
        request: Request,
        node: QueryParam[str],
        direction: QueryParam[str | None] = None,
        hops: QueryParam[int | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
    ) -> Response:
        query = WalkTrace(
            current_principal(),
            node,
            PageRequest.of(limit, cursor),
            direction=direction or "both",
            hops=hops if hops is not None else 1,
            relations=tuple(request.query_params.getlist("relation")),
        )
        return json_answer(await self._queries.query(query))

    @post_mapping("/trace/links")
    @pre_authorize(LEDGER)
    async def create_trace_link(self, request: Request, body: Valid[Body[TraceLinkCreate]]) -> Response:
        command = CreateTraceLink(current_principal(), body.from_, body.relation, body.to, reason=body.reason)
        return await self._gateway.send(request, command, _created)

    # -- accounting ----------------------------------------------------------------------------------------------

    @get_mapping("/accounting/time")
    @pre_authorize(READ)
    async def accounting_time(
        self,
        request: Request,
        scope: QueryParam[str],
        id: QueryParam[str],
        group_by: QueryParam[str | None] = None,
        tz: QueryParam[str | None] = None,
    ) -> Response:
        query = AccountingTime(
            current_principal(),
            scope,
            id,
            group_by=group_by,
            start=query_time(request.query_params.get("from"), "from"),
            end=query_time(request.query_params.get("to"), "to"),
            tz=tz,
        )
        return json_answer(await self._queries.query(query))

    @get_mapping("/accounting/estimates")
    @pre_authorize(READ)
    async def accounting_estimates(
        self,
        request: Request,
        project: QueryParam[str | None] = None,
        run: QueryParam[str | None] = None,
        kind_of_work: QueryParam[str | None] = None,
    ) -> Response:
        query = AccountingEstimates(
            current_principal(),
            project_id=query_id(project, "prj", "project"),
            run_id=query_id(run, "run", "run"),
            kind_of_work=kind_of_work,
            start=query_time(request.query_params.get("from"), "from"),
            end=query_time(request.query_params.get("to"), "to"),
        )
        return json_answer(await self._queries.query(query))

    @get_mapping("/accounting/export")
    @pre_authorize(READ)
    async def accounting_export(
        self,
        request: Request,
        scope: QueryParam[str],
        id: QueryParam[str],
    ) -> Response:
        query = AccountingExport(
            current_principal(),
            scope,
            id,
            start=query_time(request.query_params.get("from"), "from"),
            end=query_time(request.query_params.get("to"), "to"),
        )
        return json_answer(await self._queries.query(query))
