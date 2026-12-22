"""What is going on now (contracts/mcp.md: ``baton_status``, ``baton_board``, ``baton_who``), composed from the REST
operations' queries as the contract maps them.

- ``baton_status`` (``getSession``, ``listClaims``, ``listHandoffs``, ``listInbox``): the caller's session, the claims
  it holds or waits for, the granted claims of others that block those it waits for (the conflicts that concern the
  caller), the session's notices (each taken once, execution's ``TakeNotices``, and the first line of the text; taken
  last, once every other read succeeded and the answer fits the output schema, so a failure never loses one), the
  handoffs waiting for the caller and the count of open inbox items (at most one page of 100: the text says "100 or
  more" when the inbox holds more). It renders the live board where the host supports MCP Apps (R38.9); its text
  part is the board as text for every other host (R38.12, ``fallback.py``), which also reads the project, its live
  sessions and claims, the caller's time zone (``getMe``) and who waits behind the caller's claims. Without a live
  session it answers for the caller's person, with ``session`` null and no notices.
- ``baton_board`` (``listSessions``, ``listClaims``, ``listHandoffs``): the live board's data, polled by the MCP App
  every 10 seconds while visible (D29). ``cursor`` is the journal head the snapshot includes at least; ``changed`` is
  false when the head is still the ``since`` the board sent, so the app redraws only on change.
- ``baton_who`` (``reportWho``, ``checkPaths``): the live sessions of a project with their claims, and, for a path,
  who holds it.

Every name, title and path in the text goes through ``sanitize_inline()``; every reason through ``frame()``.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Mapping, Sequence
from typing import Any, cast

from pyfly.container import component

from baton_protocol.canonical import format_time
from baton_server.configuration import BatonProperties
from baton_server.coordination.adapters.web.controller import check_spec
from baton_server.coordination.adapters.web.models import CheckRequestBody
from baton_server.coordination.adapters.web.representation import check_body
from baton_server.coordination.application.bodies import claim_body, conflict_body
from baton_server.coordination.application.commands import CheckPaths, ClaimQuery, ListClaims
from baton_server.coordination.application.views import ClaimView, ConflictView
from baton_server.coordination.domain.claims import ClaimState
from baton_server.execution.application.commands import GetSession, ListSessions
from baton_server.execution.application.sessions import SessionQuery
from baton_server.handoffs.application.commands import ListHandoffs
from baton_server.handoffs.application.services import HandoffFilter
from baton_server.identity.application.messages import GetMe
from baton_server.inbox.application.commands import ListInbox
from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet, require_answer_fits
from baton_server.integration.mcp.fallback import BoardView, Waiter, fallback_text
from baton_server.integration.mcp.text import Lines, holder_name, member_name, name, quoted, resource_label, until
from baton_server.integration.mcp.tools.handoffs import receiver_name
from baton_server.integration.mcp.tools.kit import ReadHeads, ToolKit, position_meta
from baton_server.integration.mcp.tools.projects import project_id
from baton_server.integration.mcp.tools.sessions import HOOKLESS
from baton_server.integration.mcp.tools.support import model, present
from baton_server.knowledge.application.commands import ReportWho
from baton_server.portfolio.application.commands import GetProject
from baton_server.shared.kernel.pagination import MAX_LIMIT, PageRequest
from baton_server.shared.web.representation import body_id, typeid
from baton_server.work.application.commands import GetItem

LIVE = (ClaimState.GRANTED, ClaimState.WAITING)
REFRESH_SECONDS = 10
RECEIVED = "received"
APPROVAL = "approval"
HANDOFF_TITLES = 2  # the work items a handoff's line names
HOOKS_NOTE = HOOKLESS  # the briefing's line for hosts without hooks (contracts/mcp.md)


def _items(page: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [dict(item) for item in cast("list[Mapping[str, Any]]", page.get("items") or [])]


def claim_line(claim: Mapping[str, Any]) -> str:
    state = name(claim.get("state"))
    held = (
        until(claim.get("lease_end"))
        if claim.get("state") == "granted"
        else f"queue {name(claim.get('queue_position'))}"
    )
    return f"- {name(claim.get('id'))} {resource_label(claim)} ({name(claim.get('mode'))}, {state}, {held})"


def conflict_line(conflict: Mapping[str, Any]) -> str:
    patterns = ", ".join(str(pattern) for pattern in cast("list[Any]", conflict.get("patterns") or []))
    line = (
        f"- {name(patterns or '-', 120)}: {name(conflict.get('mode'))} claim {name(conflict.get('claim'))} held by "
        f"{holder_name(conflict.get('holder'))} {until(conflict.get('lease_end'))}"
    )
    return line + (f"; reason {quoted(conflict['reason'], 160)}" if conflict.get("reason") else "")


def handoff_line(handoff: Mapping[str, Any]) -> str:
    sender = cast("Mapping[str, Any]", handoff.get("sender") or {})
    claims = cast("list[Any]", handoff.get("claims") or [])
    return (
        f"- {name(handoff.get('id'))} from {member_name(sender.get('member'))} to "
        f"{receiver_name(handoff.get('receiver'))}: {name(handoff.get('state'))}, {len(claims)} claims"
    )


def place_label(session: Mapping[str, Any]) -> str:
    """Where a session works as people read it: the part in its source, the source alone, else the git branch."""
    place = cast("Mapping[str, Any]", session.get("place") or {})
    source = cast("Mapping[str, Any]", place.get("source") or {}).get("name")
    part = cast("Mapping[str, Any]", place.get("part") or {}).get("label")
    if part and source:
        return f"{part} in {source}"
    return str(part or source or session.get("branch") or "-")


def session_line(session: Mapping[str, Any]) -> str:
    member = member_name(session.get("member"))
    place = place_label(session)
    return (
        f"- {name(session.get('id'))} {member} on {name(session.get('host_kind'))} ({name(session.get('state'))}, "
        f"{name(place, 120)})"
    )


def board_text(board: Mapping[str, Any], budget: int) -> str:
    sessions = cast("list[Mapping[str, Any]]", board.get("sessions") or [])
    claims = cast("list[Mapping[str, Any]]", board.get("claims") or [])
    lines = Lines(budget).add(
        f"Board at position {name(board.get('cursor'))}: {len(sessions)} live sessions, {len(claims)} claims"
        + ("." if board.get("changed") else ", unchanged.")
    )
    lines.extend(session_line(session) for session in sessions)
    lines.extend(claim_line(claim) for claim in claims)
    return lines.text()


def who_text(who: Mapping[str, Any], path: str | None, budget: int) -> str:
    rows = cast("list[Mapping[str, Any]]", who.get("sessions") or [])
    holders = cast("list[Mapping[str, Any]]", who.get("path_holders") or [])
    lines = Lines(budget).add(f"{len(rows)} live sessions." if rows else "Nobody works in this project now.")
    for row in rows:
        lines.add(session_line(cast("Mapping[str, Any]", row.get("session") or {})))
        lines.extend("  " + claim_line(claim) for claim in cast("list[Mapping[str, Any]]", row.get("claims") or []))
    if path is not None:
        if holders:
            lines.add(f"{name(path, 200)} is held by:").extend(conflict_line(holder) for holder in holders)
        else:
            lines.add(f"Nobody else holds {name(path, 200)}.")
    return lines.text()


@component
class StatusTools(ToolSet):
    def __init__(self, kit: ToolKit, heads: ReadHeads, properties: BatonProperties) -> None:
        self._kit = kit
        self._heads = heads
        self._console = properties.public_url.rstrip("/")

    def tools(self) -> Mapping[str, ToolFunction]:
        return {"baton_status": self.status, "baton_board": self.board, "baton_who": self.who}

    async def _claims(self, call: ToolCall, query: ClaimQuery) -> list[ClaimView]:
        page = await self._kit.ask(ListClaims(call.principal, query))
        return list(page.items)

    async def _blocking(self, call: ToolCall, mine: Sequence[ClaimView]) -> list[dict[str, Any]]:
        """The granted claims of others that each waiting claim of the caller's conflicts with, once each."""
        found: dict[uuid.UUID, dict[str, Any]] = {}
        for waiting in (view for view in mine if view.claim.state is ClaimState.WAITING):
            claim = waiting.claim
            query = ClaimQuery(
                project_id=claim.project_id,
                source_id=claim.source_id,
                states=(ClaimState.GRANTED,),
                kind=claim.kind,
                page=PageRequest.of(MAX_LIMIT, None),
            )
            for other in await self._claims(call, query):
                if other.claim.id not in found and claim.conflicts_with(other.claim):
                    found[other.claim.id] = conflict_body(ConflictView(other))
        return [found[key] for key in sorted(found)]

    async def _pending_handoffs(self, call: ToolCall, project: uuid.UUID | None) -> list[dict[str, Any]]:
        handoffs = HandoffFilter(
            project_id=project, direction=RECEIVED, pending=True, page=PageRequest.of(MAX_LIMIT, None)
        )
        return _items(await self._kit.ask(ListHandoffs(call.principal, handoffs)))

    async def status(self, call: ToolCall) -> ToolAnswer:
        project = await project_id(self._kit, call)
        session = await self._kit.optional_session(call, project_id=project)
        holder = ClaimQuery(
            project_id=project,
            states=LIVE,
            holder_session_id=session,
            holder_me=session is None,
            page=PageRequest.of(MAX_LIMIT, None),
        )
        mine = await self._claims(call, holder)
        inbox = await self._kit.ask(ListInbox(call.principal, limit=MAX_LIMIT, done=False, project_id=project))
        body: dict[str, Any] = {
            "session": await self._kit.ask(GetSession(call.principal, session)) if session is not None else None,
            "claims": [claim_body(view) for view in mine],
            "notices": [],
            "conflicts_for_me": await self._blocking(call, mine),
            "pending_handoffs": await self._pending_handoffs(call, project),
            "inbox_open": len(_items(inbox)),
        }
        hooks = cast("Mapping[str, Any]", body["session"] or {}).get("hooks_state")
        body["hooks_note"] = HOOKS_NOTE if body["session"] is not None and hooks != "active" else None
        view = await self._board_view(call, project, body, mine, _items(inbox))
        view = dataclasses.replace(view, inbox_more=inbox.get("next_cursor") is not None)
        if session is not None:  # last: a notice is taken once, so nothing after this may fail and lose it
            require_answer_fits(call.spec, body)
            body["notices"] = await self._kit.take_notices(call, session)
        text = fallback_text(dataclasses.replace(view, notices=body["notices"]), call.spec.text_budget)
        return ToolAnswer(body, text, position_meta())

    async def _board_view(
        self,
        call: ToolCall,
        project: uuid.UUID | None,
        status: Mapping[str, Any],
        mine: Sequence[ClaimView],
        inbox: Sequence[Mapping[str, Any]],
    ) -> BoardView:
        """What the text fallback says beyond the status itself: the project's live sessions and claims, who waits
        behind the caller's claims, the approvals waiting for them, the time in their zone (docs/design/mcp-app.md
        "Text fallback")."""
        session = cast("Mapping[str, Any] | None", status["session"])
        if project is None and session is not None and session.get("project"):
            project = body_id(str(cast("Mapping[str, Any]", session["project"])["id"]), "prj", "/project")
        now, _ = await self._heads.moment(call.principal)
        me = await self._kit.ask(GetMe(call.principal))
        zone = me.member.time_zone if me.member is not None else "UTC"
        found: Mapping[str, Any] | None = None
        sessions: list[dict[str, Any]] = []
        claims: list[ClaimView] = []
        if project is not None:
            found = await self._kit.ask(GetProject(call.principal, project))
            page = PageRequest.of(MAX_LIMIT, None)
            sessions = _items(
                await self._kit.ask(ListSessions(call.principal, SessionQuery(project_id=project, live=True), page))
            )
            claims = await self._claims(call, ClaimQuery(project_id=project, states=LIVE, page=page))
        held = [view for view in mine if view.claim.state is ClaimState.GRANTED]
        waiters = [
            Waiter(claim_body(other), claim_body(own))
            for own in held
            for other in claims
            if other.claim.state is ClaimState.WAITING and other.claim.conflicts_with(own.claim)
        ]
        titles: dict[str, list[str]] = {}
        for handoff in cast("list[Mapping[str, Any]]", status["pending_handoffs"]):
            for ref in cast("list[str]", handoff.get("items") or [])[:HANDOFF_TITLES]:
                item = cast("Mapping[str, Any]", await self._kit.ask(GetItem(call.principal, str(ref))))
                titles.setdefault(str(handoff.get("id")), []).append(str(item.get("title") or ref))
        return BoardView(
            now=now,
            zone=zone,
            project={"name": found.get("name"), "key": found.get("key")} if found is not None else None,
            me=typeid("mbr", call.principal.member_id) if call.principal.member_id is not None else None,
            session=str(session["id"]) if session is not None else None,
            this=session,
            sessions=sessions,
            claims=[claim_body(view) for view in claims] if claims else list(status["claims"]),
            conflicts=list(status["conflicts_for_me"]),
            own=list(status["claims"]),
            waiting_mine=[claim_body(view) for view in mine if view.claim.state is ClaimState.WAITING],
            waiters=waiters,
            handoffs=list(status["pending_handoffs"]),
            approvals=[
                item for item in inbox if item.get("kind") == APPROVAL and "approve" in (item.get("actions") or [])
            ],
            inbox_open=int(status["inbox_open"]),
            hooks_note=status.get("hooks_note"),
            console=self._console,
            handoff_titles=titles,
        )

    async def board(self, call: ToolCall) -> ToolAnswer:
        project = await project_id(self._kit, call)
        session = (
            await self._kit.optional_session(call, project_id=project) if call.get("session") is not None else None
        )
        now, head = await self._heads.moment(call.principal)
        sessions = await self._kit.ask(
            ListSessions(call.principal, SessionQuery(project_id=project, live=True), PageRequest.of(MAX_LIMIT, None))
        )
        claims = await self._claims(
            call, ClaimQuery(project_id=project, states=LIVE, page=PageRequest.of(MAX_LIMIT, None))
        )
        mine = (
            [view for view in claims if view.claim.holder.session_id == session]
            if session is not None
            else [view for view in claims if view.claim.holder.member_id == call.principal.member_id]
        )
        project_ref = None
        if project is not None:
            found = await self._kit.ask(GetProject(call.principal, project))
            project_ref = {"id": typeid("prj", project), "key": str(found["key"])}
        cursor = str(head)
        body: dict[str, Any] = {
            "project": project_ref,
            "generated_at": format_time(now),
            "cursor": cursor,
            "changed": call.text("since") != cursor,
            "sessions": _items(sessions),
            "claims": [claim_body(view) for view in claims],
            "my_conflicts": await self._blocking(call, mine),
            "my_pending_handoffs": await self._pending_handoffs(call, project),
            "refresh_seconds": REFRESH_SECONDS,
        }
        return ToolAnswer(body, board_text(body, call.spec.text_budget), position_meta())

    async def who(self, call: ToolCall) -> ToolAnswer:
        project = await project_id(self._kit, call)
        report = cast("Mapping[str, Any]", await self._kit.ask(ReportWho(call.principal, project_id=project)))
        rows = cast("list[Mapping[str, Any]]", report.get("sessions") or [])
        path = call.text("path")
        holders: list[dict[str, Any]] = []
        if path is not None:
            check = model(
                CheckRequestBody,
                present(
                    {
                        "paths": [path],
                        "branch": call.get("branch"),
                        "project": typeid("prj", project) if project is not None else None,
                    }
                ),
            )
            checked = check_body(await self._kit.ask(CheckPaths(call.principal, check_spec(call.principal, check))))
            for result in cast("list[Mapping[str, Any]]", checked.get("results") or []):
                holders.extend(dict(conflict) for conflict in cast("list[Any]", result.get("conflicts") or []))
        body = {
            "sessions": [{"session": dict(row["session"]), "claims": list(row.get("claims") or [])} for row in rows],
            "path_holders": holders,
        }
        return ToolAnswer(body, who_text(body, path, call.spec.text_budget), position_meta())
