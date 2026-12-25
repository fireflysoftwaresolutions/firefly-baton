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

Each answer's structured content stays within 64 KiB (ADR 0038) as it is sent, each authored text in its frame
(``sent_size``): a project's live board can hold thousands of claims and hundreds of sessions, so the lists are cut
from their ends, the longest first (``fit``), ``baton_who`` lists at most ``PER_SESSION`` claims of each session, and
the text says how many more there are.

Every name, title and path in the text goes through ``sanitize_inline()``; every reason through ``frame()``.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from pyfly.container import component
from pyfly.data.transaction import Isolation, TransactionTemplate

from baton_protocol.canonical import format_time
from baton_protocol.ids import decode
from baton_server.configuration import BatonProperties
from baton_server.coordination.adapters.web.controller import check_spec
from baton_server.coordination.adapters.web.models import CheckRequestBody
from baton_server.coordination.adapters.web.representation import check_body
from baton_server.coordination.application.bodies import claim_body, conflict_body
from baton_server.coordination.application.commands import (
    BlockingClaims,
    CheckPaths,
    ClaimQuery,
    CountSessionClaims,
    ListClaims,
    MemberHasClaims,
    WaitingBehind,
)
from baton_server.coordination.application.views import ClaimView, ConflictView
from baton_server.coordination.domain.claims import ClaimState
from baton_server.execution.application.api import ExecutionApi
from baton_server.execution.application.commands import (
    GetSession,
    IdleDirectSessions,
    ListSessions,
    ResolveSession,
)
from baton_server.execution.application.sessions import SessionQuery
from baton_server.handoffs.application.commands import ListHandoffs
from baton_server.handoffs.application.services import HandoffFilter
from baton_server.identity.application.messages import GetMe, ListDevices
from baton_server.identity.application.views import MeView
from baton_server.inbox.application.commands import ListInbox, ListRequests
from baton_server.integration.mcp.answers import AS_WRITTEN_META, ToolAnswer, framed_for_agents, written_texts
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet, require_answer_fits
from baton_server.integration.mcp.fallback import BoardView, Waiter, fallback_text, is_mine, parse_time, shown_sessions
from baton_server.integration.mcp.text import (
    ANSWER_LIMIT,
    Lines,
    holder_name,
    member_name,
    name,
    quoted,
    resource_label,
    until,
)
from baton_server.integration.mcp.tools.kit import ReadHeads, ToolKit, position_meta
from baton_server.integration.mcp.tools.projects import project_id
from baton_server.integration.mcp.tools.sessions import HOOKLESS
from baton_server.integration.mcp.tools.support import model, present
from baton_server.knowledge.application.commands import ReportWho
from baton_server.portfolio.application.commands import GetPolicyDefaults, GetProject, GetProjectPolicy
from baton_server.shared.kernel.assignment import DIRECT_HOST
from baton_server.shared.kernel.pagination import MAX_LIMIT, Page, PageRequest
from baton_server.shared.kernel.text import ELLIPSIS
from baton_server.shared.web.representation import body_id, body_ids, typeid
from baton_server.work.application.api import WorkApi

LIVE = (ClaimState.GRANTED, ClaimState.WAITING)
REFRESH_SECONDS = 10
RECEIVED = "received"
APPROVAL = "approval"
HANDOFF_TITLES = 2  # the work items a handoff's line names
HOOKS_NOTE = HOOKLESS  # the briefing's line for hosts without hooks (contracts/mcp.md)
STRUCTURED_LIMIT = 64 * 1024
"""The structured content's ceiling (ADR 0038, overview.md "Performance budgets")."""
BOARD_CLAIMS = 100
"""The page of a project's live claims the board reads: about 30 fit in 64 KiB, so a larger page is read for nothing."""
PER_SESSION = 5
"""The claims ``baton_who`` lists for each session, as ``baton_work_board`` lists 5 cards a cell; the text counts the
rest."""
NOTICES_ROOM = 16 * 1024
"""Room the status answer keeps for the notices it takes last: a taken notice is never sent again, so notices are
never cut."""
WITHIN = "to keep the answer within 64 KiB"
HANDOFF = "handoff"
ASKING = ("open", "answered")
"""The states of a handoff request a waiter card shows: open (Not yet answers it) or answered (the card folds)."""
WAITERS = 20
"""``waiting_for_me``'s ceiling (contracts/mcp-tools.json ``BoardSnapshot``)."""
ITEMS_PER_HANDOFF = 5
ITEMS_LIMIT = 50
"""The titles ``handoff_items`` carries: the first 5 items of each pending handoff, at most 50 in all."""
HANDOFF_REQUEST_PAGES = 5
"""The most pages of received requests read for the held claims' handoff requests: 1,000 requests, newest first."""
LIMITS = ("lease_minutes", "connector_claim_lease_minutes", "max_hold_minutes")
CONNECTOR = "connector"
READER_LISTS = ("waiting_for_me", "my_pending_handoffs", "my_waits", "my_conflicts", "handoff_items")
"""The lists of the snapshot that are about the reader, cut only once the project's sessions and claims are gone."""


