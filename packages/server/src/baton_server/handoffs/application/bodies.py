"""Handoffs as the contract writes them (``Handoff``, ``HandoffPage``), shared by REST, MCP and the briefing.

A page of handoffs is rendered with one batch read per kind of thing it names, never one per row: the references
(``References.book``: senders, receivers, deciders, text authors), the team names, the carried claims' ``Claim``
bodies (``CoordinationApi.claim_bodies``), the items' human ids and the texts of the context and decline reasons.
Free text comes as ``AuthoredText``: the text as written, its author, and the frame agents receive.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Any

from pyfly.container import service

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.coordination.application.api import CoordinationApi
from baton_server.handoffs.application.ports import Items, People, Projects
from baton_server.handoffs.domain.handoffs import CONTEXT_FIELDS, CONTEXT_LIMIT, REASON_MAX, Handoff
from baton_server.journal.application.api import AsOf, Journal, TextView
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.pagination import Page
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.references import ReferenceBook, References
from baton_server.shared.kernel.text import frame

type Body = dict[str, Any]


def _time(moment: dt.datetime | None) -> str | None:
    return format_time(moment) if moment is not None else None


def _id(prefix: str, value: uuid.UUID | None) -> str | None:
    return encode(prefix, value) if value is not None else None


def named_claims(handoff: Handoff) -> tuple[uuid.UUID, ...]:
    """The claims a handoff's body names: those it carries, then those a revocation released while it was pending,
    in their states, so its receiver's Inbox row counts the released among all it carried (ADR 0052, D356)."""
    return (*handoff.claim_ids, *handoff.released_claim_ids)


def _authored(text: TextView | None, book: ReferenceBook, limit: int) -> Body | None:
    """``AuthoredText`` of a stored text; an erased one keeps its author and reads as empty (ADR 0016)."""
    if text is None:
        return None
    author = book.member(text.author_member_id)
    body = text.body or ""
    name = str(author["display_name"]) if author is not None else "unknown"
    return {"text": body, "author": author, "framed": frame(body, name, None, limit)}


@service
class HandoffBodies:
    def __init__(
        self,
        references: References,
        people: People,
        items: Items,
        coordination: CoordinationApi,
        journal: Journal,
        clock: DatabaseClock,
        projects: Projects,
    ) -> None:
        """``projects`` limits a handoff's items to those of projects the reader may see: a removal handoff of
        every project lists only what each reader may see (D185)."""
        self._projects = projects
        self._references = references
        self._people = people
        self._items = items
        self._coordination = coordination
        self._journal = journal
        self._clock = clock

    async def handoff(self, principal: Principal, handoff: Handoff, *, moment: AsOf | None = None) -> Body:
        return (await self.handoffs(principal, [handoff], moment=moment))[0]

    async def page(self, principal: Principal, page: Page[Handoff], *, moment: AsOf | None = None) -> Body:
        return {"items": await self.handoffs(principal, page.items, moment=moment), "next_cursor": page.next_cursor}

    async def handoffs(
        self, principal: Principal, handoffs: Sequence[Handoff], *, moment: AsOf | None = None
    ) -> list[Body]:
        """The bodies as the reader may see them: the claims and items of projects it may see; for a past read the
        claims as they stood at ``moment`` and the time left counted from that moment."""
        if not handoffs:
            return []
        org_id = principal.org_id
        text_ids = [text for h in handoffs for text in h.context.values()]
        text_ids += [h.decline_reason_text_id for h in handoffs if h.decline_reason_text_id is not None]
        texts = await self._journal.texts(org_id, text_ids) if text_ids else {}
        members = {h.receiver.member_id for h in handoffs} | {h.decided_by_member_id for h in handoffs}
        members |= {text.author_member_id for text in texts.values()}
        book = await self._references.book(
            org_id,
            attributions=[h.sender for h in handoffs],
            members=[m for m in members if m is not None],
            agents=[h.receiver.agent_id for h in handoffs if h.receiver.agent_id is not None],
        )
        teams = await self._people.team_names(
            org_id, {h.receiver.team_id for h in handoffs if h.receiver.team_id is not None}
        )
        claim_ids = [c for h in handoffs for c in named_claims(h)]
        claims = await self._coordination.claim_bodies(principal, claim_ids, moment=moment)
        found = await self._items.by_id(org_id, {i for h in handoffs for i in h.item_ids})
        visible = await self._projects.visible_projects(principal)
        items = {
            item_id: item
            for item_id, item in found.items()
            if item.project_id is None or (item.project_id in visible and principal.can_see_project(item.project_id))
        }
        now = moment.committed_at if moment is not None else await self._clock.now()
        return [self._body(h, book, teams, claims, items, texts, now) for h in handoffs]

    def _body(
        self,
        handoff: Handoff,
        book: ReferenceBook,
        teams: Any,
        claims: Any,
        items: Any,
        texts: Any,
        now: dt.datetime,
    ) -> Body:
        receiver = handoff.receiver
        team = receiver.team_id
        return {
            "id": encode("hof", handoff.id),
            "project": _id("prj", handoff.project_id),
            "sender": book.attribution(handoff.sender, handoff.created_at),
            "sender_kind": handoff.sender_kind.value,
            "receiver": {
                "kind": receiver.kind.value,
                "member": book.member(receiver.member_id),
                "session": _id("ses", receiver.session_id),
                "agent": book.agent(receiver.agent_id),
                "team": {"id": encode("team", team), "name": teams.get(team, "")} if team is not None else None,
            },
            "state": handoff.state.value,
            "claims": [claims[claim_id] for claim_id in named_claims(handoff) if claim_id in claims],
            "items": [items[item_id].human_id for item_id in handoff.item_ids if item_id in items],
            "runs": [encode("run", run_id) for run_id in handoff.run_ids],
            "context": {
                name: _authored(texts.get(handoff.context[name]), book, CONTEXT_LIMIT)
                if name in handoff.context
                else None
                for name in CONTEXT_FIELDS
            },
            "evidence": [{"kind": link.kind, "ref": link.ref} for link in handoff.evidence],
            "expires_at": {
                "at": format_time(handoff.expires_at),
                "seconds_remaining": max(0, int((handoff.expires_at - now).total_seconds()))
                if handoff.state.pending
                else 0,
            },
            "acknowledged_at": _time(handoff.acknowledged_at),
            "decided_at": _time(handoff.decided_at),
            "decided_by": book.member(handoff.decided_by_member_id),
            "accepting_session": _id("ses", handoff.accepting_session_id),
            "claims_parked_until": _time(handoff.claims_parked_until),
            "decline_reason": _authored(texts.get(handoff.decline_reason_text_id), book, REASON_MAX)
            if handoff.decline_reason_text_id is not None
            else None,
            "created_at": format_time(handoff.created_at),
            "version": handoff.version,
        }
