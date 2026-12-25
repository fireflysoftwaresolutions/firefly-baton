"""Handoff use cases (R35, UC-8): propose, acknowledge, accept, decline, withdraw, dismiss, read, and the expiry and
reminders of pending handoffs.

Everything runs in the unit of work the caller opened (a CQRS handler's ``@transactional``, or the job's). Claims
change only in coordination, through ``CoordinationApi`` (claims.md P10): a proposal carries the sender's claims (and
the sender's lock on each carried work item), an accept transfers or parks them, a decline, withdrawal or expiry
returns them to the sender's live session or ends them. The handoff row is locked after the claims' scope locks,
never before (the lock order of data-model.md). Each transition appends its journal entry with the caller's
attribution (the system's for the timers), tells the people concerned through the inbox, and an accept publishes
``HandoffAccepted`` so work and execution move the carried items and runs in the same transaction.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field

from pyfly.container import service

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.coordination.application.api import Acceptance, ClaimState, CoordinationApi, HeldToken
from baton_server.handoffs.application.ports import (
    HandoffHistory,
    HandoffQuery,
    HandoffRepository,
    Inbox,
    Items,
    People,
    Projects,
    SessionFacts,
    Sessions,
)
from baton_server.handoffs.domain.events import HandoffAccepted
from baton_server.handoffs.domain.handoffs import (
    CONTEXT_LIMIT,
    REASON_MAX,
    Evidence,
    Handoff,
    HandoffState,
    Receiver,
    ReceiverKind,
    SenderKind,
    validate_context,
    validate_reason,
    window_of,
)
from baton_server.identity.application.api import HistoryOperation
from baton_server.journal.application.api import AsOf, Journal
from baton_server.shared.kernel.assignment import DIRECT_HOST, PERSON_NOT_AGENT
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, EntryDraft, TextField
from baton_server.shared.kernel.facts import FactPublisher
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, Scope, Surface
from baton_server.shared.kernel.references import References
from baton_server.shared.kernel.text import NAME_LIMIT, sanitize_inline

HANDOFF = "handoff"
NOTICE = "notice"
VIEWER = "viewer"
"""The team role that only reads: it receives none of the team's handoffs (ADR 0048)."""
SWEEP_BATCH = 500
NOTICE_LIMIT = 300
"""The characters of a summary the inbox keeps (``InboxItem`` summaries are 1 to 300 characters)."""
NAMED_RESOURCES = 5
"""A revocation notice names the first 5 resources, then counts the rest (ADR 0052 decision 2)."""
SHORTEST_NAME = 16
"""A resource name is never cut below 16 characters: past that, the notice names fewer and counts more."""


@dataclass(frozen=True, slots=True)
class ReceiverSpec:
    """``HandoffCreate.receiver`` as ids."""

    kind: ReceiverKind
    member_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    agent_id: uuid.UUID | None = None
    team_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class HandoffSpec:
    """``HandoffCreate`` as ids: carried claims with the tokens the sender holds, items by their human ids, runs,
    the context sections written."""

    receiver: ReceiverSpec
    context: Mapping[str, str]
    project_id: uuid.UUID | None = None
    claims: tuple[HeldToken, ...] = ()
    item_human_ids: tuple[str, ...] = ()
    run_ids: tuple[uuid.UUID, ...] = ()
    evidence: tuple[Evidence, ...] = ()
    window_hours: int | None = None
    session_id: uuid.UUID | None = None
    accept_now: bool = False


@dataclass(frozen=True, slots=True)
class HandoffFilter:
    """listHandoffs' query: ``direction`` is ``sent``, ``received`` or None for both."""

    project_id: uuid.UUID | None = None
    direction: str | None = None
    state: HandoffState | None = None
    pending: bool | None = None
    page: PageRequest = field(default_factory=PageRequest)


def require_scope(principal: Principal, scope: Scope) -> None:
    if not principal.has_scope(scope):
        raise Forbidden(f"The {scope.value} scope is required.", slug=ProblemType.INSUFFICIENT_SCOPE)


def _member(principal: Principal) -> uuid.UUID:
    if principal.member_id is None:
        raise Forbidden("Handoffs are sent and received by members, or on a member's behalf.")
    return principal.member_id


def _sending_session_id(principal: Principal, session: SessionFacts | None) -> uuid.UUID | None:
    """The session a handoff names as its sender (R35.1): the sending session, else the token's. The person in the
    console sends it herself (D636, D654): her principal names the session behind her sign-in, which works in no
    project and sends nothing, so a handoff from it is the member's and names no session."""
    chosen = session.id if session is not None else principal.session_id
    if principal.console_session_id is not None and chosen == principal.session_id:
        return None
    return chosen


def _reads_others_history(principal: Principal) -> bool:
    """Only the console reads another member's history (D135); agent-held tokens never do."""
    return principal.surface is Surface.CONSOLE and principal.org_role in (OrgRole.ADMIN, OrgRole.AUDITOR)


def _ref(handoff_id: uuid.UUID) -> str:
    return encode("hof", handoff_id)