def structured_size(value: Any) -> int:
    """The bytes of ``value`` as compact UTF-8 JSON, the form the structured content is sent in."""
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False, default=str).encode())


def sent_size(value: Any) -> int:
    """The bytes of ``value`` as the structured content sends it: each authored text in its frame, which can be
    longer than the text as written (``framed_for_agents``)."""
    return structured_size(framed_for_agents(value))


def fit(
    body: dict[str, Any],
    keys: Sequence[str],
    ceiling: int = STRUCTURED_LIMIT,
    measure: Callable[[Any], int] = structured_size,
) -> dict[str, int]:
    """Cuts the lists ``body[key]`` from their ends until ``body`` fits ``ceiling`` bytes as ``measure`` counts them,
    each time from the list with the most bytes left, so every list keeps a share and its first entries in order;
    answers how many entries each list lost. The lists are replaced, never changed in place."""
    sizes = {key: [measure(item) for item in body[key]] for key in keys}
    left = {key: sum(sizes[key]) for key in keys}
    kept = {key: len(sizes[key]) for key in keys}
    total = measure(body)
    while total > ceiling:
        longest = max((key for key in keys if kept[key]), key=lambda key: left[key], default=None)
        if longest is None:
            break
        kept[longest] -= 1
        size = sizes[longest][kept[longest]]
        left[longest] -= size
        total -= size + (1 if kept[longest] else 0)  # the entry and the comma before it
    for key in keys:
        if kept[key] < len(sizes[key]):
            body[key] = list(body[key][: kept[key]])
    return {key: len(sizes[key]) - kept[key] for key in keys}


@dataclass(frozen=True, slots=True)
class Listing:
    """How much of a list an answer holds: ``shown`` of the ``total`` read; ``more`` when the read stopped at a page
    and the list goes on."""

    shown: int
    total: int
    more: bool = False

    @property
    def cut(self) -> bool:
        return self.shown < self.total

    def count(self, noun: str) -> str:
        return f"{self.total}{' or more' if self.more else ''} {noun}"

    def rest(self, noun: str) -> str:
        """The entries not listed: "260 more sessions", "475 or more claims"."""
        return f"{self.total - self.shown}{' or more' if self.more else ' more'} {noun}"


def fit_who(body: dict[str, Any]) -> Listing:
    """``baton_who``'s answer within the ceiling as it is sent (``sent_size``): at most ``PER_SESSION`` claims of each
    session, then as many sessions as fit, then as many holders of the path as fit; answers how many sessions it
    lists."""
    rows = cast("list[Mapping[str, Any]]", body["sessions"])
    body["sessions"] = [
        {
            "session": row["session"],
            "run_step": row.get("run_step"),
            "claims": list(cast("list[Any]", row["claims"])[:PER_SESSION]),
        }
        for row in rows
    ]
    fit(body, ("sessions",), measure=sent_size)
    fit(body, ("path_holders",), measure=sent_size)
    return Listing(len(body["sessions"]), len(rows))


def fit_snapshot(body: dict[str, Any], referenced: Collection[str]) -> dict[str, int]:
    """The live board's snapshot within the ceiling, as it is sent (``sent_size``): first the project's sessions and
    the claims nothing of the reader's names, then, only if that is not enough, the reader's own lists (who waits on
    them last but one, the oldest kept); a claim the reader's kept lists name stays in ``claims`` while they name it.
    Answers how many entries each list lost."""
    claims = cast("list[dict[str, Any]]", body["claims"])
    body["claims"] = [claim for claim in claims if claim["id"] in referenced]
    body["claims_more"] = [claim for claim in claims if claim["id"] not in referenced]
    cut = fit(body, ("sessions", "claims_more"), measure=sent_size)
    body["claims"] = [*body["claims"], *body.pop("claims_more")]
    cut["claims"] = cut.pop("claims_more")
    if sent_size(body) > STRUCTURED_LIMIT:
        cut.update(fit(body, READER_LISTS, measure=sent_size))
        kept_handoffs = cast("list[Mapping[str, Any]]", body["my_pending_handoffs"])
        named = {str(ref) for handoff in kept_handoffs for ref in cast("list[Any]", handoff.get("items") or [])}
        body["handoff_items"] = [entry for entry in body["handoff_items"] if entry["id"] in named]
        still = _claims_named(body)
        dropped = [claim for claim in body["claims"] if claim["id"] in referenced and claim["id"] not in still]
        body["claims"] = [claim for claim in body["claims"] if claim not in dropped]
        cut["claims"] += len(dropped)
    return cut


