"""``/v1/results``, ``/v1/findings``, ``/v1/trace`` and ``/v1/accounting`` (R33, R34, R36, R44): each operation sends
its command or query on pyfly's buses, the mutating ones through the command gateway (one unit with the idempotency
key). Authorization follows each operation's ``x-baton-authorization``; who may approve, and what a reader may see, is
the handler's. Result and check kinds, and a check's evidence, are validated by the registry version they name.
The reads of results, findings and the trace run in ``StateReads``: they answer ``Baton-Journal-Position`` and, with
``as_of``, the ledger as it stood at that moment with ``Baton-As-Of`` (ADR 0036).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from pyfly.container import rest_controller
from pyfly.cqrs import QueryBus
from pyfly.security import pre_authorize
from pyfly.web import Body, PathVar, QueryParam, Valid, get_mapping, post_mapping, request_mapping
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from baton_server.ledger.adapters.web.models import (
    ApprovalCreate,
    CheckCreate,
    CitationCreate,
    FindingCreate,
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
    GetFinding,
    GetResult,
    ListFindings,
    ListResults,
    RecordCheck,
    RecordFinding,
    RecordResult,
    RejectResult,
    WalkTrace,
)
from baton_server.ledger.domain.findings import CitationTarget, NewCitation, Quote
from baton_server.ledger.domain.results import DatasetRef, HeldClaim, ResultDetails
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.versions import etag
from baton_server.shared.web.as_of import ReadAt, StateReads, parse_as_of
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.representation import (
    body_id,
    body_ids,
    json_answer,
    path_id,
    query_bool,
    query_id,
)

READ = "hasPermission('scope:read')"
LEDGER = "hasPermission('scope:ledger')"


def _dataset(value: dict[str, Any] | None) -> DatasetRef | None:
    if value is None:
        return None
    try:
        return DatasetRef.from_json(value)
    except (KeyError, TypeError) as error:
        raise ValidationFailed(
            "A dataset has a namespace and a name.", errors=[("/details/dataset", "namespace and name")]
        ) from error


def details_of(body: ResultDetailsBody) -> ResultDetails:
    """The domain's details from the contract's: TypeIDs to UUIDs, lists to tuples, the dataset to its reference."""
    sent = body.model_dump(exclude_none=True)
    sent["repository"] = body_id(body.repository, "src", "/details/repository")
    sent["decision"] = body_id(body.decision, "dec", "/details/decision")
    sent["parents"] = tuple(body.parents or ())
    sent["options"] = tuple(body.options or ())
    sent["inputs"] = body_ids(body.inputs or [], "res", "/details/inputs")
    sent["dataset"] = _dataset(body.dataset)
    return ResultDetails(**{name: value for name, value in sent.items() if value is not None})


def citation_of(body: CitationCreate, index: int) -> NewCitation:
    """A citation from the contract's: exactly one target, the quote with the hash baton computes (422 when the
    client's hash differs), the client's times and validators as sent."""
    pointer = f"/citations/{index}"
    try:
        target = CitationTarget.of(uri=body.uri, doi=body.doi, result=body_id(body.result, "res", f"{pointer}/result"))
        quote = Quote.of(
            body.selector.exact,
            prefix=body.selector.prefix,
            suffix=body.selector.suffix,
            client_sha256=body.quote_sha256,
        )
    except ValidationFailed as error:
        raise ValidationFailed(
            error.detail,
            errors=[(f"{pointer}{e['pointer']}", e["message"]) for e in error.extensions.get("errors", [])],
            slug=error.slug,
        ) from error
    return NewCitation(
        target=target,
        retrieved_at=body.retrieved_at,
        quote=quote,
        etag=body.etag,
        last_modified=body.last_modified,
        part=body.part,
        archive_url=body.archive_url,
        archive_at=body.archive_datetime,
    )


def result_command(principal: Principal, body: ResultCreate, *, session_id: Any = None) -> RecordResult:
    """``recordResult``'s command from its body, for REST and the MCP tool alike."""
    claim = None
    if body.claim is not None:
        claim_id = body_id(body.claim.claim, "clm", "/claim/claim")
        if claim_id is not None:
            claim = HeldClaim(claim_id, body.claim.fencing_token)
    return RecordResult(
        principal,
        body.kind,
        details_of(body.details),
        project_id=body_id(body.project, "prj", "/project"),
        activity_id=body_id(body.activity, "act", "/activity"),
        step_id=body_id(body.step, "stp", "/step"),
        item=body.item,
        session_id=session_id or body_id(body.session, "ses", "/session"),
        claim=claim,
        supersedes=body_id(body.supersedes, "res", "/supersedes"),
        kind_ref=body.kind_ref,
    )


