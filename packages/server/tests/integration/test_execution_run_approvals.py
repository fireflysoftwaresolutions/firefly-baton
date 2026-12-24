"""``Step.approvals`` of ``getRun`` through the whole server on PostgreSQL 17 (the console's Run view, D94): the
ledger's approvals of the run's steps, oldest first, read for every step at once.

The server is the MCP suite's running application (every bean, real tokens, the database clock), so the run view's
ledger gateway, the ledger's approvals table and the reference book are the server's own.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.execution.application.runs import RunService
from baton_server.execution.domain.work import RunMode, Step
from baton_server.identity.application.authentication import Authenticator
from baton_server.ledger.application.api import LedgerApi, Verdict
from baton_server.portfolio.application.services import PortfolioService
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
    start_session,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def let_agents_approve(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    kind_of_work: str,
) -> None:
    """Ana, who leads the project's team and signed in to the console a minute ago, lets agents approve
    ``kind_of_work`` in the project's policy."""
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'lead')",
            organization.id,
            organization.team_id,
            organization.member_id,
        )
    ana = Principal(
        org_id=organization.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset(Scope) - {Scope.ADMIN},
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=organization.member_id,
        console_session_id=uuid.uuid4(),
        org_role=OrgRole.MEMBER,
        step_up_until=dt.datetime.now(dt.UTC) + dt.timedelta(minutes=14),
    )
    portfolio = application.bean(PortfolioService)
    read = await application.in_unit(
        organization.id, organization.member_id, lambda: portfolio.project_policy(ana, organization.project_id)
    )
    await application.in_unit(
        organization.id,
        organization.member_id,
        lambda: portfolio.put_project_policy(
            ana,
            organization.project_id,
            {
                "approvals": {
                    "agent_approvals_for": [kind_of_work],
                    "single_member_self_approval": True,
                    "plan_approvers": "maintainers",
                }
            },
            reason="Agents approve research steps",
            based_on=read.version.version,
        ),
    )


def once(name: str) -> dict[str, str]:
    """The headers of a write retried safely under ``name``."""
    return {"Idempotency-Key": name.replace(" ", "-")}


async def test_a_runs_steps_show_their_approvals_oldest_first_and_an_unanswered_step_none(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
    start_session: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    token = await issue(organization)
    session_id = await start_session(token, organization)
    ana = await application.bean(Authenticator).authenticate_bearer(token, "req-run-approvals")
    runs = application.bean(RunService)
    steps = (Step(uuid.uuid4(), 0, "Collect the sources"), Step(uuid.uuid4(), 1, "Draft the summary"))
    run = await application.in_unit(
        organization.id,
        organization.member_id,
        lambda: runs.start_run(
            ana,
            goal="Market study of heat pumps",
            mode=RunMode.AUTO,
            kind_of_work="research",
            estimate_minutes=60,
            project_id=None,
            session_id=session_id,
            steps=steps,
        ),
    )
    sources = run.steps[0].id
    ben = await add_member(baton, organization, "Ben")
    reviewer = await application.bean(Authenticator).authenticate_bearer(
        await issue(organization, member=ben), "req-run-approvals"
    )
    ledger = application.bean(LedgerApi)

    async def answer(verdict: Verdict, reason: str) -> str:
        body = await application.in_unit(
            organization.id,
            ben.member_id,
            lambda: ledger.approve_step(
                reviewer,
                step_id=sources,
                run_id=run.id,
                project_id=None,
                kind_of_work="research",
                producer_member_id=organization.member_id,
                producer_session_id=session_id,
                verdict=verdict,
                reason=reason,
            ),
        )
        return str(body["id"])

    rejected = await answer(Verdict.REJECTED, "Two of the sources are paywalled summaries")
    approved = await answer(Verdict.APPROVED, "The primary sources are cited now")

    async with http(token) as client:
        read = await client.get(f"{application.url}/v1/runs/{encode('run', run.id)}")
    assert read.status_code == 200, read.text
    shown = [[(a["id"], a["verdict"]) for a in step["approvals"]] for step in read.json()["steps"]]
    assert shown == [[(rejected, "rejected"), (approved, "approved")], []]
    assert read.json()["steps"][0]["approvals"][0]["approver"]["member"]["id"] == encode("mbr", ben.member_id)


async def test_a_step_is_approved_over_http_against_a_check_and_its_results_are_read_as_results(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
    start_session: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    """approveStep names checks (``chk_``), or the step's results (``res_``) where the step requires no check (D124),
    one kind per approval: Cara approves Ana's report step against Ben's peer review of it; the report itself is read
    as a result, which a research step that requires checks refuses; both kinds at once are refused."""
    token = await issue(organization)
    session_id = await start_session(token, organization, project_id=organization.project_id)
    ana = await application.bean(Authenticator).authenticate_bearer(token, "req-run-approvals")
    runs = application.bean(RunService)
    run = await application.in_unit(
        organization.id,
        organization.member_id,
        lambda: runs.start_run(
            ana,
            goal="EU market study",
            mode=RunMode.AUTO,
            kind_of_work="research",
            estimate_minutes=60,
            project_id=organization.project_id,
            session_id=session_id,
            steps=(Step(uuid.uuid4(), 0, "Write the report"),),
        ),
    )
    await let_agents_approve(baton, application, organization, "research")
    url = f"{application.url}/v1"
    step = f"{url}/runs/{encode('run', run.id)}/steps/{encode('stp', run.steps[0].id)}"
    ben = await issue(organization, member=await add_member(baton, organization, "Ben"))
    cara = await issue(organization, member=await add_member(baton, organization, "Cara"))
    details = {
        "uri": "https://docs.acme.example/market-study-eu/report.docx",
        "document_version_id": "v2",
        "content_hash": "c" * 64,
    }
    async with http(token) as rest:
        started = await rest.post(f"{step}/transitions", json={"event": "start"}, headers=once("start"))
        assert started.status_code == 200, started.text
        report = await rest.post(
            f"{url}/results",
            json={
                "kind": "report",
                "project": encode("prj", organization.project_id),
                "details": details,
                "step": encode("stp", run.steps[0].id),
            },
            headers=once("report"),
        )
        assert report.status_code == 201, report.text
    async with http(ben) as rest:
        review = await rest.post(
            f"{url}/results/{report.json()['id']}/checks",
            json={"kind": "peer_review", "outcome": "passed", "evidence": {"criteria_checked": ["each figure cited"]}},
            headers=once("review"),
        )
        assert review.status_code == 201, review.text
    async with http(token) as rest:
        closed = await rest.post(
            f"{step}/transitions",
            json={"event": "close", "glyph": "✓", "text": "The report is written."},
            headers=once("close"),
        )
        assert closed.status_code == 200, closed.text
    async with http(cara) as rest:
        answers = []
        for name, evidence in (
            ("by check", [review.json()["id"]]),
            ("by result", [report.json()["id"]]),
            ("by both", [review.json()["id"], report.json()["id"]]),
        ):
            answers.append(await rest.post(f"{step}:approve", json={"evidence": evidence}, headers=once(name)))
    checked, result, both = answers
    assert checked.status_code == 201, checked.text
    assert checked.json()["evidence"] == [review.json()["id"]]
    assert result.status_code == 422, result.text
    assert result.json()["detail"] == "this step requires checks: name the checks it relies on"
    assert both.status_code == 422, both.text
    assert [error["pointer"] for error in both.json()["errors"]] == ["/evidence"]
