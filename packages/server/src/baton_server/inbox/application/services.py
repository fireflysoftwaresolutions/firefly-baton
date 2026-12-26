"""Inbox use cases (R37): requests between members, the one inbox per member, team assignments, mention delivery,
notifications from other contexts, and the expiry of due requests.

Requests are journaled (project chain when they name a project, otherwise the organization chain); inbox items are
personal state and are not. Everything runs in the unit of work the caller opened.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field, replace

from pyfly.container import component, service

from baton_protocol.problems import ProblemType
from baton_server.inbox.application.ports import (
    Direction,
    Directory,
    InboxQuery,
    InboxRepository,
    MentionRepository,
    MentionTarget,
    RequestHistory,
    RequestQuery,
    RequestRepository,
    SubjectWords,
)
from baton_server.inbox.domain.events import TeamAssignmentTaken
from baton_server.inbox.domain.inbox import SUMMARY_LIMIT, InboxItem, InboxKind
from baton_server.inbox.domain.mentions import mention_handles
from baton_server.inbox.domain.requests import TEXT_LIMIT, Addressee, Request, RequestKind, RequestState
from baton_server.inbox.domain.values import parse_enum
from baton_server.journal.application.api import AsOf, Journal
from baton_server.portfolio.application.api import InitiativeSummary, PortfolioApi
from baton_server.shared.kernel.assignment import DIRECT_HOST, PERSON_NOT_AGENT, Channel, channel_of
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, DomainEvent
from baton_server.shared.kernel.facts import FactBus, FactPublisher
from baton_server.shared.kernel.ids import encode, uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, PrincipalKind, ProjectRole, Scope, Surface
from baton_server.shared.kernel.text import sanitize_inline

REASON_LIMIT = 2_000
SWEEP_BATCH = 500
_INBOX_KIND = {
    RequestKind.QUESTION: InboxKind.REQUEST,
    RequestKind.REVIEW: InboxKind.REQUEST,
    RequestKind.HANDOFF: InboxKind.REQUEST,
    RequestKind.APPROVAL: InboxKind.APPROVAL,
}
_ASKS = {
    RequestKind.HANDOFF: ("asks you to hand over {}.", "asks you for a handoff."),
    RequestKind.APPROVAL: ("asks you to approve {}.", "asks you for an approval."),
    RequestKind.REVIEW: ("asks you to review {}.", "asks you for a review."),
    RequestKind.QUESTION: ("asks you a question about {}.", "asks you a question."),
    RequestKind.TAKE: ("asks to take {}.", "asks to take work."),
}
"""What a request's sender asks, about its subject in words and with none."""
_SUBJECT_NOUNS = {"claim": "a claim", "result": "a result", "step": "a run step", "item": "a work item"}
"""A subject its context cannot name, by the kind its reference starts with; any other kind reads as no subject."""


@component
@dataclass(slots=True)
class InboxDeps:
    requests: RequestRepository
    inbox: InboxRepository
    mentions: MentionRepository
    directory: Directory
    portfolio: PortfolioApi
    journal: Journal
    clock: DatabaseClock
    bus: FactPublisher = field(default_factory=FactBus)
    history: RequestHistory | None = None
    subjects: SubjectWords | None = None


@dataclass(frozen=True, slots=True)
class Person:
    id: uuid.UUID
    display_name: str
    former: bool = False


@dataclass(frozen=True, slots=True)
class RequestView:
    request: Request
    people: dict[uuid.UUID, Person]
    team_name: str | None = None


@dataclass(frozen=True, slots=True)
class InboxItemView:
    item: InboxItem
    project_key: str | None
    taken_by: Person | None
    initiative: InitiativeSummary | None = None
    """The initiative the item is about, as it stands now; None for an item of a project or of neither."""


def require_scope(principal: Principal, scope: Scope) -> None:
    if not principal.has_scope(scope):
        raise Forbidden(
            f"The token lacks the {scope.value} scope this operation needs.",
            slug=ProblemType.INSUFFICIENT_SCOPE,
            extensions={"scope": scope.value},
        )


def _request_ref(request_id: uuid.UUID) -> str:
    return encode("req", request_id)


