"""Run step approval requests (R37.9 to R37.13, D115, D121, D123, D124, D127, ADR 0043): who gets them, how they are
answered from the console or a confirmed chat, when baton withdraws them, and that they never expire while the step
runs. The run is a market study whose sixth step, "Review and approve", waits for its approval."""

from __future__ import annotations

import dataclasses
import uuid

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.inbox.application.commands import AnswerRequest
from baton_server.inbox.application.handlers import AnswerRequestHandler
from baton_server.inbox.application.ports import RoleApprovals, StepApprovalState
from baton_server.inbox.domain.events import StepApprovalAnswered
from baton_server.inbox.domain.inbox import InboxKind
from baton_server.inbox.domain.requests import Request, RequestState
from baton_server.ledger.application.api import EvidenceKind, Verdict
from baton_server.portfolio.domain.events import ProjectAccessChanged
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Conflict, Forbidden, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.principal import Principal, Surface
from packages.server.tests.unit.inbox.test_inbox_services import ANA, BEN, BENS_AGENT, CARL, Harness, chat, principal
from packages.server.tests.unit.shared.transactions import memory_transactions

STEP = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-57e900000006")
RUN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-2a0000000001")
CHECK = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-c4ec00000001")
REPORT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-2e9000000001")
SUBJECT = f"step:{encode('stp', STEP)}"
CHAT_SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-5e5510000001")


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    built.facts.steps[STEP] = state(built)
    built.ledger.producers[STEP] = {BEN}  # Ben wrote the report the step approves
    answered: list[StepApprovalAnswered] = []

    async def remember(fact: StepApprovalAnswered) -> None:
        answered.append(fact)

    built.bus.subscribe(StepApprovalAnswered, remember)
    built.answered = answered  # type: ignore[attr-defined]
    return built


def state(harness: Harness, **changes: object) -> StepApprovalState:
    found = StepApprovalState(
        step_id=STEP,
        run_id=RUN,
        project_id=harness.project,
        owner_member_id=BEN,
        label="6. Review and approve",
        roles=needing("contributor"),
        requester_member_id=BEN,
        kind_of_work="research",
        requires_checks=True,
        running=True,
    )
    return dataclasses.replace(found, **changes)


def needing(*roles: str, missing: int = 1) -> tuple[RoleApprovals, ...]:
    return tuple(RoleApprovals(role, missing) for role in roles)


def console(member: uuid.UUID) -> Principal:
    return dataclasses.replace(
        principal(member), trust=TrustLevel.CONSOLE, surface=Surface.CONSOLE, console_session_id=uuid.UUID(int=77)
    )


def requests(harness: Harness) -> list[Request]:
    return sorted(harness.requests.rows.values(), key=lambda r: str(r.to.member_id))


# -- opening ---------------------------------------------------------------------------------------------------


async def test_each_member_who_may_approve_gets_one_request_from_the_runs_owner_never_a_producer(
    harness: Harness,
) -> None:
    opening = await harness.api.open_step_approval_requests(principal(ANA).org_id, STEP)
    assert opening.approvers == {ANA}  # Ben holds the role too, but produced the report
    (asked,) = requests(harness)
    assert (asked.kind.value, asked.subject_ref, asked.to.member_id) == ("approval", SUBJECT, ANA)
    assert (asked.sender.member_id, asked.sender.trust) == (BEN, TrustLevel.SYSTEM)
    assert asked.text.text == "Approve step 6. Review and approve of the run."
    (item,) = [i for i in harness.inbox.rows.values() if i.kind is InboxKind.APPROVAL]
    assert (item.member_id, item.ref_id, item.actions()) == (
        ANA,
        encode("req", asked.id),
        ["open", "approve", "reject", "done"],
    )
    again = await harness.api.open_step_approval_requests(principal(ANA).org_id, STEP)
    assert (again.opened, len(harness.requests.rows)) == ((), 1)