def _claims_named(body: Mapping[str, Any]) -> set[str]:
    """The claims the reader's lists of a snapshot name, which ``claims`` carries."""
    named = {str(wait["claim"]) for wait in cast("list[Mapping[str, Any]]", body["my_waits"])}
    for waiter in cast("list[Mapping[str, Any]]", body["waiting_for_me"]):
        named.add(str(waiter["claim"]))
        if waiter.get("first_waiter"):
            named.add(str(waiter["first_waiter"]))
    return named


FAR = dt.datetime.max.replace(tzinfo=dt.UTC)


def _at(value: object) -> dt.datetime:
    return parse_time(value) or FAR


def _line_key(view: ClaimView) -> tuple[int, dt.datetime, uuid.UUID]:
    """A waiting claim's place in line: its queue position, then when it asked, then its id."""
    position = view.queue_position if view.queue_position is not None else MAX_LIMIT
    return position, _asked_at(view), view.claim.id


def _asked_at(view: ClaimView) -> dt.datetime:
    """When a waiting claim asked, as ``Claim.requested_at`` writes it: when it joined the queue."""
    claim = view.claim
    return claim.queued_at or claim.granted_at or claim.requested_at


def _waiter_claims(waiters: Sequence[Mapping[str, Any]]) -> list[str]:
    named: list[str] = []
    for waiter in waiters:
        named.append(str(waiter["claim"]))
        if waiter.get("first_waiter"):
            named.append(str(waiter["first_waiter"]))
    return named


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


def place_label(session: Mapping[str, Any]) -> str:
    """Where a session works as people read it: the part in its source, the source alone, else the git branch."""
    place = cast("Mapping[str, Any]", session.get("place") or {})
    source = cast("Mapping[str, Any]", place.get("source") or {}).get("name")
    part = cast("Mapping[str, Any]", place.get("part") or {}).get("label")
    if part and source:
        return f"{part} in {source}"
    return str(part or source or session.get("branch") or "-")


def session_line(session: Mapping[str, Any], *, named: bool = True) -> str:
    """A session as one line; without ``named`` (the live board's text, which names nobody) no member's name."""
    member = f" {member_name(session.get('member'))}" if named else ""
    place = place_label(session)
    return (
        f"- {name(session.get('id'))}{member} on {name(session.get('host_kind'))} ({name(session.get('state'))}, "
        f"{name(place, 120)})"
    )


def board_text(
    board: Mapping[str, Any], budget: int, sessions: Listing | None = None, claims: Listing | None = None
) -> str:
    """The board as text, naming nobody (contracts/mcp-app.md "Text and safety"): its sessions by id, host and place,
    its claims by what they cover; ``sessions`` and ``claims`` say how many the answer lists of how many it read."""
    listed_sessions = cast("list[Mapping[str, Any]]", board.get("sessions") or [])
    listed_claims = cast("list[Mapping[str, Any]]", board.get("claims") or [])
    sessions = sessions or Listing(len(listed_sessions), len(listed_sessions))
    claims = claims or Listing(len(listed_claims), len(listed_claims))
    head = f"Board at position {name(board.get('cursor'))}: {sessions.count('live sessions')}, {claims.count('claims')}"
    head += "" if board.get("changed") else ", unchanged"
    rest = [listing.rest(noun) for listing, noun in ((sessions, "sessions"), (claims, "claims")) if listing.cut]
    head += f"; {' and '.join(rest)} are not listed, {WITHIN}." if rest else "."
    lines = Lines(budget).add(head)
    lines.extend(session_line(session, named=False) for session in listed_sessions)
    lines.extend(claim_line(claim) for claim in listed_claims)
    return lines.text()


