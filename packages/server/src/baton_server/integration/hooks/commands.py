"""The hook endpoints' commands on pyfly's CQRS buses and their handlers, shared by REST, MCP and the SDK.

``StartSession`` answers ``SessionStarted``: the session, its token (shown once), the start's ``HookAnswer`` with the
briefing's text, and the ``Briefing``. A replay of the same start (the same idempotency key) answers the stored body
with a new token: ``ReissueSessionToken`` revokes the session's tokens and issues the next one in the replay's unit
(D54, ADR 0024). Each handler is one READ COMMITTED unit; the command gateway holds the idempotency key in it.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pyfly.container import service
from pyfly.cqrs import Command, CommandHandler, command_handler
from pyfly.data import Isolation, transactional

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.coordination.application.api import CoordinationApi
from baton_server.execution.application.api import SessionService, StartedSession
from baton_server.execution.application.ports import IdentityGateway, KnowledgeGateway
from baton_server.execution.application.views import Representations
from baton_server.identity.application.api import TokenSecret
from baton_server.integration.hooks.answers import SHELL_NOTE, UNCOORDINATED, HookAnswer, NoticeView, cut
from baton_server.integration.hooks.service import CONNECTOR_TOKEN, HookService, policy_subset, start_request
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.principal import Principal

type Body = dict[str, Any]

BRIEFING_TEXT_LIMIT = 2000
HOOKLESS = (
    "changes are not checked automatically: claim the parts of shared work you will change; "
    "for files and folders, call baton_check first"
)  # hooks.md, R11.5, word for word


@dataclass(frozen=True)
class StartSession(Command[Body]):
    principal: Principal
    body: Mapping[str, Any]
    cloud_on_connector: bool = False
    """REST ``startSession`` sets it: there a start on the member's connector token is a cloud's hook or CLI, so it
    starts a cloud session (contracts/hooks.md "Cloud sessions"). ``baton_session`` leaves it off: a claude.ai or
    ChatGPT chat's session runs on its connector device (contracts/mcp.md "Sessions")."""
    tool_call: bool = False
    """``baton_session`` sets it: the start is a tool call of the session it opens or resumes, and counts to that
    session's active time at the call's server time as every tool call does (R36.1, contracts/mcp.md "Liveness")."""


@dataclass(frozen=True)
class ReissueSessionToken(Command[Body]):
    principal: Principal
    session_id: uuid.UUID


@dataclass(frozen=True)
class PostSessionEvent(Command[Body]):
    principal: Principal
    session_id: uuid.UUID
    event: Mapping[str, Any]


@dataclass(frozen=True)
class PostGitEvent(Command[Body]):
    principal: Principal
    event: Mapping[str, Any]


@dataclass(frozen=True)
class ReplaySession(Command[Body]):
    principal: Principal
    batch: Mapping[str, Any]


@dataclass(frozen=True)
class ResumeSession(Command[Body]):
    """``baton_session``'s resume (contracts/mcp.md): the named live session the caller acts in, renewed as a call of
    it, with its ``Session`` and ``Briefing``."""

    principal: Principal
    session_id: uuid.UUID


def token_body(secret: TokenSecret) -> Body:
    """The contract's ``TokenSecret``: the plain token, shown once, and its ``Token``."""
    token = secret.token
    return {
        "token": secret.secret,
        "token_info": {
            "id": encode("tok", token.id),
            "kind": token.kind.value,
            "scopes": sorted(scope.value for scope in token.scopes),
            "device": encode("dev", token.device_id) if token.device_id is not None else None,
            "session": encode("ses", token.session_id) if token.session_id is not None else None,
            "created_at": format_time(token.created_at),
            "expires_at": format_time(token.expires_at),
            "last_used_at": format_time(token.last_used_at) if token.last_used_at is not None else None,
            "revoked_at": format_time(token.revoked_at) if token.revoked_at is not None else None,
            "revoked_reason": token.revoked_reason.value if token.revoked_reason is not None else None,
        },
    }