async def test_the_member_who_started_the_run_approves_a_requester_step_even_as_its_assignee(
    harness: Harness,
) -> None:
    harness.facts.steps[STEP] = state(harness, roles=needing("requester"), requester_member_id=CARL)
    opening = await harness.api.open_step_approval_requests(principal(ANA).org_id, STEP)
    assert opening.approvers == {CARL}


async def test_when_nobody_may_approve_no_request_opens_and_the_owner_is_told_once(harness: Harness) -> None:
    """AC-288 (in part: Run view text, API self-approval): A step nobody may approve opens no request."""
    harness.facts.steps[STEP] = state(harness, roles=needing("maintainer"))
    harness.ledger.producers[STEP] = {ANA}  # the only maintainer produced the report
    first = await harness.api.open_step_approval_requests(principal(ANA).org_id, STEP)
    await harness.api.open_step_approval_requests(principal(ANA).org_id, STEP)
    assert (first.nobody, harness.requests.rows) == (True, {})
    notices = [i for i in harness.inbox.rows.values() if i.kind is InboxKind.NOTICE]
    assert [(n.member_id, n.ref_id) for n in notices] == [(BEN, encode("stp", STEP))]


async def test_who_may_approve_a_step_is_read_without_asking_anyone_and_is_nobody_for_a_producer_only(
    harness: Harness,
) -> None:
    """The step's needs read who may approve it (D121): the members its requests would go to, and none opened."""
    org_id = principal(ANA).org_id
    assert await harness.api.step_approvers(org_id, STEP) == {"contributor": {ANA}}
    harness.facts.steps[STEP] = state(harness, roles=needing("maintainer"))
    harness.ledger.producers[STEP] = {ANA}  # the only maintainer produced the report
    assert await harness.api.step_approvers(org_id, STEP) == {"maintainer": frozenset()}
    assert await harness.api.step_approvers(org_id, uuid.uuid4()) == {}  # a step that takes no approvals
    assert (harness.requests.rows, [i for i in harness.inbox.rows.values() if i.kind is InboxKind.NOTICE]) == ({}, [])


# -- a step whose approvals name two roles (D848) ------------------------------------------------------------------


async def test_a_step_whose_approvals_name_two_roles_asks_the_holders_of_each_and_accepts_either(
    harness: Harness,
) -> None:
    """The playbook asks the requester and the item's template a maintainer: Carl started the run, Ana leads the
    team; Ben, a contributor who wrote the report, holds neither role."""
    harness.facts.steps[STEP] = state(harness, roles=needing("requester", "maintainer"), requester_member_id=CARL)
    opening = await harness.api.open_step_approval_requests(principal(ANA).org_id, STEP)
    assert opening.approvers == {ANA, CARL}
    ana, carl = requests(harness)
    assert (ana.to.member_id, carl.to.member_id) == (ANA, CARL)
    await harness.steps.answer(console(CARL), carl.id, text=None, approve=True, evidence=[CHECK])
    assert harness.requests.rows[ana.id].state is RequestState.OPEN  # the maintainer's approval is still missing
    (fact,) = harness.answered  # type: ignore[attr-defined]
    assert fact.approvals_needed == 2
    harness.facts.steps[STEP] = state(
        harness, roles=(RoleApprovals("requester", 0), RoleApprovals("maintainer", 1)), requester_member_id=CARL
    )
    await harness.steps.answer(console(ANA), ana.id, text=None, approve=True, evidence=[CHECK])
    assert [approval["verdict"] for approval in harness.ledger.approvals] == [Verdict.APPROVED, Verdict.APPROVED]