def check_command(principal: Principal, result_id: Any, body: CheckCreate, *, session_id: Any = None) -> RecordCheck:
    """``recordCheck``'s command from its body, for REST and the MCP tool alike."""
    return RecordCheck(
        principal,
        result_id,
        body.command,
        body.outcome,
        output_sha256=body.output_sha256,
        summary=body.summary,
        session_id=session_id or body_id(body.session, "ses", "/session"),
        kind=body.kind or "tests",
        kind_ref=body.kind_ref,
        evidence=body.evidence,
    )


def finding_command(principal: Principal, body: FindingCreate, *, session_id: Any = None) -> RecordFinding:
    """``recordFinding``'s command from its body, for REST and the MCP tool alike."""
    return RecordFinding(
        principal,
        body.statement,
        tuple(citation_of(citation, index) for index, citation in enumerate(body.citations)),
        tuple(citation.model_dump(mode="json", exclude_none=True) for citation in body.citations),
        confidence=body.confidence,
        topic=body.topic,
        kind_ref=body.kind_ref,
        project_id=body_id(body.project, "prj", "/project"),
        item=body.item,
        step_id=body_id(body.step, "stp", "/step"),
        activity_id=body_id(body.activity, "act", "/activity"),
        session_id=session_id or body_id(body.session, "ses", "/session"),
    )


def _created(body: dict[str, Any]) -> Answer:
    headers = {"ETag": f'"{body["version"]}"'} if "version" in body else {}
    return Answer(body, 201, headers)


