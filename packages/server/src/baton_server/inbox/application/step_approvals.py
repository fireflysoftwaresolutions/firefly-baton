"""Run step approval requests (R37.9 to R37.13, D115, D121 to D124, D127, ADR 0042 decision 10, ADR 0043).

When every exit criterion of a running step is met except its approvals, the execution context's playbook runs call
``open_step_approval_requests``: baton opens one request of kind approval, subject ``step:<stp_ id>``, to each member
who may give an approval it still needs (the holders of each project role its approvals name, or the member who
started the run for ``requester``, D848; never a producer of the step's results or checks; the step's own assignee
may), from the run's owner with trust system. When nobody may give a role's approvals, it opens none for that role and
tells the run's owner once (D121).

The approver answers in the console inbox, or from their own chat or Cowork session through the host-confirmed
``baton_step_approve``; any other caller answers 409 ``session-not-eligible``. The ledger records the approval exactly
as ``approveStep`` does, against checks or, where the step requires none, the step's results (D124); a producer answers
409 ``self-approval``. Once the step has its approvals, or a rejection closes it, the step's other open requests are
withdrawn; the fact ``StepApprovalAnswered`` lets the playbook runs close the step in the same unit. A request whose
approver loses the role, or holds only roles whose approvals were given, is withdrawn; a step approval request never
expires while its step runs (D123).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

from pyfly.container import Provider, service

from baton_protocol.ids import decode, encode, is_typeid
from baton_protocol.problems import ProblemType
from baton_server.inbox.application.ports import (
    Direction,
    RequestQuery,
    StepApprovalFacts,
    StepApprovalState,
    StepLedger,
)
from baton_server.inbox.application.services import InboxDeps, InboxService, RequestView, require_scope
from baton_server.inbox.domain.events import StepApprovalAnswered
from baton_server.inbox.domain.inbox import InboxKind
from baton_server.inbox.domain.requests import (
    STEP_SUBJECT,
    STEP_TEXT_LIMIT,
    Addressee,
    Request,
    RequestKind,
    RequestState,
)
from baton_server.ledger.application.api import EvidenceKind, Verdict
from baton_server.shared.kernel.assignment import Channel, channel_of
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import Conflict, ValidationFailed
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope
from baton_server.shared.kernel.text import sanitize_inline

REQUESTER = "requester"
LEAD = "lead"
SWEEP_BATCH = 500
PAGE = 200
STEP_APPROVED = "step_approved"
STEP_LEFT_RUNNING = "step_left_running"
APPROVER_INELIGIBLE = "approver_ineligible"


@dataclass(frozen=True, slots=True)
class StepApprovalOpening:
    """What ``open_step_approval_requests`` did: the requests it opened now, every member who may give an approval
    the step still needs, and whether nobody may give a role's approvals (then the run's owner was told, D121)."""

    opened: tuple[uuid.UUID, ...] = ()
    approvers: frozenset[uuid.UUID] = field(default_factory=frozenset[uuid.UUID])
    nobody: bool = False


def subject_of(step_id: uuid.UUID) -> str:
    return f"{STEP_SUBJECT}{encode('stp', step_id)}"


def step_of(request: Request) -> uuid.UUID:
    return decode((request.subject_ref or "").removeprefix(STEP_SUBJECT), "stp")


def evidence_of(evidence: Sequence[str]) -> tuple[EvidenceKind, tuple[uuid.UUID, ...]]:
    """An answer's evidence: checks (``chk_``) or results (``res_``), one kind per approval (422 otherwise)."""
    if all(is_typeid(record, "chk") for record in evidence):
        return EvidenceKind.CHECK, tuple(decode(record, "chk") for record in evidence)
    if all(is_typeid(record, "res") for record in evidence):
        return EvidenceKind.RESULT, tuple(decode(record, "res") for record in evidence)
    raise ValidationFailed(
        "An approval names checks, or results where the step requires no check, never both.",
        errors=[("/evidence", "one kind of evidence")],
    )


