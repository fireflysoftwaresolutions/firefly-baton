"""``Step.approvals`` of ``getRun`` through the whole server on PostgreSQL 17 (the console's Run view, D94): the
ledger's approvals of the run's steps, oldest first, read for every step at once.

The server is the MCP suite's running application (every bean, real tokens, the database clock), so the run view's
ledger gateway, the ledger's approvals table and the reference book are the server's own.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.execution.application.runs import RunService
from baton_server.execution.domain.work import RunMode, Step
from baton_server.identity.application.authentication import Authenticator
from baton_server.ledger.application.api import LedgerApi, Verdict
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