async def test_once_a_role_has_its_approval_its_other_holders_are_no_longer_asked(harness: Harness) -> None:
    """A contributor's and the requester's approvals: Ben's approval gives the contributor's, so Ana, who holds no
    other role the step needs, is no longer asked; Carl, the requester, still is."""
    harness.ledger.producers[STEP] = set()
    harness.facts.steps[STEP] = state(harness, roles=needing("contributor", "requester"), requester_member_id=CARL)
    harness.facts.after[STEP] = state(
        harness,
        roles=(RoleApprovals("contributor", 0), RoleApprovals("requester", 1)),
        requester_member_id=CARL,
        given_by=frozenset({BEN}),
    )
    await harness.api.open_step_approval_requests(principal(ANA).org_id, STEP)
    ana, ben, carl = requests(harness)
    await harness.steps.answer(console(BEN), ben.id, text=None, approve=True, evidence=[CHECK])
    assert [harness.requests.rows[r.id].state for r in (ana, carl)] == [RequestState.WITHDRAWN, RequestState.OPEN]
    (entry,) = harness.entries("request.withdrawn")
    assert (entry.subject_id, entry.payload["reason"]) == (str(ana.id), "approver_ineligible")


async def test_a_role_nobody_may_give_tells_the_owner_once_and_the_other_roles_are_still_asked(
    harness: Harness,
) -> None:
    harness.facts.steps[STEP] = state(harness, roles=needing("requester", "maintainer"), requester_member_id=CARL)
    harness.ledger.producers[STEP] = {ANA}  # the only maintainer produced the report
    opening = await harness.api.open_step_approval_requests(principal(ANA).org_id, STEP)
    await harness.api.open_step_approval_requests(principal(ANA).org_id, STEP)
    assert (opening.nobody, opening.approvers) == (True, {CARL})
    assert [r.to.member_id for r in requests(harness)] == [CARL]
    notices = [i for i in harness.inbox.rows.values() if i.kind is InboxKind.NOTICE]
    assert [(n.member_id, n.ref_id) for n in notices] == [(BEN, encode("stp", STEP))]
    assert notices[0].summary == "No member can approve step 6. Review and approve as maintainer now."
    assert await harness.api.step_approvers(principal(ANA).org_id, STEP) == {
        "requester": {CARL},
        "maintainer": frozenset(),
    }


async def test_a_member_whose_approval_counts_already_is_not_asked_to_give_another_role(harness: Harness) -> None:
    """An approval meets one role (D859): Ana started the run and leads the team, and her approval counts toward the
    requester, so nobody else may give the maintainer's. She is not asked again and hears which role (D861)."""
    harness.ledger.producers[STEP] = set()
    harness.facts.steps[STEP] = state(
        harness,
        roles=(RoleApprovals("requester", 0), RoleApprovals("maintainer", 1)),
        owner_member_id=ANA,
        requester_member_id=ANA,
        given_by=frozenset({ANA}),
    )
    org_id = principal(ANA).org_id
    assert await harness.api.step_approvers(org_id, STEP) == {"maintainer": frozenset()}
    opening = await harness.api.open_step_approval_requests(org_id, STEP)
    assert (opening.nobody, harness.requests.rows) == (True, {})
    (notice,) = [i for i in harness.inbox.rows.values() if i.kind is InboxKind.NOTICE]
    assert (notice.member_id, notice.summary) == (
        ANA,
        "No member can approve step 6. Review and approve as maintainer now.",
    )


async def test_an_approval_that_meets_one_role_leaves_the_requests_for_the_others_open(harness: Harness) -> None:
    """Ana started the run and leads the team, so she is asked as the requester and as a contributor; once the
    ledger records her approval it meets the requester only (D859), and Ben's request for the contributor's stays
    open."""
    harness.ledger.producers[STEP] = set()
    harness.facts.steps[STEP] = state(harness, roles=needing("requester", "contributor"), requester_member_id=ANA)
    harness.facts.after[STEP] = state(
        harness,
        roles=(RoleApprovals("requester", 0), RoleApprovals("contributor", 1)),
        requester_member_id=ANA,
        given_by=frozenset({ANA}),
    )
    await harness.api.open_step_approval_requests(principal(ANA).org_id, STEP)
    ana, ben = requests(harness)
    await harness.steps.answer(console(ANA), ana.id, text=None, approve=True, evidence=[CHECK])
    assert harness.requests.rows[ben.id].state is RequestState.OPEN
    assert harness.entries("request.withdrawn") == []


