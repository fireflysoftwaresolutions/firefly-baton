"""The data request command and query handlers on pyfly's buses.

Each is one unit of work: commands in READ COMMITTED inside the command gateway's unit (which retries a
serialization failure, a deadlock or a lock timeout around the whole unit), queries read-only. The use cases are
``DataRequestService``'s; a handler renders the contract's body in the same unit.
"""

from __future__ import annotations

from pyfly.container import service
from pyfly.cqrs import CommandHandler, QueryHandler, command_handler, query_handler
from pyfly.data import Isolation, transactional

from baton_server.privacy.application.bodies import DataRequestBodies
from baton_server.privacy.application.commands import (
    ApproveDataRequest,
    Body,
    CreateDataRequest,
    CreateDataRequestLink,
    DownloadDataRequestArtifact,
    GetDataRequest,
    ListDataRequests,
)
from baton_server.privacy.application.services import DataRequestService
from baton_server.shared.kernel.pagination import PageRequest


@command_handler
@service
class CreateDataRequestHandler(CommandHandler[CreateDataRequest, Body]):
    def __init__(self, requests: DataRequestService, bodies: DataRequestBodies) -> None:
        super().__init__()
        self._requests = requests
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CreateDataRequest) -> Body:
        request = await self._requests.ask(command.principal, command.kind, command.member_id, command.reason)
        return await self._bodies.request(request)


@command_handler
@service
class ApproveDataRequestHandler(CommandHandler[ApproveDataRequest, Body]):
    def __init__(self, requests: DataRequestService, bodies: DataRequestBodies) -> None:
        super().__init__()
        self._requests = requests
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: ApproveDataRequest) -> Body:
        request = await self._requests.answer(
            command.principal, command.request_id, approve=command.approve, reason=command.reason
        )
        return await self._bodies.request(request)


@command_handler
@service
class CreateDataRequestLinkHandler(CommandHandler[CreateDataRequestLink, Body]):
    def __init__(self, requests: DataRequestService) -> None:
        super().__init__()
        self._requests = requests

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CreateDataRequestLink) -> Body:
        request, reference = await self._requests.issue_link(command.principal, command.request_id)
        if request.download_until is None:  # issue_link refuses a request without its window
            raise RuntimeError("a downloadable export has its window")
        return DataRequestBodies.link(request, reference.text, request.download_until)


@command_handler
@service
class DownloadDataRequestArtifactHandler(CommandHandler[DownloadDataRequestArtifact, bytes]):
    def __init__(self, requests: DataRequestService) -> None:
        super().__init__()
        self._requests = requests

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: DownloadDataRequestArtifact) -> bytes:
        return await self._requests.download(command.principal, command.request_id, command.reference)


@query_handler
@service
class GetDataRequestHandler(QueryHandler[GetDataRequest, Body]):
    def __init__(self, requests: DataRequestService, bodies: DataRequestBodies) -> None:
        super().__init__()
        self._requests = requests
        self._bodies = bodies

    @transactional(read_only=True)
    async def do_handle(self, query: GetDataRequest) -> Body:
        return await self._bodies.request(await self._requests.readable(query.principal, query.request_id))


@query_handler
@service
class ListDataRequestsHandler(QueryHandler[ListDataRequests, Body]):
    def __init__(self, requests: DataRequestService, bodies: DataRequestBodies) -> None:
        super().__init__()
        self._requests = requests
        self._bodies = bodies

    @transactional(read_only=True)
    async def do_handle(self, query: ListDataRequests) -> Body:
        page = PageRequest.of(query.limit, query.cursor)
        return await self._bodies.page(await self._requests.list(query.principal, page))
