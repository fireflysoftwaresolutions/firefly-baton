"""Step approvals through the whole server on PostgreSQL 17 (R37.9, R37.10, R37.12, R37.13, D124, D127): who is
asked, what an approval names as its evidence, what one approval does to the step's other requests, a request past
its due time, a rejection that sends the run back, and a step nobody may approve.

The organization's admin publishes a playbook whose steps wait for the approvals each test names; Ana, who leads the
project's team and so maintains it, starts the run and closes its steps. Lea and Cara maintain the project by a
grant.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from baton_protocol.problems import ProblemType
from baton_server.execution.application.runs import RunService
from baton_server.identity.application.device_login import ADMIN_SCOPES
from baton_server.identity.domain.tokens import TokenKind
from baton_server.inbox.application.step_approvals import StepApprovalService
from baton_server.ledger.application.api import EvidenceKind
from baton_server.shared.kernel.errors import Conflict, ValidationFailed
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_execution_as_of import session_in_project
from packages.server.tests.integration.test_step_approval_follow_up import (
    asked,
    granted_maintainer,
    in_console,
    in_team,
    notices,
    posted,
)
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Member,
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http
from packages.server.tests.mcp.test_live_board_snapshot import call

pytestmark = pytest.mark.asyncio(loop_scope="module")

REASON = "A study is signed off before it goes out"


def write_and_approve(
    key: str, *approvals: tuple[int, str], checks: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """A two-step playbook: "write the report", then "approve", which waits for ``approvals`` (each a count and a
    role) and, with ``checks``, for those checks of the report; a rejection sends the run back to the writing."""
    return {
        "title": f"Write and approve ({key})",
        "description": "A report is written, then approved.",
        "item_type": None,
        "inputs": [],
        "start": "write",
        "steps": [
            {
                "key": "write",
                "name": "Write the report",
                "performer": {"role": "contributor"},
                "optional": False,
                "instances": "one",
                "entry_criteria": [],
                "inputs": [],
                "results": [],
                "checks": [],
                "approvals": [],
                "exit_criteria": [],
                "outcomes": ["done"],
                "transitions": [{"on": "done", "to": "approve"}],
            },
            {
                "key": "approve",
                "name": "Approve",
                "performer": {"role": "contributor"},
                "optional": False,
                "instances": "one",
                "entry_criteria": [],
                "inputs": [],
                "results": [],
                "checks": checks or [],
                "approvals": [{"count": count, "role": role} for count, role in approvals],
                "exit_criteria": [{"type": "approvals_given"}],
                "outcomes": ["approved", "changes_requested"],
                "transitions": [{"on": "approved", "to": "end"}, {"on": "changes_requested", "to": "write"}],
            },
        ],
    }


class Run:
    """A run of a published playbook, driven by Ana's token over HTTP."""

    def __init__(self, running: Running, token: str, run: dict[str, Any], project: str) -> None:
        self.running, self.token, self.id, self.project = running, token, run["id"], project
        self.write, self.approve = run["steps"][0]["id"], run["steps"][1]["id"]

    async def move(self, step: str, body: dict[str, Any]) -> dict[str, Any]:
        async with http(self.token) as rest:
            return await posted(rest, f"{self.running.url}/v1/runs/{self.id}/steps/{step}/transitions", body)

    async def report(self, step: str, version: str) -> str:
        """Ana's agent records the report's document ``version`` as a result of ``step``, one document per run (the
        ledger keeps one result per document version); answers its id."""
        details = {
            "uri": f"https://docs.acme.example/market-study-eu/{self.id}/report.docx",
            "document_version_id": version,
            "content_hash": "c" * 64,
        }
        async with http(self.token) as rest:
            recorded = await posted(
                rest,
                f"{self.running.url}/v1/results",
                {"kind": "report", "project": self.project, "details": details, "step": step},
            )
        return str(recorded["id"])

    async def read(self) -> dict[str, Any]:
        async with http(self.token) as rest:
            got = await rest.get(f"{self.running.url}/v1/runs/{self.id}")
        assert got.status_code == 200, got.text
        return dict(got.json())

    async def step(self, step: str) -> dict[str, Any]:
        return next(found for found in (await self.read())["steps"] if found["id"] == step)