def who_text(
    who: Mapping[str, Any],
    path: str | None,
    budget: int,
    sessions: Listing | None = None,
    claims_of: Mapping[str, int] | None = None,
) -> str:
    """Who works where as text; ``sessions`` says how many sessions the answer lists, ``claims_of`` how many claims
    each session holds (by its id), so the text counts the ones not listed."""
    rows = cast("list[Mapping[str, Any]]", who.get("sessions") or [])
    holders = cast("list[Mapping[str, Any]]", who.get("path_holders") or [])
    sessions = sessions or Listing(len(rows), len(rows))
    if sessions.cut:
        head = f"{sessions.count('live sessions')}; {sessions.total - sessions.shown} more are not listed, {WITHIN}."
    else:
        head = f"{len(rows)} live sessions." if rows else "Nobody works in this project now."
    lines = Lines(budget).add(head)
    for row in rows:
        session = cast("Mapping[str, Any]", row.get("session") or {})
        claims = cast("list[Mapping[str, Any]]", row.get("claims") or [])
        lines.add(session_line(session))
        lines.extend("  " + claim_line(claim) for claim in claims)
        held = (claims_of or {}).get(str(session.get("id")), len(claims))
        if held > len(claims):
            lines.add(f"  ({held - len(claims)} more claims of this session)")
    if path is not None:
        if holders:
            lines.add(f"{name(path, 200)} is held by:").extend(conflict_line(holder) for holder in holders)
        else:
            lines.add(f"Nobody else holds {name(path, 200)}.")
    return lines.text()


def with_cut_note(text: str, cut: Mapping[str, int], budget: int) -> str:
    """The status text, ending with how many of the caller's claims, conflicts and pending handoffs the structured
    answer does not list, when it had to cut any; the note replaces the text's end when the budget is full."""
    words = {"claims": "of your claims", "conflicts_for_me": "conflicts", "pending_handoffs": "pending handoffs"}
    rest = [f"{count} more {words[key]}" for key, count in cut.items() if count]
    if not rest:
        return text
    note = f"{' and '.join(rest)} are not listed, {WITHIN}."
    room = min(budget, ANSWER_LIMIT) - len(note) - 1
    kept = text if len(text) <= room else text[: max(room - 1, 0)] + ELLIPSIS
    return f"{kept}\n{note}" if kept else note


