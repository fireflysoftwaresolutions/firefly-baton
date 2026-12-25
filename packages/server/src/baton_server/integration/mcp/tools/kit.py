"""What every tool function uses: the buses, the command gateway, the session handle and the answer's position.

- ``ask`` sends a query on pyfly's query bus (the REST operation's handler) and unwraps the bus's error.
- ``send`` runs a command through ``CommandGateway.run``: one unit with the call's idempotency key (method ``MCP``,
  route ``mcp:<tool>``), so a replay answers the first answer; an answer the REST operation sends with an error
  status (a denied claim commits its record and answers 409) becomes the tool's refusal with that problem.
- ``ReadHeads`` reads the organization's journal head and the database time in one read-only unit before a read
  tool runs, so a read's ``_meta`` carries the position its answer includes at least (ADR 0036); a handler that
  publishes its own position (a write's commit position, a past moment's) replaces it.
- ``SessionBinding`` is the dispatcher's ``SessionBinder``: a call that names its session acts in it (execution's
  ``SessionService.act_in``, the rule a hook event of the session follows), in a read-only unit of its own, so the
  journal names the session and its agent for every entry the call writes.
- ``session`` resolves the ``session`` argument as contracts/mcp.md "Sessions" says (execution's
  ``ResolveSession``: only the caller's own sessions; omitted, the only live one in the project and branch, else
  ``session-required``), binds the call to it as a named session is bound (``SessionBinding``), so the journal names
  the session and its agent on that path too, and renews it (``TouchSession``, R38.7). A session the call left out
  and the binding refuses (a session of the caller's member on a device that is not the caller's) answers
  ``session-required``: it is not a session the caller can act in.
- ``beats``: a call renews its session, and extends its active interval, at most once every 15 seconds on a replica,
  as a REST call with a session token does (``BeatThrottle``, D358): a chat that calls a status tool many times a
  second writes the session row and the interval row once in that time, not on every call. Fifteen seconds loses
  nothing a renewal is for: the lease is minutes long and an interval's tail is 5 minutes. The throttle is the
  replica's own, so a session whose calls go to two replicas beats at most twice in that time.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from typing import Any, cast

from pyfly.container import component
from pyfly.context.request_context import RequestContext
from pyfly.cqrs import Command, Query, QueryBus
from pyfly.cqrs.exceptions import QueryProcessingException
from pyfly.data.transaction import Isolation, TransactionTemplate

from baton_protocol.problems import ProblemType
from baton_server.execution.adapters.web.heartbeat import BeatThrottle
from baton_server.execution.application.api import SessionService
from baton_server.execution.application.commands import ResolveSession, TakeNotices, TouchSession
from baton_server.integration.mcp.answers import AS_OF_META, POSITION_META, RefusedError
from baton_server.integration.mcp.calls import ToolCall
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import DomainError, NotFound, ValidationFailed
from baton_server.shared.kernel.principal import Principal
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
class ReadHeads:
    """The journal head and the database's time, read together in one read-only unit."""

    def __init__(self, journal: Journal, clock: DatabaseClock) -> None:
        self._journal = journal
        self._clock = clock

    async def moment(self, principal: Principal) -> tuple[dt.datetime, int]:
        """The database time and the organization's head position, published as the answer's position."""

        async def read() -> tuple[dt.datetime, int]:
            return await self._clock.now(), (await self._journal.extent(principal.org_id)).head

        return await TransactionTemplate(isolation=Isolation.REPEATABLE_READ, read_only=True).execute(read)


@component
class SessionBinding:
    """The caller acting in the session a call names, read in one read-only unit before the tool runs."""

    def __init__(self, sessions: SessionService) -> None:
        self._sessions = sessions

    async def act_in(self, principal: Principal, session_id: uuid.UUID) -> Principal:
        async def bind() -> Principal:
            return await self._sessions.act_in(principal, session_id)

        return await TransactionTemplate(read_only=True).execute(bind)


@component
class ToolKit:
    def __init__(self, gateway: CommandGateway, queries: QueryBus, binding: SessionBinding) -> None:
        self._gateway = gateway
        self._queries = queries
        self._binding = binding
        self.beats = BeatThrottle()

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
        if call.principal.session_id != session_id:  # a call the dispatcher bound, or a session token, already is
            call.act_in(await self._bound(call.principal, session_id, named=named is not None))
        if self.beats.due(session_id):
            await self._gateway.run(TouchSession(call.principal, session_id), lambda body: Answer(body), call=None)
        return session_id

    async def _bound(self, principal: Principal, session_id: uuid.UUID, *, named: bool) -> Principal:
        try:
            return await self._binding.act_in(principal, session_id)
        except NotFound:
            if named:
                raise
            raise ValidationFailed(
                "Name the session: the caller has no live session of its own in that project and branch.",
                errors=[("/session", "required")],
                slug=ProblemType.SESSION_REQUIRED,
            ) from None

    async def take_notices(self, call: ToolCall, session_id: uuid.UUID) -> list[dict[str, Any]]:
        """The session's pending notices, each taken once (execution's ``TakeNotices``, never under an idempotency
        key: a replayed call must not deliver them again)."""
        answer, _ = await self._gateway.run(
            TakeNotices(call.principal, session_id), lambda body: Answer(body), call=None
        )
        return [dict(notice) for notice in cast("list[Mapping[str, Any]]", answer.body or [])]

    async def optional_session(self, call: ToolCall, *, project_id: uuid.UUID | None = None) -> uuid.UUID | None:
        """The session as ``session`` resolves it, renewed; None when none is named and the caller has no live one
        (for the tools a person may call outside any session, such as answering a handoff from the console's chat)."""
        try:
            return await self.session(call, project_id=project_id)
        except DomainError as refused:
            if refused.slug is ProblemType.SESSION_REQUIRED and call.get("session") is None:
                return None
            raise


def position_meta() -> dict[str, Any]:
    """The answer's ``_meta``: the journal position the unit that answered published (the position a write committed
    at, the head a read saw) and, for a read of a past moment, the position it resolved (ADR 0036)."""
    context = RequestContext.current()
    meta: dict[str, Any] = {}
    position = context.get(POSITION_ATTRIBUTE) if context is not None else None
    if position is not None:
        meta[POSITION_META] = str(position)
    resolved = context.get(AS_OF_POSITION_ATTRIBUTE) if context is not None else None
    if resolved is not None:
        meta[AS_OF_META] = str(resolved)
    return meta