async def started(
    running: Running,
    org: Organization,
    tokens: Callable[..., Any],
    key: str,
    *approvals: tuple[int, str],
    checks: list[dict[str, Any]] | None = None,
) -> Run:
    """The admin publishes the playbook ``key``; Ana starts a run of it in her Claude Code session."""
    admin, ana = await tokens(org, kind=TokenKind.ADMIN, scopes=ADMIN_SCOPES), await tokens(org)
    url, project = running.url, encode("prj", org.project_id)
    document = write_and_approve(key, *approvals, checks=checks)
    async with http(admin) as rest:
        await posted(rest, f"{url}/v1/schemas/playbook/{key}/versions", {"document": document, "reason": REASON})
    async with http(ana) as rest:
        session = await session_in_project(running, ana, org)
        run = await posted(rest, f"{url}/v1/playbooks/org/{key}:start", {"project": project, "session": session})
    return Run(running, ana, run, project)


async def written_and_waiting(run: Run, *, report_in: str | None = "write") -> str:
    """Ana writes the report and closes the writing; then she starts "approve" and closes it, so it waits for its
    approvals. The report is a result of the step ``report_in`` names, or of none; answers its id."""
    await run.move(run.write, {"event": "start"})
    report = await run.report(run.write, "v2") if report_in == "write" else ""
    await run.move(run.write, {"event": "close", "glyph": "✓", "text": "The report is written."})
    await run.move(run.approve, {"event": "start"})
    if report_in == "approve":
        report = await run.report(run.approve, "v2")
    closed = await run.move(run.approve, {"event": "close", "glyph": "✓", "text": "Ready for approval."})
    assert closed["state"] == "running", closed
    return report


async def approve_through_the_api(
    running: Running,
    org: Organization,
    member_id: uuid.UUID,
    run: Run,
    evidence: tuple[uuid.UUID, ...] = (),
    evidence_kind: EvidenceKind = EvidenceKind.CHECK,
) -> Any:
    """``member_id`` approves "approve" through approveStep, from the console."""
    runs = running.bean(RunService)
    return await running.in_unit(
        org.id,
        member_id,
        lambda: runs.approve_step(
            in_console(org, member_id),
            decode(run.id, "run"),
            decode(run.approve, "stp"),
            evidence=evidence,
            evidence_kind=evidence_kind,
            reason=None,
            covers_version=None,
            session_id=None,
        ),
    )


async def answer(
    running: Running,
    org: Organization,
    member_id: uuid.UUID,
    request: dict[str, Any],
    *,
    approve: bool = True,
    text: str | None = None,
    evidence: list[uuid.UUID] | None = None,
    evidence_kind: EvidenceKind = EvidenceKind.CHECK,
) -> Any:
    """``member_id`` answers their step approval request in the console inbox."""
    steps = running.bean(StepApprovalService)
    return await running.in_unit(
        org.id,
        member_id,
        lambda: steps.answer(
            in_console(org, member_id),
            decode(request["id"], "req"),
            text=text,
            approve=approve,
            evidence=evidence or [],
            evidence_kind=evidence_kind,
        ),
    )


async def maintainer(baton: Any, org: Organization, tokens: Callable[..., Any], name: str) -> tuple[Member, str]:
    """``name`` maintains the project by a grant; answers the member and their token."""
    member = await add_member(baton, org, name)
    await granted_maintainer(baton, org, member.member_id)
    return member, await tokens(org, member=member)