async def test_once_the_owners_approval_counts_nobody_may_give_a_second_one_by_the_requester(harness: Harness) -> None:
    """A step may need two approvals by the requester, a role only the run's owner holds: once Ana's first counts,
    nobody may give the second, so she is not asked again and hears which role (D861)."""
    harness.ledger.producers[STEP] = set()
    harness.facts.steps[STEP] = state(
        harness, roles=needing("requester"), owner_member_id=ANA, requester_member_id=ANA, given_by=frozenset({ANA})
    )
    org_id = principal(ANA).org_id
    assert await harness.api.step_approvers(org_id, STEP) == {"requester": frozenset()}
    opening = await harness.api.open_step_approval_requests(org_id, STEP)
    assert (opening.nobody, harness.requests.rows) == (True, {})
    (notice,) = [i for i in harness.inbox.rows.values() if i.kind is InboxKind.NOTICE]
    assert notice.summary == "No member can approve step 6. Review and approve as requester now."


async def test_an_approval_that_leaves_the_step_waiting_withdraws_the_requests_that_cannot_count(
    harness: Harness,
) -> None:
    """Ana started the run and leads the team, so she and Ben, a contributor, are asked. Her approval through
    approveStep meets the requester (D859): the step then withdraws her request, as she can give nothing more, keeps
    Ben's and asks nobody twice."""
    harness.ledger.producers[STEP] = set()
    harness.facts.steps[STEP] = state(harness, roles=needing("requester", "contributor"), requester_member_id=ANA)
    org_id = principal(ANA).org_id
    await harness.api.open_step_approval_requests(org_id, STEP)
    ana, ben = requests(harness)
    harness.facts.steps[STEP] = state(
        harness,
        roles=(RoleApprovals("requester", 0), RoleApprovals("contributor", 1)),
        requester_member_id=ANA,
        given_by=frozenset({ANA}),
    )
    await harness.api.step_approval_recorded(org_id, STEP)
    await harness.api.step_approval_recorded(org_id, STEP)
    assert [harness.requests.rows[r.id].state for r in (ana, ben)] == [RequestState.WITHDRAWN, RequestState.OPEN]
    (entry,) = harness.entries("request.withdrawn")
    assert (entry.subject_id, entry.payload["reason"]) == (str(ana.id), "approver_ineligible")
    assert (len(harness.requests.rows), [i for i in harness.inbox.rows.values() if i.kind is InboxKind.NOTICE]) == (
        2,
        [],
    )


async def test_an_approval_that_leaves_a_role_nobody_else_can_give_tells_the_owner_which(harness: Harness) -> None:
    """Ana started the run and is the project's only maintainer: once her approval meets the requester, nobody may
    give the maintainer's, and she hears it."""
    harness.ledger.producers[STEP] = set()
    harness.facts.steps[STEP] = state(
        harness, roles=needing("requester", "maintainer"), owner_member_id=ANA, requester_member_id=ANA
    )
    org_id = principal(ANA).org_id
    await harness.api.open_step_approval_requests(org_id, STEP)
    harness.facts.steps[STEP] = state(
        harness,
        roles=(RoleApprovals("requester", 0), RoleApprovals("maintainer", 1)),
        owner_member_id=ANA,
        requester_member_id=ANA,
        given_by=frozenset({ANA}),
    )
    opening = await harness.api.step_approval_recorded(org_id, STEP)
    assert opening.nobody
    (notice,) = [i for i in harness.inbox.rows.values() if i.kind is InboxKind.NOTICE]
    assert (notice.member_id, notice.summary) == (
        ANA,
        "No member can approve step 6. Review and approve as maintainer now.",
    )


