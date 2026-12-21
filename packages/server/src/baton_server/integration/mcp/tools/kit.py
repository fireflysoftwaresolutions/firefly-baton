"""What every tool function uses: the buses, the command gateway, the session handle and the answer's position.

- ``ask`` sends a query on pyfly's query bus (the REST operation's handler) and unwraps the bus's error.
- ``send`` runs a command through ``CommandGateway.run``: one unit with the call's idempotency key (method ``MCP``,
  route ``mcp:<tool>``), so a replay answers the first answer; an answer the REST operation sends with an error
  status (a denied claim commits its record and answers 409) becomes the tool's refusal with that problem.
- ``session`` resolves the ``session`` argument as contracts/mcp.md "Sessions" says (execution's
  ``ResolveSession``: only the caller's own sessions; omitted, the only live one in the project and branch, else
  ``session-required``) and renews it once per call (``TouchSession``, R38.7).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any, cast

from pyfly.container import component
from pyfly.context.request_context import RequestContext
from pyfly.cqrs import Command, Query, QueryBus
from pyfly.cqrs.exceptions import QueryProcessingException

from baton_server.execution.application.commands import ResolveSession, TouchSession
from baton_server.integration.mcp.answers import AS_OF_META, POSITION_META, RefusedError
from baton_server.integration.mcp.calls import ToolCall
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.problems import unwrap

# Where the persistence layer publishes the journal position of the unit that answered (ADR 0036).
POSITION_ATTRIBUTE = "baton.journal_position"
AS_OF_POSITION_ATTRIBUTE = "baton.as_of_position"


def body_of(answer: Answer) -> dict[str, Any]:
    if answer.status >= 400:
        raise RefusedError(cast("Mapping[str, Any]", answer.body))
    return cast("dict[str, Any]", answer.body if answer.body is not None else {})


@component
class ToolKit:
    def __init__(self, gateway: CommandGateway, queries: QueryBus) -> None:
        self._gateway = gateway
        self._queries = queries

    async def ask[R](self, query: Query[R]) -> R:
        try:
            return await self._queries.query(query)
        except QueryProcessingException as wrapped:
            raise unwrap(wrapped) from wrapped

    async def run[R](
        self, call: ToolCall, command: Command[R], render: Any = None, *, omit: tuple[str, ...] = ()
    ) -> Answer:
        """The command's answer as the REST operation renders it (``render``, else the handler's body as is);
        ``omit`` names the fields never stored with the idempotency key (secrets)."""
        answer, _ = await self._gateway.run(
            command, render if render is not None else (lambda body: Answer(body)), call=call.idempotency(), omit=omit
        )
        return answer

    async def send[R](
        self, call: ToolCall, command: Command[R], render: Any = None, *, omit: tuple[str, ...] = ()
    ) -> dict[str, Any]:
        return body_of(await self.run(call, command, render, omit=omit))

    async def session(
        self, call: ToolCall, *, project_id: uuid.UUID | None = None, branch: str | None = None
    ) -> uuid.UUID:
        named = call.id("session", "ses")
        session_id = await self.ask(ResolveSession(call.principal, named, project_id=project_id, branch=branch))
        await self._gateway.run(TouchSession(call.principal, session_id), lambda body: Answer(body), call=None)
        return session_id


def position_meta(as_of: str | None = None) -> dict[str, Any]:
    """The answer's ``_meta``: the journal position it reflects and, for a past moment, the position it resolved."""
    context = RequestContext.current()
    meta: dict[str, Any] = {}
    position = context.get(POSITION_ATTRIBUTE) if context is not None else None
    if position is not None:
        meta[POSITION_META] = str(position)
    if as_of is not None:
        resolved = context.get(AS_OF_POSITION_ATTRIBUTE) if context is not None else None
        meta[AS_OF_META] = str(resolved) if resolved is not None else as_of
    return meta