@command_handler
@service
class StartSessionHandler(CommandHandler[StartSession, Body]):
    def __init__(
        self,
        sessions: SessionService,
        views: Representations,
        knowledge: KnowledgeGateway,
        coordination: CoordinationApi,
        clock: DatabaseClock,
    ) -> None:
        super().__init__()
        self._sessions = sessions
        self._views = views
        self._knowledge = knowledge
        self._coordination = coordination
        self._clock = clock

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: StartSession) -> Body:
        connector = command.cloud_on_connector and command.principal.token_kind == CONNECTOR_TOKEN
        started = await self._sessions.start(command.principal, start_request(command.body, connector=connector))
        if command.tool_call:
            await self._sessions.count_activity(started.session, started.session.last_heartbeat_at)
        return await self._started(command.principal, started)

    async def _started(self, principal: Principal, started: StartedSession) -> Body:
        session = started.session
        now = await self._clock.now()
        # The session handle and the line on what baton checks are never cut: the briefing gets 2,000 characters
        # minus their length, and only the briefing is ever shortened (contracts/hooks.md, D330). A source bound to no
        # project has the uncoordinated line instead of the line on what baton checks: nothing is checked there (R2.4).
        handle = f"baton session: {encode('ses', session.id)}"
        if session.project_id is None:
            fixed = [handle]
        else:
            fixed = [handle, SHELL_NOTE if session.hooks_state == "active" else HOOKLESS]
        reserve = sum(len(line) + 1 for line in fixed)
        # The claims this start adopted are named on the briefing's first line (R35.14, claims.md P16).
        adoption = started.adoption
        briefing = dict(
            await self._knowledge.briefing_body(
                principal,
                session.id,
                reserve=reserve,
                adopted=[claim.id for claim in adoption.claims] if adoption is not None else (),
                adopting=adoption.remaining if adoption is not None else 0,
                recall=True,
            )
        )
        answer = HookAnswer(coordinated=session.project_id is not None)
        head = str(briefing.get("text") or "") if session.project_id is not None else UNCOORDINATED
        lines = [_within(head, BRIEFING_TEXT_LIMIT - reserve), *fixed]
        notices = await self._sessions.take_notices(principal.org_id, session.id)
        answer.notices = [NoticeView(n.kind, n.summary, n.created_at, n.id, n.ref) for n in notices]
        answer.lessons = [lesson for lesson in briefing.get("lessons") or [] if isinstance(lesson, Mapping)][:3]
        answer.session = HookService.session_answer(session, now)
        if session.project_id is not None:
            answer.policy = policy_subset(await self._coordination.policy_for(principal.org_id, session.project_id))
        wire = answer.wire()
        wire["text"] = "\n".join(line for line in lines if line)
        return {
            "session": await self._views.session(principal.org_id, session, now),
            "session_token": token_body(started.token) if started.token is not None else None,
            "answer": wire,
            "briefing": briefing,
            "resumed": started.resumed,
            "lost_claims": [],
        }


@command_handler
@service
class ResumeSessionHandler(CommandHandler[ResumeSession, Body]):
    """A resume marks and journals the lessons its briefing shows, as a REST start that resumes a live session does
    (D628), in the unit that renews the session; a session the caller does not act in, or one that ended, answers
    404 like an unknown id. The resume is a call of the session and counts to its active time (R36.1)."""

    def __init__(
        self, sessions: SessionService, views: Representations, knowledge: KnowledgeGateway, clock: DatabaseClock
    ) -> None:
        super().__init__()
        self._sessions = sessions
        self._views = views
        self._knowledge = knowledge
        self._clock = clock

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: ResumeSession) -> Body:
        principal = command.principal
        session = await self._sessions.heartbeat(principal, command.session_id, activity=True)
        await self._sessions.count_activity(session, session.last_heartbeat_at)
        briefing = await self._knowledge.briefing_body(principal, session.id, recall=True)
        return {
            "session": await self._views.session(principal.org_id, session, await self._clock.now()),
            "briefing": dict(briefing),
        }


def _within(text: str, limit: int) -> str:
    """The briefing within ``limit``: whole lines go from its end, so no frame loses its closing mark; the composer
    already fits it, so this holds only for a briefing composed without the reserve."""
    lines = text.split("\n")
    while len(lines) > 1 and len("\n".join(lines)) > limit:
        lines.pop()
    return cut("\n".join(lines), limit)


@command_handler
@service
class ReissueSessionTokenHandler(CommandHandler[ReissueSessionToken, Body]):
    """The replay of a start: the token issued under the key is revoked and a new one is issued (D54)."""

    def __init__(self, sessions: SessionService, identity: IdentityGateway) -> None:
        super().__init__()
        self._sessions = sessions
        self._identity = identity

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: ReissueSessionToken) -> Body:
        principal = command.principal
        session = await self._sessions.own(principal, command.session_id)
        if not session.live or principal.device_id is None:
            raise NotFound("session")
        await self._identity.end_session_tokens(principal.org_id, session.id)
        secret = await self._identity.issue_session_token(
            principal, session_id=session.id, device_id=principal.device_id, agent_id=session.agent_id
        )
        return token_body(secret)


@command_handler
@service
class PostSessionEventHandler(CommandHandler[PostSessionEvent, Body]):
    def __init__(self, hooks: HookService) -> None:
        super().__init__()
        self._hooks = hooks

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: PostSessionEvent) -> Body:
        return (await self._hooks.handle(command.principal, command.session_id, command.event)).wire()


@command_handler
@service
class PostGitEventHandler(CommandHandler[PostGitEvent, Body]):
    def __init__(self, hooks: HookService) -> None:
        super().__init__()
        self._hooks = hooks

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: PostGitEvent) -> Body:
        return (await self._hooks.git_event(command.principal, command.event)).wire()


@command_handler
@service
class ReplaySessionHandler(CommandHandler[ReplaySession, Body]):
    def __init__(self, hooks: HookService) -> None:
        super().__init__()
        self._hooks = hooks

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: ReplaySession) -> Body:
        return (await self._hooks.replay(command.principal, command.batch)).wire()