@service
class HandoffService:
    def __init__(
        self,
        handoffs: HandoffRepository,
        coordination: CoordinationApi,
        people: People,
        sessions: Sessions,
        items: Items,
        projects: Projects,
        inbox: Inbox,
        journal: Journal,
        facts: FactPublisher,
        references: References,
        clock: DatabaseClock,
        history: HandoffHistory | None = None,
    ) -> None:
        self._history = history
        self._handoffs = handoffs
        self._coordination = coordination
        self._people = people
        self._sessions = sessions
        self._items = items
        self._projects = projects
        self._inbox = inbox
        self._journal = journal
        self._facts = facts
        self._references = references
        self._clock = clock

    # -- shared steps --------------------------------------------------------------------------------------------

    async def _record(self, handoff: Handoff, entry: EntryDraft, attribution: Attribution) -> None:
        project = handoff.project_id
        chain = ChainRef.project(project) if project is not None else ChainRef.organization(handoff.org_id)
        await self._journal.record(handoff.org_id, chain, [entry], attribution, project_id=project)

    async def _teams(self, principal: Principal) -> frozenset[uuid.UUID]:
        """The teams whose handoffs the caller receives: where they lead or are a member, never where they only view
        (ADR 0048)."""
        if principal.member_id is None:
            return frozenset()
        roles = await self._people.teams_of(principal.org_id, principal.member_id)
        return frozenset(team for team, role in roles.items() if role != VIEWER)

    async def _visible_project(self, principal: Principal, project_id: uuid.UUID) -> bool:
        return principal.can_see_project(project_id) and project_id in await self._projects.visible_projects(principal)

    async def _found(self, principal: Principal, handoff_id: uuid.UUID, moment: AsOf | None = None) -> Handoff:
        """The handoff now, or as of ``moment`` (404 ``did_not_exist_as_of`` when it did not exist then but the
        caller may see it now)."""
        if moment is None:
            handoff = await self._handoffs.get(principal.org_id, handoff_id)
        else:
            handoff = await self._require_history().get(principal.org_id, handoff_id, moment=moment)
        if (
            handoff is not None
            and handoff.project_id is not None
            and not await self._visible_project(principal, handoff.project_id)
        ):
            raise NotFound("handoff")
        if handoff is None:
            current = await self._handoffs.get(principal.org_id, handoff_id) if moment is not None else None
            if moment is not None and current is not None and await self._may_see_now(principal, current):
                raise NotFound.did_not_exist("handoff", moment.committed_at)
            raise NotFound("handoff")
        return handoff

    async def _may_see_now(self, principal: Principal, handoff: Handoff) -> bool:
        """A party of the handoff who may still see its project: the only reader its ``did_not_exist_as_of`` hint
        reaches (ADR 0036 rule 5)."""
        if handoff.project_id is not None and not await self._visible_project(principal, handoff.project_id):
            return False
        return await self._party(principal, handoff)

    def _require_history(self) -> HandoffHistory:
        if self._history is None:
            raise ValidationFailed(
                "as_of is not answered for handoffs yet; read the present.", errors=[("/query/as_of", "not supported")]
            )
        return self._history

    async def _party(self, principal: Principal, handoff: Handoff) -> bool:
        """Its sender, its receiver (a member of a receiving team) and the member who decided it."""
        member = principal.member_id
        if member is None:
            return False
        if handoff.is_sender(member) or handoff.decided_by_member_id == member:
            return True
        return handoff.is_receiver(member, team_ids=await self._teams(principal))

    async def _readable(
        self,
        principal: Principal,
        handoff_id: uuid.UUID,
        *,
        reason_header: str | None = None,
        moment: AsOf | None = None,
    ) -> Handoff:
        """The parties read a handoff (ADR 0029, "Visibility"). Another member's handoff is read only from the
        console, by an admin or an auditor, with a reason that is journaled as a history read (D135, D51); a token
        an agent holds reads only its own member's handoffs. Anyone else, and any handoff of a project the caller
        may not see, finds it unknown (404, R1.5)."""
        handoff = await self._found(principal, handoff_id, moment)
        if await self._party(principal, handoff):
            return handoff
        subject = handoff.sender.member_id
        if subject is not None and _reads_others_history(principal):
            await self._people.permit_history_read(
                principal,
                subject_member_id=subject,
                operation=HistoryOperation.GET_HANDOFF,
                filters=["handoff"],
                reason_header=reason_header,
            )
            return handoff
        raise NotFound("handoff")

    async def _managed(self, principal: Principal, handoff_id: uuid.UUID) -> Handoff:
        """A handoff the caller acts on: a party's, or any for an admin in the console (the action itself is
        journaled with the admin's attribution); a token an agent holds acts only on its own member's handoffs."""
        handoff = await self._found(principal, handoff_id)
        if await self._party(principal, handoff) or (principal.is_admin() and principal.surface is Surface.CONSOLE):
            return handoff
        raise NotFound("handoff")

    async def _receiving(self, principal: Principal, handoff_id: uuid.UUID, what: str) -> tuple[Handoff, uuid.UUID]:
        member = _member(principal)
        handoff = await self._managed(principal, handoff_id)
        if not handoff.is_receiver(member, team_ids=await self._teams(principal)):
            raise Forbidden(f"Only the receiver {what} a handoff.")
        return handoff, member

    async def _receivers(self, handoff: Handoff) -> list[uuid.UUID]:
        if handoff.receiver.team_id is not None:
            return await self._people.team_members(handoff.org_id, handoff.receiver.team_id, working=True)
        return [handoff.receiver.member_id] if handoff.receiver.member_id is not None else []

    async def _already_accepted(self, handoff: Handoff) -> Conflict:
        """409 ``already-accepted`` naming the member who took it as the problem's ``holder`` (AC-29)."""
        book = await self._references.book(
            handoff.org_id, members=[handoff.decided_by_member_id] if handoff.decided_by_member_id else []
        )
        holder = {"member": book.member(handoff.decided_by_member_id), "your_other_session": False}
        return Conflict(
            ProblemType.ALREADY_ACCEPTED, "Another member already accepted the handoff.", extensions={"holder": holder}
        )

    async def _require(self, handoff: Handoff, event: str) -> None:
        """Refuse an answer to a handoff that is no longer pending, before and again after its row lock."""
        if handoff.state.pending:
            return
        if handoff.state is HandoffState.ACCEPTED and event == "accept":
            raise await self._already_accepted(handoff)
        allowed = ("dismiss",) if handoff.state is HandoffState.ACCEPTED else ()
        raise TransitionNotAllowed("handoff", handoff.state.value, event, allowed)

    async def _locked(self, handoff: Handoff, event: str) -> Handoff:
        locked = await self._handoffs.lock(handoff.org_id, handoff.id)
        if locked is None:
            raise NotFound("handoff")
        await self._require(locked, event)
        return locked

    async def _return_claims(
        self, handoff: Handoff, *, expired: bool, attribution: Attribution
    ) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
        """R35.7 through coordination: the carried claims that went back to the sender, and the ones that ended."""
        if not handoff.claim_ids:
            return [], []
        successors = await self._coordination.return_to_sender(
            handoff.org_id, handoff.claim_ids, handoff.id, expired=expired, attribution=attribution
        )
        back = {s.predecessor_claim_id for s in successors if s.predecessor_claim_id is not None}
        for claim_id in handoff.claim_ids:
            if claim_id not in back:  # the sweeper may have given it back at the window end already (R35.7)
                claim = await self._coordination.claim(handoff.org_id, claim_id)
                if claim.state is ClaimState.TRANSFERRED and claim.ended_reason == "returned":
                    back.add(claim_id)
        returned = sorted(back)
        released = [claim_id for claim_id in handoff.claim_ids if claim_id not in back]
        return returned, released

    async def _tell(
        self,
        handoff: Handoff,
        members: Collection[uuid.UUID],
        summary: str,
        *,
        exclude: uuid.UUID | None = None,
        group_key: str | None = None,
    ) -> None:
        if members:
            await self._inbox.notify(
                handoff.org_id,
                member_ids=members,
                kind=NOTICE,
                ref_type=HANDOFF,
                ref_id=_ref(handoff.id),
                summary=summary,
                project_id=handoff.project_id,
                exclude=exclude,
                group_key=group_key,
            )

    # -- propose -------------------------------------------------------------------------------------------------

    async def propose(self, principal: Principal, spec: HandoffSpec) -> Handoff:
        """UC-8 steps 1 to 4 (P10 carry): the carried claims' scopes are locked before any row is written (the park
        key first when it is accepted at once), then the handoff row (the carried claims reference it), the claims
        follow its window, the proposal is journaled and the receivers are told."""
        require_scope(principal, Scope.HANDOFFS)
        member = _member(principal)
        org_id = principal.org_id
        session = await self._sending_session(principal, spec.session_id)
        project_id = spec.project_id or (session.project_id if session is not None else None)
        project_id = await self._project_of_claims(principal, spec.claims, project_id)
        if project_id is not None and not await self._visible_project(principal, project_id):
            raise NotFound("project")
        receiver = await self._receiver(principal, spec.receiver, session.id if session is not None else None)
        if spec.accept_now and (receiver.kind is ReceiverKind.TEAM or receiver.member_id != member):
            raise ValidationFailed(
                "accept_now is for a handoff between sessions of the same member.",
                errors=[("/accept_now", "the receiver is another member")],
            )
        items = await self._carried_items(org_id, spec.item_human_ids, project_id)
        runs = await self._carried_runs(principal, spec.run_ids)
        locks = await self._coordination.item_locks(org_id, list(items))
        own_locks = [lock.claim_id for lock in locks.values() if lock.holder_member_id == member]
        claim_ids = tuple(dict.fromkeys([*(held.claim_id for held in spec.claims), *own_locks]))
        window = window_of(spec.window_hours or await self._projects.window_hours(org_id, project_id))
        if claim_ids:
            # The handoff row names the sending session: a session end or a revocation holds these scopes and then
            # locks that session's row, so the scopes come before the row is inserted (locks.py's order).
            park = (member, project_id) if spec.accept_now and project_id is not None else None
            await self._coordination.lock_scopes_of_claims(org_id, claim_ids, park=park)
        context = await self._store_context(principal, spec.context)
        now = await self._clock.now()
        sender = principal.attribution()
        sending_session_id = _sending_session_id(principal, session)
        if sender.session_id != sending_session_id:
            sender = Attribution(
                org_id=org_id,
                trust=sender.trust,
                member_id=member,
                agent_id=sender.agent_id,
                device_id=sender.device_id,
                device_label=sender.device_label,
                session_id=sending_session_id,
                service_account_id=sender.service_account_id,
                on_behalf_of=sender.on_behalf_of,
            )
        handoff, entry = Handoff.propose(
            id=uuid7(),
            org_id=org_id,
            project_id=project_id,
            sender_kind=SenderKind.SESSION if sender.session_id is not None else SenderKind.MEMBER,
            sender=sender,
            receiver=receiver,
            context=context,
            evidence=spec.evidence,
            claim_ids=claim_ids,
            item_ids=list(items),
            run_ids=runs,
            now=now,
            window=window,
        )
        await self._handoffs.add(handoff)
        if claim_ids:
            await self._coordination.carry(principal, claim_ids, handoff.id, handoff.expires_at)
        await self._record(handoff, entry, principal.attribution())
        receivers = await self._receivers(handoff)
        await self._inbox.notify(
            org_id,
            member_ids=receivers,
            kind=HANDOFF,
            ref_type=HANDOFF,
            ref_id=_ref(handoff.id),
            summary="A handoff waits for you: open it to accept or decline.",
            project_id=project_id,
            group_key=f"handoff:{handoff.id}" if receiver.kind is ReceiverKind.TEAM else None,
            exclude=member if receiver.kind is ReceiverKind.TEAM else None,
            ends_at=handoff.expires_at,
        )
        if spec.accept_now:
            return await self.accept(principal, handoff.id, receiver.session_id)
        return handoff

    async def _sending_session(self, principal: Principal, named: uuid.UUID | None) -> SessionFacts | None:
        """The session the handoff is sent from: the token's, or one of the caller's own sessions it names (C-BE-12)."""
        chosen = named or principal.session_id
        if chosen is None:
            return None
        found = await self._sessions.own(principal, chosen)
        if found is None:
            if named is not None:
                raise NotFound("session")
            return None
        return found

    async def _project_of_claims(
        self, principal: Principal, held: Sequence[HeldToken], project_id: uuid.UUID | None
    ) -> uuid.UUID | None:
        """A handoff that carries claims belongs to their project (the accept's park key and targets need it): the
        project named, or the one every carried claim is in. Every named claim is checked for reach first: one the
        sender does not reach answers 404 as an id that names no claim, before its token or its project can tell
        that it exists (D699). Each claim is presented with the token its holder holds (R4.8); the carry then
        checks, inside the scope lock, that the sender still holds it live."""
        if not held:
            return project_id
        claims = [await self._coordination.reached_claim(principal, token.claim_id) for token in held]
        for token, claim in zip(held, claims, strict=True):
            if claim.fencing_token != token.fencing_token:
                raise Conflict(
                    ProblemType.CLAIM_NO_LONGER_HELD,
                    "The fencing token is not the claim's current one.",
                    extensions={"claim_state": claim.state.value},
                )
        projects = [claim.project_id for claim in claims]
        chosen = project_id if project_id is not None else projects[0]
        for index, found in enumerate(projects):
            if found is None or found != chosen:
                raise ValidationFailed(
                    "A handoff carries claims of one project, its own.",
                    errors=[(f"/claims/{index}", "another project")],
                )
        return chosen

    async def _receiver(self, principal: Principal, spec: ReceiverSpec, sending_session: uuid.UUID | None) -> Receiver:
        org_id = principal.org_id
        if spec.kind is ReceiverKind.NEXT_SESSION:
            return Receiver(ReceiverKind.NEXT_SESSION, member_id=principal.member_id)
        if spec.kind is ReceiverKind.SESSION:
            if spec.session_id is None:
                raise ValidationFailed(
                    "A session receiver names its session.", errors=[("/receiver/session", "required")]
                )
            if spec.session_id == sending_session:
                raise ValidationFailed(
                    "A handoff goes to another session.", errors=[("/receiver/session", "the sending session")]
                )
            found = (await self._sessions.visible(principal, [spec.session_id])).get(spec.session_id)
            if found is None or found.member_id is None:
                raise NotFound("session")
            return Receiver(ReceiverKind.SESSION, member_id=found.member_id, session_id=spec.session_id)
        if spec.kind is ReceiverKind.MEMBER:
            if spec.member_id is None:
                raise ValidationFailed("A member receiver names its member.", errors=[("/receiver/member", "required")])
            if spec.member_id not in await self._people.members(org_id, [spec.member_id]):
                raise NotFound("member")
            return Receiver(ReceiverKind.MEMBER, member_id=spec.member_id)
        if spec.kind is ReceiverKind.AGENT:
            if spec.agent_id is None:
                raise ValidationFailed("An agent receiver names its agent.", errors=[("/receiver/agent", "required")])
            agent = (await self._people.agents(org_id, [spec.agent_id])).get(spec.agent_id)
            if agent is None or agent.member_id is None:
                raise NotFound("agent")
            if agent.host_kind == DIRECT_HOST:
                # the person's direct record is the person herself: as for the role writes, name the member (D729)
                raise ValidationFailed(PERSON_NOT_AGENT, errors=[("/receiver/agent", "the person, not an agent")])
            return Receiver(ReceiverKind.AGENT, member_id=agent.member_id, agent_id=spec.agent_id)
        if spec.team_id is None:
            raise ValidationFailed("A team receiver names its team.", errors=[("/receiver/team", "required")])
        if spec.team_id not in await self._people.team_names(org_id, [spec.team_id]):
            raise NotFound("team")
        return Receiver(ReceiverKind.TEAM, team_id=spec.team_id)

    async def _carried_items(
        self, org_id: uuid.UUID, human_ids: Sequence[str], project_id: uuid.UUID | None
    ) -> dict[uuid.UUID, str]:
        if not human_ids:
            return {}
        found = await self._items.by_human_id(org_id, human_ids)
        carried: dict[uuid.UUID, str] = {}
        for index, human_id in enumerate(human_ids):
            item = found.get(human_id)
            if item is None:
                raise NotFound("item")
            if project_id is not None and item.project_id not in (None, project_id):
                raise ValidationFailed(
                    "A handoff carries items of its own project only.", errors=[(f"/items/{index}", "another project")]
                )
            carried[item.id] = item.human_id
        return carried

    async def _carried_runs(self, principal: Principal, run_ids: Sequence[uuid.UUID]) -> list[uuid.UUID]:
        if not run_ids:
            return []
        found = await self._sessions.runs(principal, run_ids)
        for run_id in run_ids:
            run = found.get(run_id)
            if run is None:
                raise NotFound("run")
            if run.owner_member_id != principal.member_id:
                raise Forbidden("Only the owner of a run hands it off.")
        return list(dict.fromkeys(run_ids))

    async def _store_context(self, principal: Principal, sections: Mapping[str, str]) -> dict[str, TextField]:
        written = {name: text for name, text in sections.items() if text.strip()}
        validate_context(written)
        return {
            name: await self._journal.store_text(
                principal.org_id, name, text, author_member_id=principal.member_id, limit=CONTEXT_LIMIT
            )
            for name, text in written.items()
        }

    # -- the receiver's answers ----------------------------------------------------------------------------------

    async def hand_over_removed(
        self,
        org_id: uuid.UUID,
        *,
        member_id: uuid.UUID,
        receiver_id: uuid.UUID,
        handoff_id: uuid.UUID,
        project_ids: Collection[uuid.UUID] | None,
        end_sessions: bool,
        receiver_field: str = "/work_to",
        reason_given: bool = True,
    ) -> Handoff:
        """The one handoff of the open work of a member who can no longer work in some projects (R59.4, D146,
        D201, UC-22): removed from a team, deactivated, made a team viewer, or whose grant was revoked or lowered to
        viewer; in that change's unit, under the id it journaled, accepted at once for ``receiver_id``.
        ``project_ids`` are the projects the change concerns (a project where the member keeps the right to work
        through another team or a grant keeps their work; a viewer's role keeps none) or None for a deactivation
        (every project). It carries the member's live claims and item locks (moved by coordination with reason
        ``member_removed``, parked for the receiver without an eligible session), their open items and their
        running and blocked runs (moved by work and execution on ``HandoffAccepted``); the steps they hold in other
        people's runs go to the receiver through the assignment rule and their open take requests there are
        withdrawn (D190), as are their waiting claim requests. The receiver may work in every project of the claims
        and items (``receiver_field`` names the request field that chose them). A deactivated member's sessions end
        afterwards (``end_sessions``), because a session end releases the claims it still holds. Work never moves
        without a reason: when the change gave none (``reason_given``) and anything moved, 422 ``reason-required``
        rolls the change back. The receiver hears of it when it carries anything."""
        moving: list[uuid.UUID] | None = None
        if project_ids is not None:
            kept = await self._projects.works_in(org_id, member_id)
            moving = sorted(project for project in dict.fromkeys(project_ids) if project not in kept)
        claim_ids = await self._coordination.member_claim_ids(org_id, member_id, moving)
        items = await self._items.responsible_items(org_id, member_id, moving)
        runs = await self._sessions.live_runs_of(org_id, member_id, moving)
        await self._receiver_may_take(org_id, receiver_id, claim_ids, items, receiver_field)
        project_id = moving[0] if moving is not None and len(moving) == 1 else None
        now = await self._clock.now()
        window = window_of(await self._projects.window_hours(org_id, project_id))
        attribution = Attribution.system(org_id)
        sender = Attribution(org_id=org_id, trust=TrustLevel.SYSTEM, member_id=member_id)
        handoff, proposed = Handoff.propose(
            id=handoff_id,
            org_id=org_id,
            project_id=project_id,
            sender_kind=SenderKind.MEMBER,
            sender=sender,
            receiver=Receiver(ReceiverKind.MEMBER, member_id=receiver_id),
            context={},
            evidence=(),
            claim_ids=claim_ids,
            item_ids=items,
            run_ids=runs,
            now=now,
            window=window,
        )
        await self._handoffs.add(handoff)
        handover = await self._coordination.hand_over_member(
            org_id,
            member_id,
            receiver_id,
            handoff_id,
            project_ids=moving,
            expires_at=handoff.expires_at,
            attribution=attribution,
        )
        parked = {claim.id for claim in handover.parked}
        # The claims the handover carried under the scope locks, not the ids read before them: the stored handoff
        # and its proposed entry both name those.
        handoff.claim_ids = tuple(
            sorted(claim.predecessor_claim_id for claim in handover.claims if claim.predecessor_claim_id is not None)
        )
        await self._record(
            handoff, proposed.with_payload(claims=list(handoff.claim_ids), after=handoff.verified()), attribution
        )
        accepted = handoff.accept(
            by_member_id=receiver_id,
            now=now,
            session_id=handover.accepting_session_id,
            new_claims=[claim.id for claim in handover.claims if claim.id not in parked],
            parked_claims=sorted(parked),
            parked_until=handover.parked_until,
        )
        await self._handoffs.save(handoff, based_on=handoff.version - 1)
        await self._record(handoff, accepted, attribution)
        await self._facts.publish(
            HandoffAccepted(
                org_id=org_id,
                handoff_id=handoff.id,
                project_id=project_id,
                from_member_id=member_id,
                to_member_id=receiver_id,
                session_id=handover.accepting_session_id,
                item_ids=handoff.item_ids,
                run_ids=handoff.run_ids,
                attribution=attribution,
                principal=None,  # baton's handover of a removed member's work: no call accepts it
                by_baton=True,
            )
        )
        steps = await self._sessions.hand_over_steps(
            org_id,
            member_id=member_id,
            receiver_id=receiver_id,
            project_ids=moving,
            attribution=attribution,
            handoff_id=handoff.id,
        )
        withdrawn = await self._inbox.withdraw_takes_of(org_id, member_id, moving)
        if not reason_given and (handoff.claim_ids or handoff.item_ids or handoff.run_ids or steps or withdrawn):
            raise ValidationFailed(
                "Say why: this change moves the member's open work.",
                errors=[("/reason", "required when work moves")],
                slug=ProblemType.REASON_REQUIRED,
            )
        if end_sessions:
            await self._sessions.end_member_sessions(org_id, member_id)
        if handoff.claim_ids or handoff.item_ids or handoff.run_ids:
            await self._inbox.notify(
                org_id,
                member_ids=[receiver_id],
                kind="notice",
                ref_type=HANDOFF,
                ref_id=_ref(handoff.id),
                summary="The open work of a member who can no longer work there was handed over to you: open the "
                "handoff to see it.",
                project_id=project_id,
            )
        return handoff

    async def _receiver_may_take(
        self,
        org_id: uuid.UUID,
        receiver_id: uuid.UUID,
        claim_ids: Sequence[uuid.UUID],
        item_ids: Sequence[uuid.UUID],
        receiver_field: str,
    ) -> None:
        """Who takes a member's work may work in every project its claims and items belong to (a viewer may not), so
        the handover never hands work to someone who cannot do it; 422 at the field that named them."""
        needed = set(await self._coordination.claim_projects(org_id, claim_ids))
        needed |= {item.project_id for item in (await self._items.by_id(org_id, item_ids)).values() if item.project_id}
        if needed - await self._projects.works_in(org_id, receiver_id):
            raise ValidationFailed(
                "Who takes the work needs the right to work in every project the work belongs to.",
                errors=[(receiver_field, "may not work in a project of the work")],
            )

    async def acknowledge(self, principal: Principal, handoff_id: uuid.UUID) -> Handoff:
        require_scope(principal, Scope.HANDOFFS)
        handoff, member = await self._receiving(principal, handoff_id, "acknowledges")
        if handoff.state is HandoffState.ACKNOWLEDGED:
            return handoff
        locked = await self._locked(handoff, "acknowledge")
        based_on = locked.version
        entry = locked.acknowledge(by_member_id=member, now=await self._clock.now())
        if entry is not None:
            await self._handoffs.save(locked, based_on=based_on)
            await self._record(locked, entry, principal.attribution())
        return locked

    async def accept(
        self, principal: Principal, handoff_id: uuid.UUID, named_session_id: uuid.UUID | None, *, park: bool = False
    ) -> Handoff:
        """P10 accept: coordination takes the park key and the carried claims' scopes, locks this row at the decision
        time through ``lock_handoff``, then transfers or parks each claim; the first acceptance of a team wins.
        ``park`` reserves every claim for the receiver's later session, whatever sessions they have (ADR 0046)."""
        if park and named_session_id is not None:
            raise ValidationFailed(
                "Park the claims or name a session, not both.", errors=[("/park", "excludes session")]
            )
        require_scope(principal, Scope.HANDOFFS)
        handoff, member = await self._receiving(principal, handoff_id, "accepts")
        await self._require(handoff, "accept")
        if named_session_id is not None:  # an agent at /mcp never moves claims into the person's own session
            await self._sessions.refuse_direct_at_mcp(principal, named_session_id)
        if (
            named_session_id is not None
            and principal.service_account_id is not None
            and await self._sessions.own(principal, named_session_id) is None
        ):
            # a delegated token names only a session it acts in, never its member's laptop session (D617); the
            # console's member still names any session of hers, eligible or not (D615)
            raise NotFound("session")
        decided: list[tuple[Handoff, dt.datetime]] = []

        async def lock_handoff(at: dt.datetime) -> None:
            decided.append((await self._locked(handoff, "accept"), at))

        if handoff.project_id is not None:
            acceptance = await self._coordination.accept(
                principal.org_id,
                handoff.claim_ids,
                handoff.id,
                member_id=member,
                project_id=handoff.project_id,
                calling_session_id=principal.session_id,
                named_session_id=named_session_id,
                sender_session_id=handoff.sender_session_id,
                attribution=principal.attribution(),
                lock_handoff=lock_handoff,
                park=park,
            )
        else:
            if named_session_id is not None:
                raise Conflict(ProblemType.SESSION_NOT_ELIGIBLE, "That session cannot receive this handoff's claims.")
            await lock_handoff(await self._clock.decision_time())
            acceptance = Acceptance((), None)  # no claim moved, so no session got any
        locked, at = decided[0]
        parked = {claim.id for claim in acceptance.parked}
        based_on = locked.version
        entry = locked.accept(
            by_member_id=member,
            now=at,
            session_id=acceptance.accepting_session_id,
            new_claims=[claim.id for claim in acceptance.claims if claim.id not in parked],
            parked_claims=sorted(parked),
            parked_until=acceptance.parked_until,
        )
        await self._handoffs.save(locked, based_on=based_on)
        await self._record(locked, entry, principal.attribution())
        await self._facts.publish(
            HandoffAccepted(
                org_id=locked.org_id,
                handoff_id=locked.id,
                project_id=locked.project_id,
                from_member_id=locked.sender.member_id or member,
                to_member_id=member,
                session_id=acceptance.accepting_session_id,
                item_ids=locked.item_ids,
                run_ids=locked.run_ids,
                attribution=principal.attribution(),
                principal=principal,
            )
        )
        team = locked.receiver.kind is ReceiverKind.TEAM
        await self._inbox.close(
            locked.org_id, ref_type=HANDOFF, ref_id=_ref(locked.id), taken_by_member_id=member if team else None
        )
        await self._tell(
            locked,
            [locked.sender.member_id] if locked.sender.member_id else [],
            "Your handoff was accepted.",
            exclude=member,
        )
        if parked:
            await self._tell(
                locked,
                [member],
                f"{len(parked)} handed-off claim(s) are parked for your next session in the project until "
                f"{_clock(acceptance.parked_until)}.",
            )
        return locked

    async def decline(self, principal: Principal, handoff_id: uuid.UUID, reason: str) -> Handoff:
        require_scope(principal, Scope.HANDOFFS)
        handoff, member = await self._receiving(principal, handoff_id, "declines")
        await self._require(handoff, "decline")
        stored = await self._journal.store_text(
            principal.org_id, "reason", validate_reason(reason), author_member_id=member, limit=REASON_MAX
        )
        returned, released = await self._return_claims(handoff, expired=False, attribution=principal.attribution())
        locked = await self._locked(handoff, "decline")
        based_on = locked.version
        entry = locked.decline(
            by_member_id=member, reason=stored, now=await self._clock.now(), returned=returned, released=released
        )
        await self._handoffs.save(locked, based_on=based_on)
        await self._record(locked, entry, principal.attribution())
        await self._inbox.close(locked.org_id, ref_type=HANDOFF, ref_id=_ref(locked.id))
        await self._tell(
            locked,
            [locked.sender.member_id] if locked.sender.member_id else [],
            "Your handoff was declined; the reason is on the handoff.",
            exclude=member,
        )
        return locked

    async def withdraw(self, principal: Principal, handoff_id: uuid.UUID) -> Handoff:
        require_scope(principal, Scope.HANDOFFS)
        member = _member(principal)
        handoff = await self._managed(principal, handoff_id)
        if not handoff.is_sender(member) and not principal.is_admin():
            raise Forbidden("Only the sender or an admin withdraws a handoff.")
        await self._require(handoff, "withdraw")
        returned, released = await self._return_claims(handoff, expired=False, attribution=principal.attribution())
        locked = await self._locked(handoff, "withdraw")
        based_on = locked.version
        entry = locked.withdraw(by_member_id=member, now=await self._clock.now(), returned=returned, released=released)
        await self._handoffs.save(locked, based_on=based_on)
        await self._record(locked, entry, principal.attribution())
        await self._inbox.close(locked.org_id, ref_type=HANDOFF, ref_id=_ref(locked.id))
        await self._tell(locked, await self._receivers(locked), "A handoff to you was withdrawn.", exclude=member)
        return locked

    async def dismiss(self, principal: Principal, handoff_id: uuid.UUID) -> None:
        """R35.8: the member who accepted it takes it out of their briefing."""
        require_scope(principal, Scope.HANDOFFS)
        member = _member(principal)
        handoff = await self._managed(principal, handoff_id)
        if handoff.state is HandoffState.ACCEPTED and handoff.decided_by_member_id != member:
            raise Forbidden("Only the member who accepted a handoff dismisses it.")
        if handoff.state is not HandoffState.ACCEPTED and not handoff.is_receiver(
            member, team_ids=await self._teams(principal)
        ):
            raise Forbidden("Only the receiver dismisses a handoff.")
        locked = await self._handoffs.lock(handoff.org_id, handoff.id)
        if locked is None:
            raise NotFound("handoff")
        based_on = locked.version
        locked.dismiss(now=await self._clock.now())
        await self._handoffs.save(locked, based_on=based_on)

    # -- reads ---------------------------------------------------------------------------------------------------

    async def get(
        self,
        principal: Principal,
        handoff_id: uuid.UUID,
        *,
        reason_header: str | None = None,
        moment: AsOf | None = None,
    ) -> Handoff:
        """``reason_header`` is ``X-Baton-Access-Reason``, needed for another member's handoff (D135); ``moment``
        reads the handoff as it stood then (``as_of``, ADR 0036)."""
        require_scope(principal, Scope.READ)
        return await self._readable(principal, handoff_id, reason_header=reason_header, moment=moment)

    async def list(
        self, principal: Principal, handoff_filter: HandoffFilter, *, moment: AsOf | None = None
    ) -> Page[Handoff]:
        """The handoffs the caller sent or receives (its teams' included), in projects it may see; as of ``moment``
        when one is given."""
        require_scope(principal, Scope.READ)
        if principal.member_id is None:
            return Page([], None)
        visible = await self._projects.visible_projects(principal)
        if principal.project_ids is not None:
            visible = visible & principal.project_ids
        if handoff_filter.project_id is not None and handoff_filter.project_id not in visible:
            raise NotFound("project")
        sent = handoff_filter.direction in (None, "sent")
        received = handoff_filter.direction in (None, "received")
        query = HandoffQuery(
            sent_by_member=principal.member_id if sent else None,
            received_by_member=principal.member_id if received else None,
            received_team_ids=await self._teams(principal) if received else frozenset(),
            project_id=handoff_filter.project_id,
            state=handoff_filter.state,
            pending=handoff_filter.pending,
            visible_project_ids=visible,
        )
        if moment is not None:
            return await self._require_history().list(principal.org_id, query, handoff_filter.page, moment=moment)
        return await self._handoffs.list(principal.org_id, query, handoff_filter.page)

    async def since(
        self,
        principal: Principal,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        member_id: uuid.UUID | None = None,
        *,
        moment: AsOf | None = None,
    ) -> list[Handoff]:
        """The standup's handoffs (R31.2): created or decided since ``since`` in the projects the caller may see, as
        of ``moment`` as they stood then. An
        admin in the console gets every member's, or ``member_id``'s; anyone else only its own member's (ADR 0029,
        "Visibility": a handoff is named to its sender, its receiver and admins; D135 for tokens agents hold)."""
        require_scope(principal, Scope.READ)
        own = principal.member_id
        if not (principal.is_admin() and principal.surface is Surface.CONSOLE):
            if own is None or member_id not in (None, own):
                return []
            member_id = own
        visible = await self._projects.visible_projects(principal)
        projects = [project for project in dict.fromkeys(project_ids) if project in visible]
        projects = [project for project in projects if principal.can_see_project(project)]
        if not projects:
            return []
        return await self._handoffs.since(principal.org_id, since, projects, member_id, moment=moment)

    async def pending_for(self, principal: Principal, project_id: uuid.UUID | None, limit: int) -> list[Handoff]:
        if principal.member_id is None:
            return []
        teams = await self._teams(principal)
        return await self._handoffs.pending_for(principal.org_id, principal.member_id, teams, project_id, limit)

    async def accepted_for(self, principal: Principal, project_id: uuid.UUID, limit: int) -> list[Handoff]:
        if principal.member_id is None:
            return []
        now = await self._clock.now()
        found = await self._handoffs.accepted_for(
            principal.org_id, principal.member_id, project_id, now - dt.timedelta(days=7), limit
        )
        return [handoff for handoff in found if handoff.in_briefing(now)]

    # -- timers --------------------------------------------------------------------------------------------------

    async def due_organizations(self) -> list[uuid.UUID]:
        return await self._handoffs.due_organizations()

    async def due(self, org_id: uuid.UUID) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
        """The handoffs whose window ended and the ones with a reminder due, at most ``SWEEP_BATCH`` each."""
        now = await self._clock.now()
        return (
            await self._handoffs.due(org_id, now, SWEEP_BATCH),
            await self._handoffs.reminders_due(org_id, now, SWEEP_BATCH),
        )

    async def release_claims(
        self,
        org_id: uuid.UUID,
        handoff_id: uuid.UUID,
        released: Sequence[tuple[uuid.UUID, str]],
        *,
        reason: str,
        device_id: uuid.UUID | None = None,
        token_id: uuid.UUID | None = None,
        lost: bool = False,
    ) -> bool:
        """A revocation released claims this pending handoff carried, ``(claim id, resource)`` each (D323, claims.md
        P13): its row is locked after the scopes the revocation holds (P10's order), the claims leave it, its version
        moves and ``handoff.claims_released`` is journaled with its ``after``. Each receiver, every member of a
        receiving team under one group key, then gets one notice (D340). A handoff no longer pending, or one an accept
        already took them from, changes nothing and tells nobody."""
        locked = await self._handoffs.lock(org_id, handoff_id)
        if locked is None:
            return False
        based_on = locked.version
        entry = locked.release_claims(
            [claim for claim, _ in released], reason=reason, device_id=device_id, token_id=token_id
        )
        if entry is None:
            return False
        await self._handoffs.save(locked, based_on=based_on)
        await self._record(locked, entry, Attribution.system(org_id))
        gone = set(entry.payload["claims"])
        resources = [resource for claim, resource in released if claim in gone]
        summary = await self._released_summary(
            locked, resources, token=reason == "token_revoked", device_id=device_id, lost=lost
        )
        team = locked.receiver.kind is ReceiverKind.TEAM
        await self._tell(
            locked,
            await self._receivers(locked),
            summary,
            exclude=locked.sender.member_id if team else None,
            group_key=f"handoff-claims-released:{locked.id}",
        )
        return True

    async def _released_summary(
        self, handoff: Handoff, resources: Sequence[str], *, token: bool, device_id: uuid.UUID | None, lost: bool
    ) -> str:
        """baton's fixed words for the receiver (ADR 0052 decision 2): how many claims left whose handoff and why,
        naming the sending session's device or token and its owner, never the receiver, then the first five resources
        and the count of the rest, every name cleaned inline (OQ-128) and the whole within what the inbox keeps."""
        owner_id = handoff.sender.member_id
        book = await self._references.book(handoff.org_id, members=[owner_id] if owner_id else [])
        owner = str((book.member(owner_id) or {}).get("display_name") or "the sender")
        named_device = device_id if not token else handoff.sender.device_id
        found = (await self._people.devices(handoff.org_id, [named_device])).get(named_device) if named_device else None
        name = getattr(found, "name", None)
        return released_notice(resources, owner, str(name) if name else None, token=token, lost=lost)

    async def expire(self, org_id: uuid.UUID, handoff_id: uuid.UUID) -> bool:
        """R35.3 and R35.7: an unanswered handoff past its window expires; its claims go back to a live sender or
        end expired. Another replica that got there first, or an answer that came in, leaves nothing to do."""
        handoff = await self._handoffs.get(org_id, handoff_id)
        if handoff is None or not handoff.state.pending or handoff.expires_at > await self._clock.now():
            return False
        system = Attribution.system(org_id)
        returned, released = await self._return_claims(handoff, expired=True, attribution=system)
        locked = await self._handoffs.lock(org_id, handoff_id)
        if locked is None or not locked.state.pending:
            return False
        based_on = locked.version
        entry = locked.expire(now=await self._clock.now(), returned=returned, released=released)
        await self._handoffs.save(locked, based_on=based_on)
        await self._record(locked, entry, system)
        await self._inbox.close(org_id, ref_type=HANDOFF, ref_id=_ref(locked.id))
        people = [*await self._receivers(locked), *([locked.sender.member_id] if locked.sender.member_id else [])]
        await self._tell(locked, list(dict.fromkeys(people)), "A handoff expired with no answer.")
        return True

    async def remind(self, org_id: uuid.UUID, handoff_id: uuid.UUID) -> bool:
        """R35.4: every 4 hours while pending, one reminder in each receiver's inbox."""
        locked = await self._handoffs.lock(org_id, handoff_id)
        if locked is None:
            return False
        based_on = locked.version
        if not locked.remind(now=await self._clock.now()):
            return False
        await self._handoffs.save(locked, based_on=based_on)
        await self._tell(locked, await self._receivers(locked), "Reminder: a handoff waits for you.")
        return True