async def approvals_of(baton: Any, org: Organization, step: str) -> list[tuple[str, list[str]]]:
    """The ledger's approvals of the step, oldest first: each verdict and the evidence it names."""
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT verdict, evidence_check_ids, evidence_result_ids FROM approvals "
            "WHERE org_id = $1 AND target_id = $2 ORDER BY created_at",
            org.id,
            decode(step, "stp"),
        )
    return [
        (row["verdict"], [str(i) for i in (row["evidence_result_ids"] or row["evidence_check_ids"] or [])])
        for row in rows
    ]


async def test_the_producer_of_what_a_step_approves_is_not_asked_and_her_own_approval_is_refused(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-283 (R37.9, R33.6): "approve" needs 1 approval by a maintainer; the maintainers are Lea and Ana, and Ana's
    agent wrote the report the step closes with. Once its other exit criteria are met only Lea is asked, and Ana's
    own approval through approveStep is refused as a self-approval and records nothing."""
    await in_team(baton, organization, organization.member_id, "lead")
    _, lea = await maintainer(baton, organization, issue, "Lea")
    run = await started(application, organization, issue, "producer-not-asked", (1, "maintainer"))
    await written_and_waiting(run, report_in="approve")

    assert (len(await asked(application, lea, run.approve)), await asked(application, run.token, run.approve)) == (
        1,
        [],
    )
    with pytest.raises(Conflict) as refused:
        await approve_through_the_api(application, organization, organization.member_id, run)
    assert refused.value.slug is ProblemType.SELF_APPROVAL
    assert await approvals_of(baton, organization, run.approve) == []
    assert (await run.step(run.approve))["state"] == "running"


async def test_an_approval_of_a_step_without_a_check_names_the_results_it_covers(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-284 (in part: an approval naming none of a required check is not refused): "approve" needs 1 approval by a
    maintainer and no check, and produced the report's document version v2: Lea's approval of her request names v2 as
    its evidence and closes the step."""
    await in_team(baton, organization, organization.member_id, "member")
    lea_member, lea = await maintainer(baton, organization, issue, "Lea")
    run = await started(application, organization, issue, "no-check", (1, "maintainer"))
    report = await written_and_waiting(run, report_in="approve")
    (request,) = await asked(application, lea, run.approve)

    await answer(
        application,
        organization,
        lea_member.member_id,
        request,
        evidence=[decode(report, "res")],
        evidence_kind=EvidenceKind.RESULT,
    )
    assert await approvals_of(baton, organization, run.approve) == [("approved", [str(decode(report, "res"))])]
    closed = await run.step(run.approve)
    assert (closed["state"], closed["outcome"]) == ("done", "approved")


async def checked_and_waiting(
    running: Running, org: Organization, tokens: Callable[..., Any], baton: Any, key: str
) -> Run:
    """A run whose "approve" requires a peer review of the report: Ben reviews Ana's report v2, and the step waits for
    its approval."""
    peer_review = [{"kind": "peer_review", "on": "report", "min": 1}]
    run = await started(running, org, tokens, key, (1, "maintainer"), checks=peer_review)
    _, ben = await maintainer(baton, org, tokens, "Ben")
    await run.move(run.write, {"event": "start"})
    await run.move(run.write, {"event": "close", "glyph": "✓", "text": "The report is written."})
    await run.move(run.approve, {"event": "start"})
    report = await run.report(run.approve, "v2")
    async with http(ben) as rest:
        await posted(
            rest,
            f"{running.url}/v1/results/{report}/checks",
            {"kind": "peer_review", "outcome": "passed", "evidence": {"criteria_checked": ["each figure cited"]}},
        )
    await run.move(run.approve, {"event": "close", "glyph": "✓", "text": "Ready for approval.", "results": [report]})
    return run


async def test_an_approval_naming_none_of_the_checks_a_step_requires_is_refused_naming_the_check(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-284: An approval of a step without a check names the results it covers: "approve" requires a peer review of
    the report, and Lea's approval naming none of its checks, in her inbox or through approveStep, is refused naming
    the peer review; nothing is recorded and the step still waits."""
    await in_team(baton, organization, organization.member_id, "member")
    lea_member, lea = await maintainer(baton, organization, issue, "Lea")
    run = await checked_and_waiting(application, organization, issue, baton, "needs-check")
    (request,) = await asked(application, lea, run.approve)

    with pytest.raises(ValidationFailed) as in_inbox:
        await answer(application, organization, lea_member.member_id, request)
    with pytest.raises(ValidationFailed) as through_the_api:
        await approve_through_the_api(application, organization, lea_member.member_id, run)

    for refused in (in_inbox, through_the_api):
        assert refused.value.extensions["errors"] == [
            {"pointer": "/evidence", "message": "this step requires a peer_review check: name the checks it relies on"}
        ]
    assert await approvals_of(baton, organization, run.approve) == []
    assert (await run.step(run.approve))["state"] == "running"


async def open_inbox(running: Running, token: str) -> list[dict[str, Any]]:
    """The token's member's open inbox (the items not done), every kind."""
    async with http(token) as rest:
        got = await rest.get(f"{running.url}/v1/inbox", params={"done": "false"})
    assert got.status_code == 200, got.text
    return list(got.json()["items"])


async def test_one_approval_closes_the_step_and_withdraws_its_other_request_whose_answer_changes_nothing(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-285 (R37.10): "approve" needs 1 approval by a maintainer, and Lea and Cara, both maintainers, each have its
    request. Cara approves hers: her approval is recorded and closes the step; Lea's request is withdrawn and leaves
    her open inbox, and her answer a moment later is refused and records nothing."""
    await in_team(baton, organization, organization.member_id, "member")
    lea_member, lea = await maintainer(baton, organization, issue, "Lea")
    cara_member, cara = await maintainer(baton, organization, issue, "Cara")
    run = await started(application, organization, issue, "one-approval", (1, "maintainer"))
    await written_and_waiting(run, report_in=None)
    (leas,) = await asked(application, lea, run.approve)
    (caras,) = await asked(application, cara, run.approve)
    assert [i["ref"] for i in await open_inbox(application, lea) if i["kind"] == "approval"] == [f"step:{run.approve}"]

    await answer(application, organization, cara_member.member_id, caras, text="The figures hold up.")
    closed = await run.step(run.approve)
    assert (closed["state"], closed["outcome"]) == ("done", "approved")
    assert await asked(application, lea, run.approve) == []
    assert [i for i in await open_inbox(application, lea) if i["kind"] == "approval"] == []
    with pytest.raises(Conflict) as late:
        await answer(application, organization, lea_member.member_id, leas)
    assert late.value.slug is ProblemType.TRANSITION_NOT_ALLOWED
    assert await approvals_of(baton, organization, run.approve) == [("approved", [])]


async def test_a_request_past_its_due_time_stays_open_the_owner_hears_once_and_a_late_approval_closes_the_step(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-286 (R37.12, D123): Lea's request is due 24 hours after it opens, and the run belongs to Ana. Once its due
    time has passed the sweeper leaves it open and Ana has one inbox notice, however often it sweeps; Lea's approval
    after that is recorded and closes the step."""
    await in_team(baton, organization, organization.member_id, "member")
    lea_member, lea = await maintainer(baton, organization, issue, "Lea")
    run = await started(application, organization, issue, "overdue", (1, "maintainer"))
    await written_and_waiting(run, report_in=None)
    (request,) = await asked(application, lea, run.approve)
    request_id = decode(request["id"], "req")
    async with baton.transaction("baton_app", organization.id) as connection:
        opened = await connection.fetchrow(
            "SELECT created_at, due_at FROM requests WHERE org_id = $1 AND id = $2", organization.id, request_id
        )
        assert opened["due_at"] - opened["created_at"] == dt.timedelta(hours=24)
        await connection.execute(  # Tuesday 09:00 has passed: the due time is two hours behind the clock
            "UPDATE requests SET due_at = now() - interval '2 hours' WHERE org_id = $1 AND id = $2",
            organization.id,
            request_id,
        )
    steps = application.bean(StepApprovalService)
    for _ in range(2):
        assert await application.in_unit(organization.id, None, lambda: steps.sweep(organization.id)) == 0
    assert [found["id"] for found in await asked(application, lea, run.approve)] == [request["id"]]
    assert await notices(application, run.token) == [
        "The approval of step 2. Approve is past its due time and still open."
    ]

    await answer(application, organization, lea_member.member_id, request)
    assert await approvals_of(baton, organization, run.approve) == [("approved", [])]
    closed = await run.step(run.approve)
    assert (closed["state"], closed["outcome"]) == ("done", "approved")


async def test_a_step_nobody_may_approve_opens_no_request_says_so_and_refuses_the_producers_approval(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-288 (R37.13, D121): Ana started the analysis, whose "approve" needs 1 approval by the requester, and her
    agent wrote the report the step approves. baton opens no request; the Run view and baton_run name the requester
    and say no member can approve now; Ana has one inbox notice; her approval through approveStep is refused as a
    self-approval."""
    await in_team(baton, organization, organization.member_id, "member")
    run = await started(application, organization, issue, "nobody-approves", (1, "requester"))
    await written_and_waiting(run, report_in="approve")

    async with baton.transaction("baton_app", organization.id) as connection:
        opened = await connection.fetchval(
            "SELECT count(*) FROM requests WHERE org_id = $1 AND subject_ref = $2",
            organization.id,
            f"step:{run.approve}",
        )
    assert opened == 0
    nobody = {"type": "approval", "detail": "1 approval by requester: no member can give it now"}
    assert nobody in (await run.step(run.approve))["needs"]
    shown = await call(application, run.token, "baton_run", {"run": run.id})
    assert nobody in next(found for found in shown["steps"] if found["id"] == run.approve)["needs"]
    assert await notices(application, run.token) == ["No member can approve step 2. Approve as requester now."]
    with pytest.raises(Conflict) as refused:
        await approve_through_the_api(application, organization, organization.member_id, run)
    assert refused.value.slug is ProblemType.SELF_APPROVAL


async def test_a_rejection_sends_the_run_back_with_its_reason_and_a_short_reason_changes_nothing(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-277 (R37.10): Lea's request to approve the report is open. Her rejection with a reason of 9 characters is
    refused and changes nothing; with "The DE figure must be checked against the new fee table." the step closes as
    changes requested, the run goes back to "Write the report", and its assignee, Ana, sees Lea's reason."""
    await in_team(baton, organization, organization.member_id, "member")
    lea_member, lea = await maintainer(baton, organization, issue, "Lea")
    run = await started(application, organization, issue, "rejection", (1, "maintainer"))
    await written_and_waiting(run, report_in=None)
    (request,) = await asked(application, lea, run.approve)

    with pytest.raises(ValidationFailed) as short:
        await answer(application, organization, lea_member.member_id, request, approve=False, text="Too vague")
    assert short.value.slug == "reason-required"
    assert (await approvals_of(baton, organization, run.approve), (await run.step(run.approve))["state"]) == (
        [],
        "running",
    )
    reason = "The DE figure must be checked against the new fee table."
    await answer(application, organization, lea_member.member_id, request, approve=False, text=reason)
    writing, approving = (await run.read())["steps"]  # as Ana, the writing's assignee, reads the run
    assert (approving["state"], approving["outcome"]) == ("done", "changes_requested")
    assert (writing["state"], writing["assignee"]["member"]["id"]) == ("pending", encode("mbr", organization.member_id))
    (rejection,) = approving["approvals"]
    assert (rejection["verdict"], rejection["reason"]["text"]) == ("rejected", reason)
    assert await asked(application, lea, run.approve) == []