async def test_a_role_that_nobody_can_give_later_is_told_to_the_owner_as_a_cause_of_its_own(harness: Harness) -> None:
    """Carl, the requester, wrote the report, so from the start nobody may give the requester's approval, and Ben,
    the run's owner, hears it. Once Ana, the only maintainer, gives the first of two maintainer approvals, nobody may
    give the second either: Ben hears that too, once."""
    harness.ledger.producers[STEP] = {CARL}
    harness.facts.steps[STEP] = state(
        harness, roles=(RoleApprovals("requester", 1), RoleApprovals("maintainer", 2)), requester_member_id=CARL
    )
    org_id = principal(ANA).org_id
    await harness.api.open_step_approval_requests(org_id, STEP)
    harness.facts.steps[STEP] = state(
        harness,
        roles=(RoleApprovals("requester", 1), RoleApprovals("maintainer", 1)),
        requester_member_id=CARL,
        given_by=frozenset({ANA}),
    )
    await harness.api.step_approval_recorded(org_id, STEP)
    await harness.api.step_approval_recorded(org_id, STEP)
    notices = [i for i in harness.inbox.rows.values() if i.kind is InboxKind.NOTICE]
    assert [(n.member_id, n.summary) for n in notices] == [
        (BEN, "No member can approve step 6. Review and approve as requester now."),
        (BEN, "No member can approve step 6. Review and approve as requester or maintainer now."),
    ]


# -- answers -----------------------------------------------------------------------------------------------------


async def opened(harness: Harness) -> Request:
    await harness.api.open_step_approval_requests(principal(ANA).org_id, STEP)
    (asked,) = requests(harness)
    return asked


async def test_the_approver_approves_in_the_console_against_checks_and_the_step_hears_of_it(harness: Harness) -> None:
    asked = await opened(harness)
    view = await harness.steps.answer(
        console(ANA), asked.id, text=None, approve=True, evidence=[CHECK], evidence_kind=EvidenceKind.CHECK
    )
    assert (view.request.state, view.request.answer_text) == (RequestState.ANSWERED, None)
    (recorded,) = harness.ledger.approvals
    assert (recorded["verdict"], recorded["evidence"], recorded["run_id"]) == (Verdict.APPROVED, [CHECK], RUN)
    assert recorded["requires_checks"] is True
    (fact,) = harness.answered  # type: ignore[attr-defined]
    assert (fact.step_id, fact.approved, fact.approvals_needed) == (STEP, True, 1)


async def test_an_answer_that_leaves_a_role_nobody_else_can_give_tells_the_owner_which(harness: Harness) -> None:
    """Ana started the run and is the project's only maintainer: her answer in the inbox meets the requester, so
    nobody may give the maintainer's, and she hears it, as after an approval through approveStep."""
    harness.ledger.producers[STEP] = set()
    harness.facts.steps[STEP] = state(
        harness, roles=needing("requester", "maintainer"), owner_member_id=ANA, requester_member_id=ANA
    )
    harness.facts.after[STEP] = state(
        harness,
        roles=(RoleApprovals("requester", 0), RoleApprovals("maintainer", 1)),
        owner_member_id=ANA,
        requester_member_id=ANA,
        given_by=frozenset({ANA}),
    )
    asked = await opened(harness)
    await harness.steps.answer(console(ANA), asked.id, text=None, approve=True, evidence=[CHECK])
    (notice,) = [i for i in harness.inbox.rows.values() if i.kind is InboxKind.NOTICE]
    assert notice.summary == "No member can approve step 6. Review and approve as maintainer now."


async def test_an_answer_the_playbook_runs_would_not_count_is_refused_before_anything_is_recorded(
    harness: Harness,
) -> None:
    """The inbox records an answer only when the playbook runs would count it, by the check approveStep makes: their
    refusal reaches the approver as it is, the ledger records nothing and the request stays open (D861)."""
    asked = await opened(harness)
    refusal = Forbidden(
        "Your approval of step 6 counts already; it still needs 1 approval by contributor from another member.",
        extensions={"missing": ["1 approval by contributor"]},
    )
    harness.facts.refusals[(STEP, ANA)] = refusal
    with pytest.raises(Forbidden) as refused:
        await harness.steps.answer(console(ANA), asked.id, text=None, approve=True, evidence=[CHECK])
    assert refused.value.extensions["missing"] == ["1 approval by contributor"]
    assert (harness.ledger.approvals, harness.requests.rows[asked.id].state) == ([], RequestState.OPEN)


