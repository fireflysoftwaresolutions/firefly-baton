"""The ledger's command and query handlers on pyfly's buses.

Each handler is one unit of work: commands in READ COMMITTED (the command gateway retries a serialization failure,
a deadlock or a lock timeout around the whole unit, so no handler retries inside it), queries read-only. The logic
lives in the services; a handler only opens the unit and sends the message on.
"""

from __future__ import annotations

from pyfly.container import service
from pyfly.cqrs import CommandHandler, QueryHandler, command_handler, query_handler
from pyfly.data import Isolation, transactional

from baton_server.ledger.application.accounting import AccountingService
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
from baton_server.ledger.application.results import ResultService
from baton_server.ledger.application.trace import TraceService
from baton_server.ledger.application.views import (
    ApprovalView,
    CheckView,
    EdgeView,
    EstimatesView,
    ExportView,
    ResultView,
    TimeView,
    TraceView,
)
from baton_server.shared.kernel.pagination import Page


@command_handler
@service
class RecordResultHandler(CommandHandler[RecordResult, ResultView]):
    def __init__(self, results: ResultService) -> None:
        self._results = results

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RecordResult) -> ResultView:
        return await self._results.record_result(command)


@command_handler
@service
class RecordCheckHandler(CommandHandler[RecordCheck, CheckView]):
    def __init__(self, results: ResultService) -> None:
        self._results = results

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RecordCheck) -> CheckView:
        return await self._results.record_check(command)


@command_handler
@service
class ApproveResultHandler(CommandHandler[ApproveResult, ApprovalView]):
    def __init__(self, results: ResultService) -> None:
        self._results = results

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: ApproveResult) -> ApprovalView:
        return await self._results.decide(command)


@command_handler
@service
class RejectResultHandler(CommandHandler[RejectResult, ApprovalView]):
    def __init__(self, results: ResultService) -> None:
        self._results = results

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RejectResult) -> ApprovalView:
        return await self._results.decide(command)


@command_handler
@service
class CreateTraceLinkHandler(CommandHandler[CreateTraceLink, EdgeView]):
    def __init__(self, trace: TraceService) -> None:
        self._trace = trace

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CreateTraceLink) -> EdgeView:
        return await self._trace.link(command)


@query_handler
@service
class GetResultHandler(QueryHandler[GetResult, ResultView]):
    def __init__(self, results: ResultService) -> None:
        self._results = results

    @transactional(read_only=True)
    async def do_handle(self, query: GetResult) -> ResultView:
        return await self._results.get(query)


@query_handler
@service
class ListResultsHandler(QueryHandler[ListResults, Page[ResultView]]):
    def __init__(self, results: ResultService) -> None:
        self._results = results

    @transactional(read_only=True)
    async def do_handle(self, query: ListResults) -> Page[ResultView]:
        return await self._results.list_results(query)


@query_handler
@service
class WalkTraceHandler(QueryHandler[WalkTrace, TraceView]):
    def __init__(self, trace: TraceService) -> None:
        self._trace = trace

    @transactional(read_only=True)
    async def do_handle(self, query: WalkTrace) -> TraceView:
        return await self._trace.walk(query)


@query_handler
@service
class AccountingTimeHandler(QueryHandler[AccountingTime, TimeView]):
    def __init__(self, accounting: AccountingService) -> None:
        self._accounting = accounting

    @transactional(read_only=True)
    async def do_handle(self, query: AccountingTime) -> TimeView:
        return await self._accounting.time(query)


@query_handler
@service
class AccountingEstimatesHandler(QueryHandler[AccountingEstimates, EstimatesView]):
    def __init__(self, accounting: AccountingService) -> None:
        self._accounting = accounting

    @transactional(read_only=True)
    async def do_handle(self, query: AccountingEstimates) -> EstimatesView:
        return await self._accounting.estimates(query)


@query_handler
@service
class AccountingExportHandler(QueryHandler[AccountingExport, ExportView]):
    def __init__(self, accounting: AccountingService) -> None:
        self._accounting = accounting

    @transactional(read_only=True)
    async def do_handle(self, query: AccountingExport) -> ExportView:
        return await self._accounting.export(query)
