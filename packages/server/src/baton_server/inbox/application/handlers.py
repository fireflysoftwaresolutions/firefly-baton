"""The inbox's command and query handlers on pyfly's buses.

Each is one unit of work: commands in READ COMMITTED inside the command gateway's unit (which retries a
serialization failure, a deadlock or a lock timeout around the whole unit), queries read-only. The use case is the
service's; the handler renders its answer as the contract's body in the same unit.
"""

from __future__ import annotations

from pyfly.container import service
from pyfly.cqrs import CommandHandler, QueryHandler, command_handler, query_handler
from pyfly.data import Isolation, transactional

from baton_protocol.problems import ProblemType
from baton_server.inbox.application.bodies import Body, InboxBodies
from baton_server.inbox.application.commands import (
    AnswerRequest,
    CreateRequest,
    DeclineRequest,
    GetRequest,
    ListInbox,
    ListRequests,
    MarkInboxDone,
    TakeInboxItem,
    WithdrawRequest,
)
from baton_server.inbox.application.services import InboxService
from baton_server.shared.kernel.errors import ValidationFailed


@command_handler
@service
class CreateRequestHandler(CommandHandler[CreateRequest, Body]):
    def __init__(self, inbox: InboxService, bodies: InboxBodies) -> None:
        super().__init__()
        self._inbox = inbox
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CreateRequest) -> Body:
        view = await self._inbox.create_request(
            command.principal,
            kind=command.kind,
            text=command.text,
            to_member_id=command.to_member_id,
            to_team_id=command.to_team_id,
            to_agent_id=command.to_agent_id,
            project_id=command.project_id,
            subject=command.subject,
            due_hours=command.due_hours,
            session_id=command.session_id,
        )
        return await self._bodies.request(view)


@command_handler
@service
class AnswerRequestHandler(CommandHandler[AnswerRequest, Body]):
    def __init__(self, inbox: InboxService, bodies: InboxBodies) -> None:
        super().__init__()
        self._inbox = inbox
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: AnswerRequest) -> Body:
        if command.approve is not None or command.evidence:
            raise ValidationFailed(
                "approve and evidence on an answer are not defined yet; answer with text only.",
                errors=[("/approve" if command.approve is not None else "/evidence", "not supported")],
                slug=ProblemType.VALIDATION,
            )
        view = await self._inbox.answer_request(command.principal, command.request_id, text=command.text)
        return await self._bodies.request(view)


@command_handler
@service
class DeclineRequestHandler(CommandHandler[DeclineRequest, Body]):
    def __init__(self, inbox: InboxService, bodies: InboxBodies) -> None:
        super().__init__()
        self._inbox = inbox
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: DeclineRequest) -> Body:
        view = await self._inbox.decline_request(command.principal, command.request_id, reason=command.reason)
        return await self._bodies.request(view)


@command_handler
@service
class WithdrawRequestHandler(CommandHandler[WithdrawRequest, Body]):
    def __init__(self, inbox: InboxService, bodies: InboxBodies) -> None:
        super().__init__()
        self._inbox = inbox
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: WithdrawRequest) -> Body:
        view = await self._inbox.withdraw_request(command.principal, command.request_id)
        return await self._bodies.request(view)


@command_handler
@service
class MarkInboxDoneHandler(CommandHandler[MarkInboxDone, None]):
    def __init__(self, inbox: InboxService) -> None:
        super().__init__()
        self._inbox = inbox

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: MarkInboxDone) -> None:
        await self._inbox.mark_done(command.principal, command.item_id)


@command_handler
@service
class TakeInboxItemHandler(CommandHandler[TakeInboxItem, Body]):
    def __init__(self, inbox: InboxService, bodies: InboxBodies) -> None:
        super().__init__()
        self._inbox = inbox
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: TakeInboxItem) -> Body:
        return await self._bodies.inbox_item(await self._inbox.take(command.principal, command.item_id))


@query_handler
@service
class GetRequestHandler(QueryHandler[GetRequest, Body]):
    def __init__(self, inbox: InboxService, bodies: InboxBodies) -> None:
        super().__init__()
        self._inbox = inbox
        self._bodies = bodies

    @transactional(read_only=True)
    async def do_handle(self, query: GetRequest) -> Body:
        return await self._bodies.request(await self._inbox.request(query.principal, query.request_id))


@query_handler
@service
class ListRequestsHandler(QueryHandler[ListRequests, Body]):
    def __init__(self, inbox: InboxService, bodies: InboxBodies) -> None:
        super().__init__()
        self._inbox = inbox
        self._bodies = bodies

    @transactional(read_only=True)
    async def do_handle(self, query: ListRequests) -> Body:
        page = await self._inbox.list_requests(
            query.principal,
            limit=query.limit,
            cursor=query.cursor,
            direction=query.direction,
            state=query.state,
            project_id=query.project_id,
        )
        return await self._bodies.request_page(query.principal.org_id, page)


@query_handler
@service
class ListInboxHandler(QueryHandler[ListInbox, Body]):
    def __init__(self, inbox: InboxService, bodies: InboxBodies) -> None:
        super().__init__()
        self._inbox = inbox
        self._bodies = bodies

    @transactional(read_only=True)
    async def do_handle(self, query: ListInbox) -> Body:
        page = await self._inbox.list_inbox(
            query.principal,
            limit=query.limit,
            cursor=query.cursor,
            done=query.done,
            kind=query.kind,
            project_id=query.project_id,
        )
        return await self._bodies.inbox_page(query.principal.org_id, page)