@rest_controller
@request_mapping("/v1")
class LedgerController:
    def __init__(self, gateway: CommandGateway, queries: QueryBus, reads: StateReads) -> None:
        self._gateway = gateway
        self._queries = queries
        self._reads = reads

    async def _read(self, principal: Principal, as_of: str | None, query: Any) -> tuple[Any, ReadAt]:
        """``query`` in ``StateReads``, as of the moment ``as_of`` names (the present without one)."""
        return await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: self._queries.query(replace(query, moment=moment))
        )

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
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        query = ListResults(
            principal,
            PageRequest.of(limit, cursor),
            project_id=query_id(project, "prj", "project"),
            item=item,
            activity_id=query_id(activity, "act", "activity"),
            kind=kind,
            state=state,
            unattributed=query_bool(unattributed, "unattributed"),
            sha=sha,
        )
        found, at = await self._read(principal, as_of, query)
        return JSONResponse(found, headers=at.headers())

    @post_mapping("/results")
    @pre_authorize(LEDGER)
    async def record_result(self, request: Request, body: Valid[Body[ResultCreate]]) -> Response:
        return await self._gateway.send(request, result_command(current_principal(), body), _created)

    @get_mapping("/results/{result_id}")
    @pre_authorize(READ)
    async def get_result(self, result_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal = current_principal()
        body, at = await self._read(principal, as_of, GetResult(principal, path_id(result_id, "res", "result")))
        return JSONResponse(body, headers={"ETag": etag(body["version"]), **at.headers()})

    @post_mapping("/results/{result_id}/checks")
    @pre_authorize(LEDGER)
    async def record_check(self, request: Request, result_id: PathVar[str], body: Valid[Body[CheckCreate]]) -> Response:
        command = check_command(current_principal(), path_id(result_id, "res", "result"), body)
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

    # -- findings ------------------------------------------------------------------------------------------------

    @get_mapping("/findings")
    @pre_authorize(READ)
    async def list_findings(
        self,
        project: QueryParam[str | None] = None,
        item: QueryParam[str | None] = None,
        step: QueryParam[str | None] = None,
        topic: QueryParam[str | None] = None,
        cites: QueryParam[str | None] = None,
        mark: QueryParam[str | None] = None,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        query = ListFindings(
            principal,
            PageRequest.of(limit, cursor),
            project_id=query_id(project, "prj", "/query/project"),
            item=item,
            step_id=query_id(step, "stp", "/query/step"),
            topic=topic,
            cites=cites,
            mark=mark,
        )
        found, at = await self._read(principal, as_of, query)
        return JSONResponse(found, headers=at.headers())

    @post_mapping("/findings")
    @pre_authorize(LEDGER)
    async def record_finding(self, request: Request, body: Valid[Body[FindingCreate]]) -> Response:
        return await self._gateway.send(request, finding_command(current_principal(), body), _created)

    @get_mapping("/findings/{result_id}")
    @pre_authorize(READ)
    async def get_finding(self, result_id: PathVar[str], as_of: QueryParam[str | None] = None) -> Response:
        principal = current_principal()
        body, at = await self._read(principal, as_of, GetFinding(principal, path_id(result_id, "res", "finding")))
        return JSONResponse(body, headers={"ETag": etag(body["result"]["version"]), **at.headers()})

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
        as_of: QueryParam[str | None] = None,
    ) -> Response:
        principal = current_principal()
        query = WalkTrace(
            principal,
            node,
            PageRequest.of(limit, cursor),
            direction=direction or "both",
            hops=hops if hops is not None else 1,
            relations=tuple(request.query_params.getlist("relation")),
        )
        found, at = await self._read(principal, as_of, query)
        return JSONResponse(found, headers=at.headers())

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
        month: QueryParam[str | None] = None,
    ) -> Response:
        _one_month(request)
        query = AccountingTime(current_principal(), scope, id, group_by=group_by, month=month)
        return json_answer(await self._queries.query(query))

    @get_mapping("/accounting/estimates")
    @pre_authorize(READ)
    async def accounting_estimates(
        self,
        request: Request,
        project: QueryParam[str | None] = None,
        run: QueryParam[str | None] = None,
        kind_of_work: QueryParam[str | None] = None,
        month: QueryParam[str | None] = None,
    ) -> Response:
        _one_month(request)
        query = AccountingEstimates(
            current_principal(),
            project_id=query_id(project, "prj", "project"),
            run_id=query_id(run, "run", "run"),
            kind_of_work=kind_of_work,
            month=month,
        )
        return json_answer(await self._queries.query(query))

    @get_mapping("/accounting/export")
    @pre_authorize(READ)
    async def accounting_export(
        self,
        request: Request,
        scope: QueryParam[str],
        id: QueryParam[str],
        month: QueryParam[str | None] = None,
    ) -> Response:
        _one_month(request)
        query = AccountingExport(current_principal(), scope, id, month=month)
        return json_answer(await self._queries.query(query))


_NOT_A_PERIOD = ("from", "to", "tz")


def _one_month(request: Request) -> None:
    """The accounting reads take one calendar month and nothing else (D986, ADR 0058): a request that sends from, to
    or tz answers 422 naming it, so no two reads cover periods that overlap without nesting."""
    sent = [name for name in _NOT_A_PERIOD if name in request.query_params]
    if sent:
        raise ValidationFailed(
            "The accounting reads take one month (month=YYYY-MM).",
            errors=[(f"/{name}", "not a parameter; use month") for name in sent],
        )