async def test_the_last_approval_withdraws_the_steps_other_requests_and_an_answer_to_one_changes_nothing(
    harness: Harness,
) -> None:
    """AC-285 (in part: request leaves the open inbox): One approval withdraws the step's other requests."""
    harness.ledger.producers[STEP] = set()
    harness.facts.after[STEP] = state(harness, roles=needing("contributor", missing=0), given_by=frozenset({ANA}))
    await harness.api.open_step_approval_requests(principal(ANA).org_id, STEP)
    ana, ben = requests(harness)
    await harness.steps.answer(console(ANA), ana.id, text="Sources hold up.", approve=True, evidence=[CHECK])
    stored = harness.requests.rows[ben.id]
    assert stored.state is RequestState.WITHDRAWN
    withdrawn = [e for e in harness.entries("request.withdrawn") if e.subject_id == str(ben.id)]
    assert withdrawn[0].payload["reason"] == "step_approved"
    with pytest.raises(TransitionNotAllowed):
        await harness.steps.answer(console(BEN), ben.id, text=None, approve=True, evidence=[CHECK])


async def test_a_rejection_needs_a_reason_and_withdraws_the_others_as_the_step_leaves_running(
    harness: Harness,
) -> None:
    harness.ledger.producers[STEP] = set()
    await harness.api.open_step_approval_requests(principal(ANA).org_id, STEP)
    ana, ben = requests(harness)
    with pytest.raises(ValidationFailed) as short:
        await harness.steps.answer(console(ANA), ana.id, text="no", approve=False, evidence=[])
    assert short.value.slug == "reason-required"
    reason = "The market size cites a 2019 source; update it."
    await harness.steps.answer(console(ANA), ana.id, text=reason, approve=False, evidence=[])
    assert harness.ledger.approvals[0]["verdict"] is Verdict.REJECTED
    assert harness.ledger.approvals[0]["reason"] == reason
    assert harness.requests.rows[ben.id].state is RequestState.WITHDRAWN


async def test_only_the_console_or_the_approvers_own_chat_through_the_confirmed_tool_answers(harness: Harness) -> None:
    asked = await opened(harness)
    coding = principal(ANA, agent=BENS_AGENT)
    with pytest.raises(Conflict) as cli:
        await harness.steps.answer(coding, asked.id, text=None, approve=True, evidence=[CHECK])
    assert cli.value.slug is ProblemType.SESSION_NOT_ELIGIBLE
    with pytest.raises(Conflict) as other_session:
        await harness.steps.answer(
            coding, asked.id, text=None, approve=True, evidence=[CHECK], confirmed_tool=True, session_is_own_chat=False
        )
    assert other_session.value.slug is ProblemType.SESSION_NOT_ELIGIBLE
    with pytest.raises(Conflict) as device_chat:
        await harness.steps.answer(
            coding, asked.id, text=None, approve=True, evidence=[CHECK], confirmed_tool=True, session_is_own_chat=True
        )
    assert device_chat.value.slug is ProblemType.SESSION_NOT_ELIGIBLE
    assert harness.requests.rows[asked.id].state is RequestState.OPEN
    view = await harness.steps.answer(
        chat(ANA, agent=BENS_AGENT),
        asked.id,
        text=None,
        approve=True,
        evidence=[CHECK],
        confirmed_tool=True,
        session_is_own_chat=True,
    )
    assert view.request.answered_by_agent_id == BENS_AGENT
    assert harness.ledger.approvals[0]["as_person"] is True


