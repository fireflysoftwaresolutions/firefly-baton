"""The ledger's command and query handlers on pyfly's buses.

Each handler is one unit of work: commands in READ COMMITTED (the command gateway retries a serialization failure,
a deadlock or a lock timeout around the whole unit, so no handler retries inside it), queries read-only. The logic
lives in the services; a handler opens the unit, sends the message on and renders the answer as the contract's body
in the same unit, so REST and MCP answer the same object.
"""

from __future__ import annotations

from pyfly.container import service
from pyfly.cqrs import CommandHandler, QueryHandler, command_handler, query_handler
from pyfly.data import Isolation, transactional

from baton_server.ledger.application.accounting import AccountingService
from baton_server.ledger.application.bodies import Body, LedgerBodies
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
from baton_server.ledger.application.findings import FindingService
from baton_server.ledger.application.results import ResultService
from baton_server.ledger.application.trace import TraceService


@command_handler
@service
class RecordResultHandler(CommandHandler[RecordResult, Body]):
    def __init__(self, results: ResultService, bodies: LedgerBodies) -> None:
        super().__init__()
        self._results = results
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RecordResult) -> Body:
        return await self._bodies.result(await self._results.record_result(command))


@command_handler
@service
class RecordCheckHandler(CommandHandler[RecordCheck, Body]):
    def __init__(self, results: ResultService, bodies: LedgerBodies) -> None:
        super().__init__()
        self._results = results
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RecordCheck) -> Body:
        return await self._bodies.check(await self._results.record_check(command))


@command_handler
@service
class ApproveResultHandler(CommandHandler[ApproveResult, Body]):
    def __init__(self, results: ResultService, bodies: LedgerBodies) -> None:
        super().__init__()
        self._results = results
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: ApproveResult) -> Body:
        return await self._bodies.approval(await self._results.decide(command))


@command_handler
@service
class RejectResultHandler(CommandHandler[RejectResult, Body]):
    def __init__(self, results: ResultService, bodies: LedgerBodies) -> None:
        super().__init__()
        self._results = results
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RejectResult) -> Body:
        return await self._bodies.approval(await self._results.decide(command))


@command_handler
@service
class CreateTraceLinkHandler(CommandHandler[CreateTraceLink, Body]):
    def __init__(self, trace: TraceService) -> None:
        super().__init__()
        self._trace = trace

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CreateTraceLink) -> Body:
        return LedgerBodies.edge(await self._trace.link(command))


@query_handler
@service
class GetResultHandler(QueryHandler[GetResult, Body]):
    def __init__(self, results: ResultService, bodies: LedgerBodies) -> None:
        super().__init__()
        self._results = results
        self._bodies = bodies

    @transactional(read_only=True)
    async def do_handle(self, query: GetResult) -> Body:
        return await self._bodies.result(await self._results.get(query))


@query_handler
@service
class ListResultsHandler(QueryHandler[ListResults, Body]):
    def __init__(self, results: ResultService, bodies: LedgerBodies) -> None:
        super().__init__()
        self._results = results
        self._bodies = bodies

    @transactional(read_only=True)
    async def do_handle(self, query: ListResults) -> Body:
        return await self._bodies.result_page(query.principal.org_id, await self._results.list_results(query))


@query_handler
@service
class WalkTraceHandler(QueryHandler[WalkTrace, Body]):
    def __init__(self, trace: TraceService, bodies: LedgerBodies) -> None:
        super().__init__()
        self._trace = trace
        self._bodies = bodies

    @transactional(read_only=True)
    async def do_handle(self, query: WalkTrace) -> Body:
        return await self._bodies.trace(query.principal.org_id, await self._trace.walk(query))


@query_handler
@service
class AccountingTimeHandler(QueryHandler[AccountingTime, Body]):
    def __init__(self, accounting: AccountingService) -> None:
        super().__init__()
        self._accounting = accounting

    @transactional(read_only=True)
    async def do_handle(self, query: AccountingTime) -> Body:
        return LedgerBodies.time(await self._accounting.time(query))


@query_handler
@service
class AccountingEstimatesHandler(QueryHandler[AccountingEstimates, Body]):
    def __init__(self, accounting: AccountingService) -> None:
        super().__init__()
        self._accounting = accounting

    @transactional(read_only=True)
    async def do_handle(self, query: AccountingEstimates) -> Body:
        return LedgerBodies.estimates(await self._accounting.estimates(query))


@query_handler
@service
class AccountingExportHandler(QueryHandler[AccountingExport, Body]):
    def __init__(self, accounting: AccountingService) -> None:
        super().__init__()
        self._accounting = accounting

    @transactional(read_only=True)
    async def do_handle(self, query: AccountingExport) -> Body:
        return LedgerBodies.export(await self._accounting.export(query))


# -- findings -------------------------------------------------------------------------------------------------------


@command_handler
@service
class RecordFindingHandler(CommandHandler[RecordFinding, Body]):
    def __init__(self, findings: FindingService, bodies: LedgerBodies) -> None:
        super().__init__()
        self._findings = findings
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RecordFinding) -> Body:
        return await self._bodies.finding(await self._findings.record_finding(command))


@query_handler
@service
class GetFindingHandler(QueryHandler[GetFinding, Body]):
    def __init__(self, findings: FindingService, bodies: LedgerBodies) -> None:
        super().__init__()
        self._findings = findings
        self._bodies = bodies

    @transactional(read_only=True)
    async def do_handle(self, query: GetFinding) -> Body:
        return await self._bodies.finding(await self._findings.get_finding(query))


@query_handler
@service
class ListFindingsHandler(QueryHandler[ListFindings, Body]):
    def __init__(self, findings: FindingService, bodies: LedgerBodies) -> None:
        super().__init__()
        self._findings = findings
        self._bodies = bodies

    @transactional(read_only=True)
    async def do_handle(self, query: ListFindings) -> Body:
        return await self._bodies.finding_page(query.principal.org_id, await self._findings.list_findings(query))
