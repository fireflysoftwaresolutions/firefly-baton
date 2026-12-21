"""The handoffs context's command and query handlers on pyfly's buses.

Each handler is one unit of work: commands in READ COMMITTED (the command gateway retries a serialization failure,
a deadlock or a lock timeout around the whole unit, and coordination takes its advisory locks inside it), queries
read-only. The use cases live in ``HandoffService``; a handler sends the message on and answers the contract's body.
"""

from __future__ import annotations

from pyfly.container import service
from pyfly.cqrs import CommandHandler, QueryHandler, command_handler, query_handler
from pyfly.data import Isolation, transactional

from baton_server.handoffs.application.bodies import HandoffBodies
from baton_server.handoffs.application.commands import (
    AcceptHandoff,
    AcknowledgeHandoff,
    Body,
    CreateHandoff,
    DeclineHandoff,
    DismissHandoff,
    GetHandoff,
    ListHandoffs,
    WithdrawHandoff,
)
from baton_server.handoffs.application.services import HandoffService


@command_handler
@service
class CreateHandoffHandler(CommandHandler[CreateHandoff, Body]):
    def __init__(self, handoffs: HandoffService, bodies: HandoffBodies) -> None:
        super().__init__()
        self._handoffs = handoffs
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CreateHandoff) -> Body:
        handoff = await self._handoffs.propose(command.principal, command.spec)
        return await self._bodies.handoff(command.principal, handoff)


@command_handler
@service
class AcknowledgeHandoffHandler(CommandHandler[AcknowledgeHandoff, Body]):
    def __init__(self, handoffs: HandoffService, bodies: HandoffBodies) -> None:
        super().__init__()
        self._handoffs = handoffs
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: AcknowledgeHandoff) -> Body:
        handoff = await self._handoffs.acknowledge(command.principal, command.handoff_id)
        return await self._bodies.handoff(command.principal, handoff)


@command_handler
@service
class AcceptHandoffHandler(CommandHandler[AcceptHandoff, Body]):
    def __init__(self, handoffs: HandoffService, bodies: HandoffBodies) -> None:
        super().__init__()
        self._handoffs = handoffs
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: AcceptHandoff) -> Body:
        handoff = await self._handoffs.accept(
            command.principal, command.handoff_id, command.session_id, park=command.park
        )
        return await self._bodies.handoff(command.principal, handoff)


@command_handler
@service
class DeclineHandoffHandler(CommandHandler[DeclineHandoff, Body]):
    def __init__(self, handoffs: HandoffService, bodies: HandoffBodies) -> None:
        super().__init__()
        self._handoffs = handoffs
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: DeclineHandoff) -> Body:
        handoff = await self._handoffs.decline(command.principal, command.handoff_id, command.reason)
        return await self._bodies.handoff(command.principal, handoff)


@command_handler
@service
class WithdrawHandoffHandler(CommandHandler[WithdrawHandoff, Body]):
    def __init__(self, handoffs: HandoffService, bodies: HandoffBodies) -> None:
        super().__init__()
        self._handoffs = handoffs
        self._bodies = bodies

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: WithdrawHandoff) -> Body:
        handoff = await self._handoffs.withdraw(command.principal, command.handoff_id)
        return await self._bodies.handoff(command.principal, handoff)


@command_handler
@service
class DismissHandoffHandler(CommandHandler[DismissHandoff, None]):
    def __init__(self, handoffs: HandoffService) -> None:
        super().__init__()
        self._handoffs = handoffs

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: DismissHandoff) -> None:
        await self._handoffs.dismiss(command.principal, command.handoff_id)


@query_handler
@service
class GetHandoffHandler(QueryHandler[GetHandoff, Body]):
    def __init__(self, handoffs: HandoffService, bodies: HandoffBodies) -> None:
        super().__init__()
        self._handoffs = handoffs
        self._bodies = bodies

    @transactional(read_only=True)
    async def do_handle(self, query: GetHandoff) -> Body:
        handoff = await self._handoffs.get(
            query.principal, query.handoff_id, reason_header=query.access_reason, moment=query.moment
        )
        return await self._bodies.handoff(query.principal, handoff, moment=query.moment)


@query_handler
@service
class ListHandoffsHandler(QueryHandler[ListHandoffs, Body]):
    def __init__(self, handoffs: HandoffService, bodies: HandoffBodies) -> None:
        super().__init__()
        self._handoffs = handoffs
        self._bodies = bodies

    @transactional(read_only=True)
    async def do_handle(self, query: ListHandoffs) -> Body:
        page = await self._handoffs.list(query.principal, query.filter, moment=query.moment)
        return await self._bodies.page(query.principal, page, moment=query.moment)