async def test_an_answer_from_the_approvers_chat_session_records_that_session_on_the_approval(harness: Harness) -> None:
    """The answering session reaches the ledger, which records it as the approval's ``approver_session_id`` (the MCP
    tool knows the session from its ``session`` argument; the token names none at ``/mcp``)."""
    asked = await opened(harness)
    handler = AnswerRequestHandler(harness.service, harness.steps, harness.takes, harness.bodies)
    command = AnswerRequest(
        chat(ANA, agent=BENS_AGENT),
        asked.id,
        None,
        approve=True,
        evidence=(CHECK,),
        confirmed_tool=True,
        session_is_own_chat=True,
        session_id=CHAT_SESSION,
    )
    with memory_transactions():
        await handler.do_handle(command)
    assert [approval["session_id"] for approval in harness.ledger.approvals] == [CHAT_SESSION]


async def test_a_producer_answers_self_approval_and_the_request_stays_open(harness: Harness) -> None:
    """AC-283 (in part: only Lea gets a request), AC-80 (in part: the agent session's 403): Self-approval is refused."""
    harness.ledger.producers[STEP] = set()
    await harness.api.open_step_approval_requests(principal(ANA).org_id, STEP)
    harness.ledger.producers[STEP] = {BEN}  # Ben recorded a result in the step meanwhile
    _, ben = requests(harness)
    with pytest.raises(Conflict) as refused:
        await harness.steps.answer(console(BEN), ben.id, text=None, approve=True, evidence=[CHECK])
    assert refused.value.slug is ProblemType.SELF_APPROVAL
    assert harness.requests.rows[ben.id].state is RequestState.OPEN


async def test_a_step_that_requires_no_check_is_approved_against_its_results(harness: Harness) -> None:
    harness.facts.steps[STEP] = state(harness, requires_checks=False)
    asked = await opened(harness)
    await harness.steps.answer(
        console(ANA), asked.id, text=None, approve=True, evidence=[REPORT], evidence_kind=EvidenceKind.RESULT
    )
    assert (harness.ledger.approvals[0]["evidence_kind"], harness.ledger.approvals[0]["requires_checks"]) == (
        EvidenceKind.RESULT,
        False,
    )


# -- withdrawals and due times -----------------------------------------------------------------------------------


async def test_a_step_that_leaves_running_withdraws_its_requests(harness: Harness) -> None:
    asked = await opened(harness)
    assert await harness.api.withdraw_step_approval_requests(principal(ANA).org_id, STEP) == 1
    assert harness.requests.rows[asked.id].state is RequestState.WITHDRAWN
    (entry,) = harness.entries("request.withdrawn")
    assert entry.payload == {"by": None, "reason": "step_left_running"}


async def test_an_approver_who_loses_the_role_has_the_request_withdrawn(harness: Harness) -> None:
    harness.ledger.producers[STEP] = set()
    await harness.api.open_step_approval_requests(principal(ANA).org_id, STEP)
    _, ben = requests(harness)
    harness.facts.steps[STEP] = state(harness, roles=needing("maintainer"))  # only Ana, the team's lead, holds it
    await harness.api.on_project_access_changed(ProjectAccessChanged(principal(ANA).org_id, harness.project))
    assert harness.requests.rows[ben.id].state is RequestState.WITHDRAWN
    (entry,) = harness.entries("request.withdrawn")
    assert (entry.subject_id, entry.payload["reason"]) == (str(ben.id), "approver_ineligible")
    assert [r.state for r in requests(harness)] == [RequestState.OPEN, RequestState.WITHDRAWN]


async def test_past_its_due_time_a_step_approval_stays_open_while_the_step_runs_and_the_owner_hears_once(
    harness: Harness,
) -> None:
    asked = await opened(harness)
    harness.clock.advance(minutes=60 * 25)
    org = principal(ANA).org_id
    assert await harness.api.expire_due(org) == 0
    assert await harness.api.expire_due(org) == 0
    assert harness.requests.rows[asked.id].state is RequestState.OPEN
    overdue = [i for i in harness.inbox.rows.values() if i.kind is InboxKind.NOTICE]
    assert [(n.member_id, n.ref_id) for n in overdue] == [(BEN, encode("req", asked.id))]
    harness.facts.steps[STEP] = state(harness, running=False)
    assert await harness.api.expire_due(org) == 1
    assert harness.requests.rows[asked.id].state is RequestState.WITHDRAWN