@component
class StatusTools(ToolSet):
    def __init__(
        self, kit: ToolKit, heads: ReadHeads, properties: BatonProperties, work: WorkApi, execution: ExecutionApi
    ) -> None:
        self._kit = kit
        self._heads = heads
        self._console = properties.public_url.rstrip("/")
        self._work = work
        self._execution = execution

    def tools(self) -> Mapping[str, ToolFunction]:
        return {"baton_status": self.status, "baton_board": self.board, "baton_who": self.who}

    async def _claims(self, call: ToolCall, query: ClaimQuery) -> list[ClaimView]:
        return list((await self._claims_page(call, query)).items)

    async def _claims_page(self, call: ToolCall, query: ClaimQuery) -> Page[ClaimView]:
        return await self._kit.ask(ListClaims(call.principal, query))

    async def _blocking(self, call: ToolCall, mine: Sequence[ClaimView]) -> list[dict[str, Any]]:
        """The granted claims that the caller's waiting claims conflict with, once each and whatever their kind or
        source (coordination's ``BlockingClaims``: one bounded read per scope, so a synced folder's path claim is
        blocked by its library's document claim, D75)."""
        blocked = await self._blocked(call, [view for view in mine if view.claim.state is ClaimState.WAITING])
        found = {other.claim.id: conflict_body(ConflictView(other)) for views in blocked.values() for other in views}
        return [found[key] for key in sorted(found)]

    async def _blocked(self, call: ToolCall, waiting: Sequence[ClaimView]) -> dict[uuid.UUID, list[ClaimView]]:
        if not waiting:
            return {}
        return await self._kit.ask(BlockingClaims(call.principal, tuple(view.claim for view in waiting)))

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
        lists = ("claims", "conflicts_for_me", "pending_handoffs")
        cut = fit(body, lists, STRUCTURED_LIMIT - NOTICES_ROOM, measure=sent_size)
        view = await self._board_view(call, project, body, mine, _items(inbox))
        view = dataclasses.replace(view, inbox_more=inbox.get("next_cursor") is not None)
        if session is not None:  # last: a notice is taken once, so nothing after this may fail and lose it
            require_answer_fits(call.spec, body)
            body["notices"] = await self._kit.take_notices(call, session)
        text = fallback_text(dataclasses.replace(view, notices=body["notices"]), call.spec.text_budget)
        return ToolAnswer(body, with_cut_note(text, cut, call.spec.text_budget), position_meta())

    async def _board_view(
        self,
        call: ToolCall,
        project: uuid.UUID | None,
        status: Mapping[str, Any],
        mine: Sequence[ClaimView],
        inbox: Sequence[Mapping[str, Any]],
    ) -> BoardView:
        """What the text fallback says beyond the status itself: the project's live sessions, the claims of the few
        sessions it lists, who waits behind the caller's claims, the approvals waiting for them, the time in their
        zone (docs/design/mcp-app.md "Text fallback"). It reads only what the text shows: the waiting claims that
        conflict with the caller's (one read per source and kind), at most ``PER_SESSION`` claims of each listed
        session the status has not read with a count of the rest, and the handoffs' item titles in one read."""
        session = cast("Mapping[str, Any] | None", status["session"])
        if project is None and session is not None and session.get("project"):
            project = body_id(str(cast("Mapping[str, Any]", session["project"])["id"]), "prj", "/project")
        now, _ = await self._heads.moment(call.principal)
        me = await self._kit.ask(GetMe(call.principal))
        zone = me.member.time_zone if me.member is not None else "UTC"
        found: Mapping[str, Any] | None = None
        sessions: list[dict[str, Any]] = []
        if project is not None:
            found = await self._kit.ask(GetProject(call.principal, project))
            page = PageRequest.of(MAX_LIMIT, None)
            sessions = _items(
                await self._kit.ask(ListSessions(call.principal, SessionQuery(project_id=project, live=True), page))
            )
        held = [view for view in mine if view.claim.state is ClaimState.GRANTED]
        behind = await self._waiting_behind(call, held, call.principal.member_id)
        waiters = [Waiter(claim_body(other), claim_body(own)) for own in held for other in behind.get(own.claim.id, ())]
        view = BoardView(
            now=now,
            zone=zone,
            project={"name": found.get("name"), "key": found.get("key")} if found is not None else None,
            me=typeid("mbr", call.principal.member_id) if call.principal.member_id is not None else None,
            session=str(session["id"]) if session is not None else None,
            this=session,
            sessions=sessions,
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
        )
        claims, counts = await self._listed_claims(call, view, read=session is None)
        titles = await self._handoff_titles(call, view.handoffs)
        return dataclasses.replace(view, claims=[*view.own, *claims], held_counts=counts, handoff_titles=titles)

    async def _listed_claims(
        self, call: ToolCall, view: BoardView, *, read: bool
    ) -> tuple[list[dict[str, Any]], dict[str, int]]:
        """The first ``PER_SESSION`` live claims of each session the text lists that the status did not read (all of
        the caller's when it has no session, ``read``), and how many claims each listed session holds."""
        shown = [str(item["id"]) for item in shown_sessions(view) if item.get("id")]
        if not shown:
            return [], {}
        covered = {view.session} if view.session is not None else set[str]()
        if read:
            covered |= {str(item["id"]) for item in view.sessions if is_mine(view, item)}
        claims: list[dict[str, Any]] = []
        for session_id in shown:
            if session_id in covered:
                continue
            query = ClaimQuery(
                holder_session_id=body_id(session_id, "ses", "/session"),
                states=LIVE,
                page=PageRequest.of(PER_SESSION, None),
            )
            claims.extend(claim_body(found) for found in await self._claims(call, query))
        ids = body_ids(shown, "ses", "/sessions")
        counted = await self._kit.ask(CountSessionClaims(call.principal, ids))
        return claims, {typeid("ses", key): count for key, count in counted.items()}

    async def _handoff_titles(self, call: ToolCall, handoffs: Sequence[Mapping[str, Any]]) -> dict[str, list[str]]:
        """The titles of the first ``HANDOFF_TITLES`` items of each handoff the reader may read, in one read."""
        refs = {
            str(handoff.get("id")): [str(ref) for ref in cast("list[Any]", handoff.get("items") or [])[:HANDOFF_TITLES]]
            for handoff in handoffs
        }
        wanted = [ref for found in refs.values() for ref in found]
        if not wanted:
            return {}
        known = await self._titles(call, wanted)
        return {handoff: [known[ref] for ref in found if ref in known] for handoff, found in refs.items()}

    async def _titles(self, call: ToolCall, refs: Sequence[str]) -> dict[str, str]:
        return await TransactionTemplate(isolation=Isolation.REPEATABLE_READ, read_only=True).execute(
            lambda: self._work.item_titles(call.principal, refs)
        )

    async def board(self, call: ToolCall) -> ToolAnswer:
        """The live board's snapshot (contracts/mcp-app.md "The snapshot"): the project's live sessions and claims,
        who is looking, the reader's conflicts and waits across all their sessions in the project, who waits on the
        reader, the reader's pending handoffs with the titles of their items. A named session must be the caller's,
        and it is never renewed: the board polls every 10 seconds while it is visible, and watching it is no work."""
        project = await project_id(self._kit, call)
        named = call.id("session", "ses")
        if named is not None:  # the caller's own session, else not-found; no TouchSession (ADR 0040)
            await self._kit.ask(ResolveSession(call.principal, named, project_id=project))
        now, head = await self._heads.moment(call.principal)
        me = await self._kit.ask(GetMe(call.principal))
        sessions = await self._kit.ask(
            ListSessions(call.principal, SessionQuery(project_id=project, live=True), PageRequest.of(MAX_LIMIT, None))
        )
        sessions = await self._without_idle_direct(call, sessions)
        page = await self._claims_page(
            call, ClaimQuery(project_id=project, states=LIVE, page=PageRequest.of(BOARD_CLAIMS, None))
        )
        mine = await self._claims(  # the reader's own, in every session, wherever they are in the project's list
            call, ClaimQuery(project_id=project, states=LIVE, holder_me=True, page=PageRequest.of(MAX_LIMIT, None))
        )
        waiting = [view for view in mine if view.claim.state is ClaimState.WAITING]
        held = [view for view in mine if view.claim.state is ClaimState.GRANTED]
        conflicts, blocked_by = await self._blocking_pairs(call, waiting)
        waiters, behind = await self._waiters(call, held, call.principal.member_id)
        project_ref = None
        if project is not None:
            found = await self._kit.ask(GetProject(call.principal, project))
            project_ref = {"id": typeid("prj", project), "key": str(found["key"]), "name": str(found["name"])}
        handoffs = await self._pending_handoffs(call, project)
        cursor = str(head)
        by_id = {str(body["id"]): body for body in (claim_body(view) for view in (*mine, *behind))}
        listed = [claim_body(view) for view in page.items]
        referenced = [*(str(wait["claim"]) for wait in blocked_by), *_waiter_claims(waiters)]
        pinned = [by_id[ref] for ref in dict.fromkeys(referenced) if ref in by_id]
        pinned_ids = {str(claim["id"]) for claim in pinned}
        body: dict[str, Any] = {
            "project": project_ref,
            "reader": await self._reader(call, me, mine),
            "console_url": self._console,
            "limits": await self._limits(call, project),
            "generated_at": format_time(now),
            "cursor": cursor,
            "changed": call.text("since") != cursor,
            "sessions": _items(sessions),
            "claims": [*pinned, *(claim for claim in listed if str(claim["id"]) not in pinned_ids)],
            "my_conflicts": conflicts,
            "my_waits": blocked_by,
            "waiting_for_me": waiters,
            "my_pending_handoffs": handoffs,
            "handoff_items": await self._handoff_items(call, handoffs),
            "refresh_seconds": REFRESH_SECONDS,
        }
        body["run_steps"] = await self._run_steps(call, body["sessions"])
        read_sessions, read_claims = len(body["sessions"]), len(body["claims"])
        fit_snapshot(body, pinned_ids)
        kept = {str(item["id"]) for item in body["sessions"]}
        body["run_steps"] = {key: ref for key, ref in body["run_steps"].items() if key in kept}
        listed_sessions = Listing(len(body["sessions"]), read_sessions, sessions.get("next_cursor") is not None)
        listed_claims = Listing(len(body["claims"]), read_claims, page.next_cursor is not None)
        text = board_text(body, call.spec.text_budget, listed_sessions, listed_claims)
        # The structured content leaves framed, as every answer does: a host without MCP Apps may hand it to the
        # model. The MCP App shows people the texts as written, from _meta, which hosts do not give the model.
        return ToolAnswer(body, text, {**position_meta(), AS_WRITTEN_META: written_texts(body)})

    async def _without_idle_direct(self, call: ToolCall, page: Mapping[str, Any]) -> dict[str, Any]:
        """The live sessions the board lists: a direct session (the person herself) only by getPresence's rule, a
        claim, a run or a write in the last idle_after (D726); an idle one is left out."""
        items = _items(page)
        direct = tuple(decode(str(item["id"]), "ses") for item in items if item.get("host_kind") == DIRECT_HOST)
        idle = await self._kit.ask(IdleDirectSessions(call.principal, direct)) if direct else frozenset()
        kept = [
            item for item in items if item.get("host_kind") != DIRECT_HOST or decode(str(item["id"]), "ses") not in idle
        ]
        return {**page, "items": kept}

    async def _run_steps(self, call: ToolCall, sessions: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """The step each listed session runs (``BoardSnapshot.run_steps``) by its id, under ``reportWho``'s rule
        (``ExecutionApi.run_steps_of_sessions``, D547): one read of the runs for every session; a session that runs
        none has no key."""
        if not sessions:
            return {}
        ids = body_ids([str(item["id"]) for item in sessions], "ses", "/sessions")
        found = await TransactionTemplate(isolation=Isolation.REPEATABLE_READ, read_only=True).execute(
            lambda: self._execution.run_steps_of_sessions(call.principal, ids)
        )
        return {typeid("ses", session_id): ref for session_id, ref in found.items()}

    async def _reader(self, call: ToolCall, me: MeView, mine: Sequence[ClaimView]) -> dict[str, Any]:
        """Who looks at the board, from the call's principal; ``first_time`` from the reader's own records only,
        ``mine`` the reader's live claims the board already read."""
        member = me.member
        return {
            "member": {"id": typeid("mbr", member.id), "display_name": member.display_name}
            if member is not None
            else None,
            "organization": {"id": typeid("org", me.organization.id), "name": me.organization.name},
            "time_zone": (member.time_zone if member is not None else None) or "UTC",
            "first_time": member is not None and await self._first_time(call, member.id, mine),
        }

    async def _first_time(self, call: ToolCall, member_id: uuid.UUID, mine: Sequence[ClaimView]) -> bool:
        """The member never held or waited for a claim in the organization (any state, any project) and has no
        session on a device that is not a connector. A live claim the board read answers at once; otherwise one
        indexed existence read of the member's claims, with no project filter (a claim in a project the reader no
        longer sees still counts), and one session read of one row per such device of their own. The board polls
        every 10 seconds, so the claim read never lists or orders the member's ended claims."""
        if mine or await self._kit.ask(MemberHasClaims(call.principal)):
            return False
        one = PageRequest.of(1, None)
        devices = await self._kit.ask(ListDevices(call.principal, PageRequest.of(MAX_LIMIT, None), member_id=member_id))
        for device in devices.items:
            if device.kind.value == CONNECTOR:
                continue
            query = SessionQuery(member_id=member_id, device_id=device.id)
            if _items(await self._kit.ask(ListSessions(call.principal, query, one))):
                return False
        return True

    async def _limits(self, call: ToolCall, project: uuid.UUID | None) -> dict[str, int]:
        """The project's effective hold limits (getProjectPolicy), else the organization's (getPolicyDefaults)."""
        policy = await self._kit.ask(
            GetProjectPolicy(call.principal, project) if project is not None else GetPolicyDefaults(call.principal)
        )
        effective = cast("Mapping[str, Any]", policy["effective"])
        return {key: int(effective[key]) for key in LIMITS}

    async def _blocking_pairs(
        self, call: ToolCall, waiting: Sequence[ClaimView]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """The granted claims that the reader's waiting claims conflict with (``my_conflicts``), and for each waiting
        claim the ones it conflicts with (``my_waits``), whatever their kind or source (``BlockingClaims``)."""
        blocked = await self._blocked(call, waiting)
        found = {other.claim.id: conflict_body(ConflictView(other)) for views in blocked.values() for other in views}
        conflicts = [found[key] for key in sorted(found)]
        waits = [
            {
                "claim": typeid("clm", view.claim.id),
                "blocked_by": [
                    typeid("clm", key) for key in sorted(o.claim.id for o in blocked.get(view.claim.id, []))
                ],
            }
            for view in waiting
        ]
        return conflicts, waits

    async def _waiters(
        self, call: ToolCall, held: Sequence[ClaimView], member: uuid.UUID | None
    ) -> tuple[list[dict[str, Any]], list[ClaimView]]:
        """Who waits on the reader, one entry per held claim: the conflicting waiting claim of someone else first in
        line, and the newest handoff request the reader received about the claim since it was granted, open or
        answered; ordered by ``since``, at most 20. Also answers the waiting claims it names."""
        if not held:
            return [], []
        behind = await self._waiting_behind(call, held, member)
        first = {key: min(found, key=_line_key) for key, found in behind.items() if found}
        requests = await self._handoff_requests(call, held)
        entries: list[dict[str, Any]] = []
        for view in held:
            waiter = first.get(view.claim.id)
            request = requests.get(view.claim.id)
            if waiter is None and request is None:
                continue
            times = [
                str(value)
                for value in (
                    format_time(_asked_at(waiter)) if waiter is not None else None,
                    request.get("created_at") if request is not None else None,
                )
                if value
            ]
            entries.append(
                {
                    "claim": typeid("clm", view.claim.id),
                    "first_waiter": typeid("clm", waiter.claim.id) if waiter is not None else None,
                    "request": request,
                    "since": min(times, key=_at),
                }
            )
        entries.sort(key=lambda entry: (_at(entry["since"]), entry["claim"]))
        return entries[:WAITERS], [first[key] for key in sorted(first)]

    async def _waiting_behind(
        self, call: ToolCall, held: Sequence[ClaimView], member: uuid.UUID | None
    ) -> dict[uuid.UUID, list[ClaimView]]:
        """For each held claim, the waiting claims of others that conflict with it, in line order: coordination reads
        the waiting claims of the held claims' scopes once, whatever their kind or source, so a document claim behind
        the path claim of a folder that syncs its library is there too (D75), and those of projects the reader may
        not see are not (D185). Nothing held, nothing read."""
        if not held:
            return {}
        found = await self._kit.ask(WaitingBehind(call.principal, tuple(view.claim for view in held)))
        behind = {
            key: [other for other in waiters if member is None or other.claim.holder.member_id != member]
            for key, waiters in found.items()
        }
        return {key: sorted(waiters, key=_line_key) for key, waiters in behind.items() if waiters}

    async def _handoff_requests(self, call: ToolCall, held: Sequence[ClaimView]) -> dict[uuid.UUID, dict[str, Any]]:
        """The newest handoff request the reader received about each held claim since it was granted, open or
        answered: the received requests page by page (newest first), until each held claim has one, a page reaches
        past the oldest grant, before which no request can be about a held claim, or ``HANDOFF_REQUEST_PAGES`` pages
        were read."""
        subjects = {f"claim:{typeid('clm', view.claim.id)}": view for view in held}
        grants = [view.claim.granted_at or view.claim.requested_at for view in held]
        oldest = min((grant for grant in grants if grant is not None), default=None)
        found: dict[uuid.UUID, dict[str, Any]] = {}
        cursor: str | None = None
        for _ in range(HANDOFF_REQUEST_PAGES):
            page = await self._kit.ask(ListRequests(call.principal, limit=MAX_LIMIT, cursor=cursor, direction=RECEIVED))
            items = _items(page)
            for request in items:
                view = subjects.get(str(request.get("subject")))
                if view is None or request.get("kind") != HANDOFF or request.get("state") not in ASKING:
                    continue
                created = parse_time(request.get("created_at"))
                granted = view.claim.granted_at or view.claim.requested_at
                if created is None or (granted is not None and created < granted):
                    continue
                if view.claim.id not in found:  # newest first: the first one kept is the newest
                    found[view.claim.id] = request
            cursor = cast("str | None", page.get("next_cursor"))
            last = parse_time(items[-1].get("created_at")) if items else None
            past = oldest is None or last is None or last < oldest
            if cursor is None or len(found) == len(held) or past:
                break
        return found

    async def _handoff_items(self, call: ToolCall, handoffs: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
        """The titles of the first items of each pending handoff that the reader may read, in the handoffs' order:
        one read for the whole snapshot (``WorkApi.item_titles``); an item the reader may not read is left out."""
        refs: list[str] = []
        for handoff in handoffs:
            refs.extend(str(ref) for ref in cast("list[Any]", handoff.get("items") or [])[:ITEMS_PER_HANDOFF])
        refs = list(dict.fromkeys(refs))[:ITEMS_LIMIT]
        if not refs:
            return []
        titles = await self._titles(call, refs)
        return [{"id": ref, "title": titles[ref]} for ref in refs if ref in titles]

    async def who(self, call: ToolCall) -> ToolAnswer:
        project = await project_id(self._kit, call)
        who = ReportWho(
            call.principal,
            project_id=project,
            claims_per_session=PER_SESSION,
            listed_bytes=STRUCTURED_LIMIT,
            measure=sent_size,  # as fit_who counts the answer, so no session it lists comes without its claims
        )
        report = cast("Mapping[str, Any]", await self._kit.ask(who))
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
        body: dict[str, Any] = {
            "sessions": [
                {
                    "session": dict(row["session"]),
                    "run_step": row.get("run_step"),
                    "claims": list(row.get("claims") or []),
                }
                for row in rows
            ],
            "path_holders": holders,
        }
        ids = body_ids([str(row["session"]["id"]) for row in body["sessions"]], "ses", "/sessions")
        counted = await self._kit.ask(CountSessionClaims(call.principal, ids))
        held = {typeid("ses", session): count for session, count in counted.items()}
        listed = fit_who(body)
        return ToolAnswer(body, who_text(body, path, call.spec.text_budget, listed, held), position_meta())