@service
class InboxService:
    def __init__(self, deps: InboxDeps) -> None:
        self._d = deps

    # -- shared steps --------------------------------------------------------------------------------------------

    def _chain(self, request: Request) -> ChainRef:
        if request.project_id is not None:
            return ChainRef.project(request.project_id)
        return ChainRef.organization(request.org_id)

    async def record_request(self, request: Request, events: Sequence[DomainEvent], attribution: Attribution) -> None:
        await self._d.journal.record(
            request.org_id, self._chain(request), events, attribution, project_id=request.project_id
        )

    async def _people(self, org_id: uuid.UUID, ids: Collection[uuid.UUID | None]) -> dict[uuid.UUID, Person]:
        found = await self._d.directory.members(org_id, {member for member in ids if member is not None})
        return {m.id: Person(m.id, m.display_name, m.former) for m in found.values()}

    async def request_view(self, request: Request) -> RequestView:
        people = await self._people(
            request.org_id, [request.from_member_id, request.to.member_id, request.answered_by_member_id]
        )
        team = None
        if request.to.team_id is not None:
            team = (await self._d.directory.team_names(request.org_id, [request.to.team_id])).get(request.to.team_id)
        return RequestView(request, people, team)

    async def _addressee_members(self, org_id: uuid.UUID, to: Addressee) -> list[uuid.UUID]:
        """Who a new request reaches: the member, the team's members, or the agent's person. An agent that is no
        member's answers 404; a person's direct record answers 422 naming the member to write instead, since her
        reads skip it as no agent of hers and the request would wait unread (D729)."""
        if to.member_id is not None:
            return [to.member_id]
        if to.team_id is not None:
            return list(await self._d.directory.team_members(org_id, to.team_id))
        agent = (await self._d.directory.agents(org_id, [to.id])).get(to.id)
        if agent is None or agent.member_id is None:
            raise NotFound("agent")
        if agent.host_kind == DIRECT_HOST:
            raise ValidationFailed(PERSON_NOT_AGENT, errors=[("/to_agent", "the person, not an agent")])
        return [agent.member_id]

    async def _in_team(self, principal: Principal, request: Request) -> bool:
        if request.to.team_id is None or principal.member_id is None:
            return False
        return request.to.team_id in await self._d.directory.teams_of(principal.org_id, principal.member_id)

    async def _visible_to(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], project_id: uuid.UUID | None
    ) -> list[uuid.UUID]:
        """The members who may see the project (everyone when there is no project)."""
        if project_id is None:
            return list(member_ids)
        kept: list[uuid.UUID] = []
        for member_id in member_ids:
            reader = Principal(
                org_id=org_id,
                kind=PrincipalKind.MEMBER,
                scopes=frozenset({Scope.READ}),
                trust=TrustLevel.SYSTEM,
                surface=Surface.LOCAL,
                member_id=member_id,
            )
            if project_id in await self._d.portfolio.visible_projects(reader):
                kept.append(member_id)
        return kept

    # -- notifications -------------------------------------------------------------------------------------------

    async def notify(
        self,
        org_id: uuid.UUID,
        *,
        member_ids: Collection[uuid.UUID],
        kind: str,
        ref_type: str,
        ref_id: str,
        summary: str,
        project_id: uuid.UUID | None,
        group_key: str | None = None,
        exclude: uuid.UUID | None = None,
        reason: str | None = None,
        reason_author_member_id: uuid.UUID | None = None,
        waiting_since: dt.datetime | None = None,
        ends_at: dt.datetime | None = None,
        initiative_id: uuid.UUID | None = None,
    ) -> list[InboxItem]:
        """One inbox item per member (R37.5); team fan-outs share ``group_key`` (R37.1). ``reason`` is the text a
        person gave for a reassignment or a break, with its author: stored once as a text every item of the call
        references, never placed in ``summary`` (D258). ``waiting_since`` and ``ends_at`` order the items (D196):
        since when someone waits on the members for it, and when what it is about is due or ends.
        ``initiative_id``: the initiative of the record it is about, for an item about no project (AC-135)."""
        chosen = InboxKind(kind)
        now = await self._d.clock.now()
        recipients = [member for member in dict.fromkeys(member_ids) if member != exclude]
        stored = (
            await self._d.journal.store_text(
                org_id, "reason", reason, author_member_id=reason_author_member_id, limit=REASON_LIMIT
            )
            if reason and recipients
            else None
        )
        added: list[InboxItem] = []
        for member_id in recipients:
            item = InboxItem.new(
                org_id=org_id,
                member_id=member_id,
                kind=chosen,
                ref_type=ref_type,
                ref_id=ref_id,
                summary=summary[:300],
                project_id=project_id,
                now=now,
                group_key=group_key,
                reason=stored,
                waiting_since=waiting_since,
                ends_at=ends_at,
                initiative_id=initiative_id,
            )
            await self._d.inbox.add(item)
            added.append(item)
        return added

    async def mention(
        self,
        principal: Principal,
        *,
        source_type: str,
        source_id: uuid.UUID,
        text: str,
        project_id: uuid.UUID | None,
        ref: str,
        written: str | None = None,
    ) -> list[MentionTarget]:
        """Resolve ``@handle`` and ``@team-name`` now (R37.4), store the mentions of the source as of this text, and
        notify each mentioned member who may see the project once per source.

        ``text`` is the source's whole text, every section of a note or of an item's description, so a save of one
        section keeps the mentions of the others. ``written`` is the part just saved: only the people it names are
        told; ``None`` when the whole text was written."""
        org_id = principal.org_id
        handles = mention_handles(text)
        members = await self._d.directory.resolve_handles(org_id, handles, None) if handles else {}
        rest = [handle for handle in handles if handle not in members]
        teams = await self._d.directory.resolve_team_names(org_id, rest) if rest else {}
        named: dict[str, MentionTarget] = {}
        for handle in handles:
            if handle in members:
                named[handle] = MentionTarget(member_id=members[handle])
            elif handle in teams:
                named[handle] = MentionTarget(team_id=teams[handle])
        targets = list(named.values())
        await self._d.mentions.replace(org_id, source_type, source_id, targets)
        told = targets if written is None else [named[h] for h in mention_handles(written) if h in named]
        people: list[uuid.UUID] = []
        for target in told:
            if target.member_id is not None:
                people.append(target.member_id)
            elif target.team_id is not None:
                people.extend(await self._d.directory.team_members(org_id, target.team_id))
        ref_type, _, ref_id = ref.partition(":")
        fresh = [
            member
            for member in dict.fromkeys(people)
            if member != principal.member_id
            and not await self._d.inbox.has_open(org_id, member, InboxKind.MENTION, ref_type, ref_id)
        ]
        await self.notify(
            org_id,
            member_ids=await self._visible_to(org_id, fresh, project_id),
            kind=InboxKind.MENTION.value,
            ref_type=ref_type,
            ref_id=ref_id,
            summary=f"You were mentioned in a comment on {ref_id.partition('#')[0]}"
            if source_type == "comment"
            else f"You were mentioned in {ref}",
            project_id=project_id,
        )
        return targets

    # -- the inbox -----------------------------------------------------------------------------------------------

    async def list_inbox(
        self,
        principal: Principal,
        *,
        limit: int | None,
        cursor: str | None,
        done: bool | None = None,
        kind: str | None = None,
        project_id: uuid.UUID | None = None,
    ) -> Page[InboxItemView]:
        require_scope(principal, Scope.READ)
        if principal.member_id is None:
            return Page([], None)
        visible = await self._d.portfolio.visible_projects(principal)
        query = InboxQuery(
            principal.member_id,
            done=done,
            kind=parse_enum(InboxKind, kind, "/kind") if kind else None,
            project_id=project_id,
            visible_projects=visible,
        )
        page = await self._d.inbox.list(principal.org_id, query, PageRequest.of(limit, cursor))
        projects = await self._d.portfolio.projects(
            principal.org_id, {i.project_id for i in page.items if i.project_id}
        )
        marked = {i.initiative_id for i in page.items if i.initiative_id}
        initiatives = await self._d.portfolio.initiative_summaries(principal.org_id, marked) if marked else {}
        people = await self._people(principal.org_id, [i.taken_by_member_id for i in page.items])
        views = [
            InboxItemView(
                item,
                projects[item.project_id].key if item.project_id is not None and item.project_id in projects else None,
                people.get(item.taken_by_member_id) if item.taken_by_member_id else None,
                initiatives.get(item.initiative_id) if item.initiative_id is not None else None,
            )
            for item in page.items
        ]
        return Page(views, page.next_cursor)

    async def _own(self, principal: Principal, item_id: uuid.UUID) -> InboxItem:
        item = await self._d.inbox.get(principal.org_id, item_id)
        if item is None or item.member_id != principal.member_id:
            raise NotFound("inbox item")
        return item

    async def mark_done(self, principal: Principal, item_id: uuid.UUID) -> None:
        require_scope(principal, Scope.INBOX)
        item = await self._own(principal, item_id)
        item.mark_done(await self._d.clock.now())
        await self._d.inbox.save(item)

    async def take(self, principal: Principal, item_id: uuid.UUID, *, for_person: bool = False) -> InboxItemView:
        """A team member takes a team assignment: the other copies close and the work context assigns it through
        the assignment rule (``TeamAssignmentTaken``), which refuses what the rule refuses in this unit. An agent
        takes it for itself, or with ``for_person`` for its person (D151); a person takes it for themself."""
        require_scope(principal, Scope.INBOX)
        item = await self._own(principal, item_id)
        if principal.member_id is None:
            raise NotFound("inbox item")
        await self.require_working(principal, item.project_id)
        if for_person and principal.agent_id is None:
            raise ValidationFailed(
                "A person takes work for themself.", errors=[("/for", "a person takes for themself")]
            )
        now = await self._d.clock.now()
        item.take(principal.member_id, now)
        await self._d.inbox.save(item)
        if item.group_key is not None:
            for other in await self._d.inbox.group(principal.org_id, item.group_key):
                if other.id != item.id:
                    other.taken_elsewhere(principal.member_id, now)
                    await self._d.inbox.save(other)
        agent = principal.agent_id if not for_person else None
        await self._d.bus.publish(
            TeamAssignmentTaken(
                principal.org_id,
                item.ref_type,
                item.ref_id,
                principal.member_id,
                principal.attribution(),
                agent,
                principal,
            )
        )
        people = await self._people(principal.org_id, [principal.member_id])
        projects = await self._d.portfolio.projects(principal.org_id, [item.project_id] if item.project_id else [])
        key = projects[item.project_id].key if item.project_id is not None and item.project_id in projects else None
        return InboxItemView(item, key, people.get(principal.member_id))

    async def close_ref(
        self, org_id: uuid.UUID, *, ref_type: str, ref_id: str, taken_by_member_id: uuid.UUID | None = None
    ) -> int:
        """Every open item pointing at one record ends (a handoff left pending); with ``taken_by_member_id`` each copy
        says who took it (R35.9). Answers how many closed."""
        now = await self._d.clock.now()
        closed = 0
        for item in await self._d.inbox.open_for_ref(org_id, ref_type, ref_id):
            if taken_by_member_id is not None:
                item.taken_elsewhere(taken_by_member_id, now)
            else:
                item.mark_done(now)
            await self._d.inbox.save(item)
            closed += 1
        return closed

    async def open_notice_holders(
        self, org_id: uuid.UUID, *, ref_type: str, ref_id: str, summary: str
    ) -> frozenset[uuid.UUID]:
        """The members with an open notice about one record that says ``summary``, as ``notify`` stored it: another
        notice about the record, or one the member marked done, does not count."""
        stored = summary[:SUMMARY_LIMIT]
        return frozenset(
            item.member_id
            for item in await self._d.inbox.open_for_ref(org_id, ref_type, ref_id)
            if item.kind is InboxKind.NOTICE and item.summary == stored
        )

    async def lock_renewed(self, org_id: uuid.UUID, holder_member_id: uuid.UUID, claim_id: uuid.UUID) -> int:
        """A renewed lock ends later than its holder's open warnings say: each closes, so the inbox never shows an end
        that no longer holds; the next warning comes an hour before the new end. Answers how many closed."""
        now = await self._d.clock.now()
        closed = 0
        for item in await self._d.inbox.open_lock_warnings(org_id, holder_member_id, claim_id):
            item.mark_done(now)
            await self._d.inbox.save(item)
            closed += 1
        return closed

    async def open_count(self, principal: Principal) -> int:
        if principal.member_id is None:
            return 0
        return await self._d.inbox.open_count(principal.org_id, principal.member_id)

    # -- requests ------------------------------------------------------------------------------------------------

    async def create_request(
        self,
        principal: Principal,
        *,
        kind: str,
        text: str,
        to_member_id: uuid.UUID | None = None,
        to_team_id: uuid.UUID | None = None,
        to_agent_id: uuid.UUID | None = None,
        project_id: uuid.UUID | None = None,
        subject: str | None = None,
        due_hours: int | None = None,
        session_id: uuid.UUID | None = None,
    ) -> RequestView:
        require_scope(principal, Scope.INBOX)
        if principal.member_id is None:
            raise Forbidden("A member or an agent on its member's behalf sends a request.")
        org_id = principal.org_id
        await self.require_working(principal, project_id)
        to = Addressee(member_id=to_member_id, team_id=to_team_id, agent_id=to_agent_id)
        if to.member_id is not None and to.member_id not in await self._d.directory.members(org_id, [to.member_id]):
            raise NotFound("member")
        if to.team_id is not None and to.team_id not in await self._d.directory.team_names(org_id, [to.team_id]):
            raise NotFound("team")
        recipients = await self._addressee_members(org_id, to)
        hours = due_hours or int(
            (await self._d.portfolio.effective_policy(org_id, project_id)).values["request_due_hours"]
        )
        now = await self._d.clock.now()
        body = await self._d.journal.store_text(
            org_id, "text", text, author_member_id=principal.member_id, limit=TEXT_LIMIT
        )
        request, events = Request.send(
            id=uuid7(),
            org_id=org_id,
            kind=parse_enum(RequestKind, kind, "/kind"),
            project_id=project_id,
            subject_ref=subject,
            sender=replace(principal.attribution(), session_id=session_id or principal.session_id),
            to=to,
            text=body,
            due_at=now + dt.timedelta(hours=hours),
            now=now,
        )
        await self._d.requests.add(request)
        await self.record_request(request, events, principal.attribution())
        summary = await self._request_summary(principal, request.kind, subject)
        await self.notify(
            org_id,
            member_ids=recipients,
            kind=_INBOX_KIND[request.kind].value,
            ref_type="request",
            ref_id=_request_ref(request.id),
            summary=summary,
            project_id=project_id,
            group_key=f"request:{request.id}" if to.team_id is not None else None,
            exclude=principal.member_id,
            waiting_since=request.waiting_since,
            ends_at=request.due_at,
        )
        return await self.request_view(request)

    async def _request_summary(self, principal: Principal, kind: RequestKind, subject: str | None) -> str:
        """baton's own words for a request (``InboxItem.summary``): its sender's name and what they ask, with the
        subject as the context that holds it names it, each in a fixed slot. The subject is the sender's own text,
        so it never reaches the summary: one its context cannot name, or that lies in a project the sender may not
        see, reads as a generic noun."""
        org_id = principal.org_id
        sender = principal.member_id
        found = (await self._d.directory.members(org_id, [sender])).get(sender) if sender is not None else None
        name = sanitize_inline(found.display_name) if found is not None else "Someone"
        named = await self._d.subjects.words(org_id, subject) if subject and self._d.subjects is not None else None
        if (
            named is not None
            and named.project_id is not None
            and named.project_id not in await self._d.portfolio.visible_projects(principal)
        ):
            named = None
        noun = sanitize_inline(named.words) if named is not None else None
        if noun is None and subject:
            noun = _SUBJECT_NOUNS.get(subject.partition(":")[0])
        about, alone = _ASKS[kind]
        return f"{name} {about.format(noun) if noun else alone}"

    def history(self) -> RequestHistory:
        """The history read behind ``as_of``; 422 while it is not bound."""
        if self._d.history is None:
            raise ValidationFailed(
                "as_of is not answered for requests yet; read the present.", errors=[("/query/as_of", "not kept")]
            )
        return self._d.history

    async def require_working(self, principal: Principal, project_id: uuid.UUID | None) -> None:
        """A request about a project, or a team's work in it, is sent, answered or taken only by someone who may work
        there: a viewer, and their agents, get 403 (ADR 0048). Nothing to check without a project."""
        if project_id is not None:
            await self._d.portfolio.require_project(principal, project_id, ProjectRole.CONTRIBUTOR)

    async def readable(self, principal: Principal, request_id: uuid.UUID) -> Request:
        request = await self._d.requests.get(principal.org_id, request_id)
        if request is None or principal.member_id is None:
            raise NotFound("request")
        mine = request.from_member_id == principal.member_id or request.to.member_id == principal.member_id
        if not mine and request.to.team_id is not None:
            mine = await self._in_team(principal, request)
        if not mine and request.to.agent_id is not None:
            mine = request.to.agent_id in await self._d.directory.agents_of(principal.org_id, principal.member_id)
        if not mine:
            raise NotFound("request")
        return request

    async def request(self, principal: Principal, request_id: uuid.UUID, *, moment: AsOf | None = None) -> RequestView:
        """``getRequest`` now, or as of ``moment``: who may read it is decided at the present (404 otherwise), and
        404 ``did_not_exist_as_of`` answers only them (ADR 0036)."""
        require_scope(principal, Scope.READ)
        current = await self.readable(principal, request_id)
        if moment is None:
            return await self.request_view(current)
        past = await self.history().get(principal.org_id, request_id, moment=moment)
        if past is None:
            raise NotFound.did_not_exist("request", moment.committed_at)
        return await self.request_view(past)

    async def list_requests(
        self,
        principal: Principal,
        *,
        limit: int | None,
        cursor: str | None,
        direction: str | None = None,
        state: str | None = None,
        project_id: uuid.UUID | None = None,
        moment: AsOf | None = None,
    ) -> Page[RequestView]:
        """``listRequests``: what the caller sent or received, now or as of ``moment``."""
        require_scope(principal, Scope.READ)
        if principal.member_id is None:
            return Page([], None)
        teams = frozenset(await self._d.directory.teams_of(principal.org_id, principal.member_id))
        agents = frozenset(await self._d.directory.agents_of(principal.org_id, principal.member_id))
        query = RequestQuery(
            principal.member_id,
            direction=parse_enum(Direction, direction, "/direction") if direction else None,
            team_ids=teams,
            agent_ids=agents,
            state=parse_enum(RequestState, state, "/state") if state else None,
            project_id=project_id,
        )
        request = PageRequest.of(limit, cursor)
        page = (
            await self._d.requests.list(principal.org_id, query, request)
            if moment is None
            else await self.history().list(principal.org_id, query, request, moment=moment)
        )
        return Page([await self.request_view(found) for found in page.items], page.next_cursor)

    async def close_copies(self, request: Request, now: dt.datetime) -> None:
        for copy_ in await self._d.inbox.open_for_ref(request.org_id, "request", _request_ref(request.id)):
            copy_.mark_done(now)
            await self._d.inbox.save(copy_)

    async def tell_sender(self, request: Request, what: str) -> None:
        await self.notify(
            request.org_id,
            member_ids=[request.from_member_id],
            kind=InboxKind.NOTICE.value,
            ref_type="request",
            ref_id=_request_ref(request.id),
            summary=f"Your {request.kind.value} request was {what}",
            project_id=request.project_id,
        )

    async def answer_request(self, principal: Principal, request_id: uuid.UUID, *, text: str) -> RequestView:
        require_scope(principal, Scope.INBOX)
        request = await self.readable(principal, request_id)
        await self.require_working(principal, request.project_id)
        answer = await self._d.journal.store_text(
            principal.org_id, "answer", text, author_member_id=principal.member_id, limit=TEXT_LIMIT
        )
        stored = request.version
        now = await self._d.clock.now()
        events = request.answer(
            answer,
            by=principal.attribution(),
            in_team=await self._in_team(principal, request),
            as_person=channel_of(principal) is not Channel.AGENT,
            now=now,
        )
        await self._d.requests.save(request, based_on=stored)
        await self.record_request(request, events, principal.attribution())
        await self.close_copies(request, now)
        await self.tell_sender(request, "answered")
        return await self.request_view(request)

    async def decline_request(self, principal: Principal, request_id: uuid.UUID, *, reason: str) -> RequestView:
        require_scope(principal, Scope.INBOX)
        request = await self.readable(principal, request_id)
        why = await self._d.journal.store_text(
            principal.org_id, "reason", reason, author_member_id=principal.member_id, limit=REASON_LIMIT
        )
        stored = request.version
        now = await self._d.clock.now()
        events = request.decline(
            why,
            by=principal.attribution(),
            in_team=await self._in_team(principal, request),
            as_person=channel_of(principal) is not Channel.AGENT,
            now=now,
        )
        await self._d.requests.save(request, based_on=stored)
        await self.record_request(request, events, principal.attribution())
        await self.close_copies(request, now)
        await self.tell_sender(request, "declined")
        return await self.request_view(request)

    async def withdraw_request(self, principal: Principal, request_id: uuid.UUID) -> RequestView:
        require_scope(principal, Scope.INBOX)
        request = await self.readable(principal, request_id)
        stored = request.version
        events = request.withdraw(by_member_id=principal.member_id)
        await self._d.requests.save(request, based_on=stored)
        await self.record_request(request, events, principal.attribution())
        await self.close_copies(request, await self._d.clock.now())
        return await self.request_view(request)

    async def expire_due(self, org_id: uuid.UUID) -> int:
        """The sweeper's job: open requests past their due time expire, and their senders hear of it."""
        now = await self._d.clock.now()
        expired = 0
        for request in await self._d.requests.due(org_id, now, SWEEP_BATCH):
            stored = request.version
            events = request.expire(now)
            if not events:
                continue
            await self._d.requests.save(request, based_on=stored)
            await self.record_request(request, events, Attribution.system(org_id))
            await self.close_copies(request, now)
            await self.tell_sender(request, "not answered in time")
            expired += 1
        return expired