@service
class StepApprovalService:
    def __init__(
        self, deps: InboxDeps, inbox: InboxService, facts: Provider[StepApprovalFacts], ledger: StepLedger
    ) -> None:
        self._d = deps
        self._inbox = inbox
        self._facts = facts
        self._ledger = ledger

    async def holders(self, org_id: uuid.UUID, state: StepApprovalState) -> dict[str, frozenset[uuid.UUID]]:
        """Who may still give each role whose approvals the step still needs (D848): the run's starter for
        ``requester`` (an approval step's own assignee included, D127), the leads of the project's owning team for
        ``lead`` (D881), else the role's holders on the run's project; never a member whose approval counts already,
        for it meets one role only, even where a role needs two approvals (D859, D861)."""
        found: dict[str, frozenset[uuid.UUID]] = {}
        for role in state.missing_roles:
            if role == REQUESTER:
                held = {state.requester_member_id} if state.requester_member_id is not None else set[uuid.UUID]()
                found[role] = frozenset(held) - state.given_by
            elif state.project_id is None:
                found[role] = frozenset()
            elif role == LEAD:
                found[role] = await self._d.portfolio.leads_of(org_id, state.project_id) - state.given_by
            else:
                holding = await self._d.portfolio.members_with_role(org_id, state.project_id, ProjectRole(role))
                found[role] = holding - state.given_by
        return found

    async def eligible(self, org_id: uuid.UUID, state: StepApprovalState) -> dict[str, frozenset[uuid.UUID]]:
        """Who is asked for each role the step still needs: its holders without the members who produced its results
        or the checks on them (R33.6, D127)."""
        producers, _ = await self._ledger.step_producers(org_id, state.step_id, state.project_id)
        return {role: held - producers for role, held in (await self.holders(org_id, state)).items()}

    async def _notice_once(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        key: str,
        ref: tuple[str, str],
        text: str,
        project_id: uuid.UUID | None,
    ) -> None:
        """One inbox notice per cause, ever: a dismissed one is not sent again (R37.12, D121)."""
        if await self._d.inbox.group(org_id, key):
            return
        await self._inbox.notify(
            org_id,
            member_ids=[member_id],
            kind=InboxKind.NOTICE.value,
            ref_type=ref[0],
            ref_id=ref[1],
            summary=text,
            project_id=project_id,
            group_key=key,
        )

    # -- the trigger the playbook runs call --------------------------------------------------------------------------

    async def approvers(self, org_id: uuid.UUID, step_id: uuid.UUID) -> dict[str, frozenset[uuid.UUID]]:
        """The members ``open_requests`` would ask for each role the step still needs: its eligible holders; none for
        a step that takes no approvals."""
        state = await self._facts.get().step_approval(org_id, step_id)
        return await self.eligible(org_id, state) if state is not None else {}

    async def open_requests(self, org_id: uuid.UUID, step_id: uuid.UUID) -> StepApprovalOpening:
        state = await self._facts.get().step_approval(org_id, step_id)
        if state is None or not state.running or state.approvals_needed <= 0:
            return StepApprovalOpening()
        return await self._open(org_id, state)

    async def approval_recorded(self, org_id: uuid.UUID, step_id: uuid.UUID) -> StepApprovalOpening:
        """An approval of the step was recorded through approveStep and it still waits: the follow-up an answer in
        the inbox runs itself (``_follow``)."""
        state = await self._facts.get().step_approval(org_id, step_id)
        if state is None or not state.running or state.approvals_needed <= 0:
            return StepApprovalOpening()
        return await self._follow(org_id, state)

    async def _follow(self, org_id: uuid.UUID, state: StepApprovalState) -> StepApprovalOpening:
        """After an approval that leaves the step waiting: each approval meets one role only (D859), so withdraw the
        requests whose members can no longer give one that counts, then ask who can give a role still missing and
        has no request, or tell the run's owner that nobody can (D861)."""
        await self._withdraw_unneeded(org_id, state)
        return await self._open(org_id, state)

    async def _open(self, org_id: uuid.UUID, state: StepApprovalState) -> StepApprovalOpening:
        """One request to each member who may give an approval the step still needs and has none open, and the
        owner's notice naming the roles nobody may give (D121)."""
        step_id = state.step_id
        by_role = await self.eligible(org_id, state)
        approvers = frozenset[uuid.UUID]().union(*by_role.values())
        unasked = [role for role, members in by_role.items() if not members]
        nobody = bool(unasked)
        label = sanitize_inline(state.label, 120)
        step_ref = encode("stp", step_id)
        if nobody:
            await self._notice_once(
                org_id,
                state.owner_member_id,
                f"no-approver:{step_ref}:{'+'.join(unasked)}",
                ("step", step_ref),
                f"No member can approve step {label} as {' or '.join(unasked)} now.",
                state.project_id,
            )
        if not approvers:
            return StepApprovalOpening(nobody=True)
        subject = subject_of(step_id)
        asked = {r.to.member_id for r in await self._d.requests.open_about(org_id, subject)}
        hours = int((await self._d.portfolio.effective_policy(org_id, state.project_id)).values["request_due_hours"])
        sender = Attribution(org_id, TrustLevel.SYSTEM, member_id=state.owner_member_id)
        now = await self._d.clock.now()
        opened: list[uuid.UUID] = []
        for member_id in sorted(approvers - asked, key=str):
            text = await self._d.journal.store_text(
                org_id, "text", f"Approve step {label} of the run.", author_member_id=None, limit=STEP_TEXT_LIMIT
            )
            request, events = Request.send(
                id=uuid7(),
                org_id=org_id,
                kind=RequestKind.APPROVAL,
                project_id=state.project_id,
                subject_ref=subject,
                sender=sender,
                to=Addressee(member_id=member_id),
                text=text,
                due_at=now + dt.timedelta(hours=hours),
                now=now,
            )
            await self._d.requests.add(request)
            await self._inbox.record_request(request, events, sender)
            await self._inbox.notify(
                org_id,
                member_ids=[member_id],
                kind=InboxKind.APPROVAL.value,
                ref_type="request",
                ref_id=encode("req", request.id),
                summary=f"Approve step {label}",
                project_id=state.project_id,
                ends_at=request.due_at,
            )
            opened.append(request.id)
        return StepApprovalOpening(tuple(opened), approvers, nobody)

    async def withdraw_requests(
        self, org_id: uuid.UUID, step_id: uuid.UUID, reason: str, *, keep: uuid.UUID | None = None
    ) -> int:
        """Withdraw the step's open approval requests (the one ``keep`` names stays), with the reason the journal
        names: ``step_approved``, ``step_left_running`` or ``approver_ineligible``."""
        withdrawn = 0
        for request in await self._d.requests.open_about(org_id, subject_of(step_id)):
            if request.id == keep:
                continue
            await self._withdraw(request, reason)
            withdrawn += 1
        return withdrawn

    async def _withdraw_unneeded(self, org_id: uuid.UUID, state: StepApprovalState) -> None:
        """After an approval that leaves the step waiting: withdraw each open request whose member may give none of
        the approvals it still needs (``approver_ineligible``, D848)."""
        eligible = frozenset[uuid.UUID]().union(*(await self.eligible(org_id, state)).values())
        for request in await self._d.requests.open_about(org_id, subject_of(state.step_id)):
            if request.to.member_id not in eligible:
                await self._withdraw(request, APPROVER_INELIGIBLE)

    async def _withdraw(self, request: Request, reason: str) -> None:
        stored = request.version
        events = request.withdraw_by_baton(reason)
        await self._d.requests.save(request, based_on=stored)
        await self._inbox.record_request(request, events, Attribution.system(request.org_id))
        await self._inbox.close_copies(request, await self._d.clock.now())

    # -- answers -----------------------------------------------------------------------------------------------------

    async def answer(
        self,
        principal: Principal,
        request_id: uuid.UUID,
        *,
        text: str | None,
        approve: bool | None,
        evidence: Sequence[uuid.UUID],
        evidence_kind: EvidenceKind = EvidenceKind.CHECK,
        confirmed_tool: bool = False,
        session_is_own_chat: bool = False,
        session_id: uuid.UUID | None = None,
    ) -> RequestView:
        """``session_id``: the caller's own session the answer comes from, when the token names none; the ledger
        records it as the approver's session (404 when it is not the caller's)."""
        require_scope(principal, Scope.INBOX)
        request = await self._inbox.readable(principal, request_id)
        if confirmed_tool:
            channel_of(principal, confirmed_tool=True, session_is_own_chat=session_is_own_chat)
        elif principal.console_session_id is None:
            raise Conflict(
                ProblemType.SESSION_NOT_ELIGIBLE,
                "A step approval is answered in the console inbox, or from your own chat or Cowork session through "
                "baton_step_approve.",
            )
        if approve is None:
            raise ValidationFailed("Approve or reject the step.", errors=[("/approve", "required")])
        org_id = principal.org_id
        step_id = step_of(request)
        state = await self._facts.get().step_approval(org_id, step_id)
        if state is None or not state.running:
            raise Conflict(ProblemType.TRANSITION_NOT_ALLOWED, "The step no longer waits for approvals.")
        # approveStep's own check, so both ways refuse an answer that would count for nothing alike (D861).
        await self._facts.get().require_approver(org_id, step_id, principal.member_id)
        note = (
            await self._d.journal.store_text(
                org_id, "answer", text, author_member_id=principal.member_id, limit=STEP_TEXT_LIMIT
            )
            if text
            else None
        )
        now = await self._d.clock.now()
        attribution = principal.attribution()
        stored = request.version
        # The console session or the host-confirmed tool, the two ways in admitted above, as the caller's channel.
        as_person = (
            channel_of(principal, confirmed_tool=confirmed_tool, session_is_own_chat=session_is_own_chat)
            is not Channel.AGENT
        )
        events = request.answer_approval(note, approve=approve, by=attribution, as_person=as_person, now=now)
        approval = await self._ledger.approve_step(
            principal,
            step_id=step_id,
            run_id=state.run_id,
            project_id=state.project_id,
            kind_of_work=state.kind_of_work,
            producer_member_id=None,
            producer_session_id=None,
            verdict=Verdict.APPROVED if approve else Verdict.REJECTED,
            evidence=evidence,
            reason=text or None,
            covers_version=None,
            session_id=session_id,
            evidence_kind=evidence_kind,
            requires_checks=state.requires_checks,
            as_person=as_person,
        )
        await self._d.requests.save(request, based_on=stored)
        await self._inbox.record_request(request, events, attribution)
        await self._inbox.close_copies(request, now)
        # What the step still needs once the ledger holds this approval, which meets one role only (D859).
        left = await self._facts.get().step_approval(org_id, step_id) if approve else None
        if left is None or left.approvals_needed == 0:
            reason = STEP_APPROVED if approve else STEP_LEFT_RUNNING
            await self.withdraw_requests(org_id, step_id, reason, keep=request.id)
        else:
            await self._follow(org_id, left)
        await self._d.bus.publish(
            StepApprovalAnswered(
                org_id=org_id,
                run_id=state.run_id,
                step_id=step_id,
                request_id=request.id,
                approval_id=decode(str(approval["id"]), "apr"),
                approved=approve,
                approvals_needed=state.approvals_needed,
                approver=attribution,
            )
        )
        return await self._inbox.request_view(request)

    # -- who may approve changed, and requests past their due time -----------------------------------------------

    async def approvers_changed(self, org_id: uuid.UUID, project_id: uuid.UUID) -> int:
        """Withdraw each open step approval request of the project whose approver may no longer approve its step
        (``approver_ineligible``, OQ-83). The playbook runs open requests for members who became able (R37.13)."""
        withdrawn = 0
        states: dict[uuid.UUID, frozenset[uuid.UUID] | None] = {}
        for request in await self._d.requests.open_step_approvals(org_id, project_id):
            step_id = step_of(request)
            if step_id not in states:
                state = await self._facts.get().step_approval(org_id, step_id)
                states[step_id] = (
                    frozenset[uuid.UUID]().union(*(await self.eligible(org_id, state)).values())
                    if state is not None and state.running
                    else None
                )
            eligible = states[step_id]
            if eligible is None:
                await self._withdraw(request, STEP_LEFT_RUNNING)
                withdrawn += 1
            elif request.to.member_id not in eligible:
                await self._withdraw(request, APPROVER_INELIGIBLE)
                withdrawn += 1
        return withdrawn

    async def member_left(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """Withdraw a member's open step approval requests (``approver_ineligible``): a former member approves
        nothing."""
        found: list[Request] = []
        cursor: str | None = None
        query = RequestQuery(member_id, direction=Direction.RECEIVED, state=RequestState.OPEN)
        while True:
            page = await self._d.requests.list(org_id, query, PageRequest.of(PAGE, cursor))
            found.extend(r for r in page.items if r.is_step_approval and r.to.member_id == member_id)
            if page.next_cursor is None:
                break
            cursor = page.next_cursor
        for request in found:
            await self._withdraw(request, APPROVER_INELIGIBLE)
        return len(found)

    async def open_in_project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[Request]:
        """The project's open approval requests of run steps, oldest first."""
        return await self._d.requests.open_step_approvals(org_id, project_id)

    async def sweep(self, org_id: uuid.UUID) -> int:
        """The sweeper's step approval requests past their due time (``overdue``); answers how many it withdrew."""
        due = await self._d.requests.due(org_id, await self._d.clock.now(), SWEEP_BATCH)
        withdrawn = 0
        for request in due:
            if request.is_step_approval and await self.overdue(request):
                withdrawn += 1
        return withdrawn

    async def overdue(self, request: Request) -> bool:
        """A step approval request past its due time: while its step runs it stays open and the run's owner hears of it
        once (R37.12, D123); once the step left running it is withdrawn. True when it was withdrawn."""
        state = await self._facts.get().step_approval(request.org_id, step_of(request))
        if state is None or not state.running:
            await self._withdraw(request, STEP_LEFT_RUNNING)
            return True
        request_ref = encode("req", request.id)
        await self._notice_once(
            request.org_id,
            state.owner_member_id,
            f"overdue:{request_ref}",
            ("request", request_ref),
            f"The approval of step {sanitize_inline(state.label, 120)} is past its due time and still open.",
            state.project_id,
        )
        return False