def released_notice(resources: Sequence[str], owner: str, device: str | None, *, token: bool, lost: bool) -> str:
    """The receiver's notice of claims a revocation took from a handoff, at most ``NOTICE_LIMIT`` characters and
    always ending with the count of the resources it does not name. The first five resources share the room the
    fixed words leave, each cut alike; when that is under ``SHORTEST_NAME`` characters each, the owner's and device's
    names are cut to half and then a quarter of a name's length first, and fewer resources are named only past that.
    """
    count = f"{len(resources)} claim{'s' if len(resources) != 1 else ''}"
    start = ""
    for shown in range(min(NAMED_RESOURCES, len(resources)), 0, -1):
        rest = f" and {len(resources) - shown} more" if len(resources) > shown else ""
        for person_limit in (NAME_LIMIT, NAME_LIMIT // 2, NAME_LIMIT // 4):
            start = f"{count} left {_why(owner, device, person_limit, token=token, lost=lost)}: "
            names = _fitted(resources[:shown], NOTICE_LIMIT - len(start) - len(rest))
            if names is not None:
                return f"{start}{names}{rest}"
    return f"{start.removesuffix(': ')}."[:NOTICE_LIMIT]  # no name fits: the count leads it already


def _why(owner: str, device: str | None, limit: int, *, token: bool, lost: bool) -> str:
    """Whose handoff the claims left and why, naming the owner and their device (or session) cleaned inline."""
    person = sanitize_inline(owner, limit)
    machine = sanitize_inline(device, limit) if device else None
    if token:
        session = f"{person}'s session on {machine}" if machine else f"{person}'s session"
        return f"{person}'s handoff because the token of {session} was revoked"
    named = f"{person}'s device {machine}" if machine else f"{person}'s device"
    return f"{person}'s handoff because {named} {'was reported lost' if lost else 'was revoked'}"


def _fitted(resources: Sequence[str], room: int) -> str | None:
    """The resources cleaned inline and joined, each cut to the longest common length that fits ``room``; None when
    even ``SHORTEST_NAME`` characters each do not."""
    for limit in range(NAME_LIMIT, SHORTEST_NAME - 1, -1):
        joined = ", ".join(sanitize_inline(resource, limit) for resource in resources)
        if len(joined) <= room:
            return joined
    return None


def _clock(moment: dt.datetime | None) -> str:
    return moment.astimezone(dt.UTC).strftime("%Y-%m-%d %H:%M UTC") if moment is not None else "its lapse"
