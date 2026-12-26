"""A claim grant and a result that checkpoint a step of a run in another journal chain, through the whole server on
PostgreSQL 17 (ADR 0037 decision 4, R52.7).

The checkpoint observer journals ``step.checkpointed`` inside the cause's unit, after the cause's chain head is
locked: a claim granted or a result recorded in a project's chain checkpoints a step of a run in the organization's
chain, so the unit locks the project's head, then the organization's. A unit that locks them the other way round at
the same moment (a device-compromise revocation journals in the organization's chain, then ends sessions and releases
their claims in the project) closes a cycle. PostgreSQL breaks it by aborting one unit with ``40P01``, and the
request's unit is run again (``retry_transient``): the cause and its checkpoint commit together, once.

The other unit stands for the revocation: it holds the organization's head until the request waits for it, then asks
for the project's head, and waits long enough (its own ``deadlock_timeout``) that the request is the one aborted.
Once it holds the project's head, nothing of the request has committed: its first run was aborted, not finished.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

import httpx2
import pytest

from baton_protocol.ids import encode
from baton_server.execution.application.runs import RunService
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.execution.domain.work import RunMode, Step
from baton_server.identity.application.authentication import Authenticator
from baton_server.identity.domain.tokens import TokenKind
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

SHA = "4f6a1c2e9b7d3a5f8c0e1b2d4a6c8e0f1a3b5c7d"


@dataclass(frozen=True)
class Crossing:
    """A session of the project that runs a step of a run in the organization's chain."""

    token: str
    session_id: uuid.UUID
    run_id: uuid.UUID
    step_id: uuid.UUID


async def caller(application: Running, token: str) -> Principal:  # noqa: F811 - the running server's fixture
    return await application.bean(Authenticator).authenticate_bearer(token, "req-checkpoint-deadlock")


async def session_in(
    application: Running,  # noqa: F811 - the running server's fixture
    org: Organization,
    device: str,
    project_id: uuid.UUID | None,
) -> uuid.UUID:
    sessions = application.bean(SessionService)
    principal = await caller(application, device)
    request = SessionStartRequest(host_kind="claude-code", host_session_id=uuid.uuid4().hex, project_id=project_id)
    begun = await application.in_unit(org.id, principal.member_id, lambda: sessions.start(principal, request))
    return begun.session.id


async def crossing(application: Running, org: Organization, issue: Callable[..., Any]) -> Crossing:  # noqa: F811
    """The run is started by a session in no project, so it is the organization's; a session of the project then
    starts its step, so the step runs in that session."""
    device = await issue(org)
    runs = application.bean(RunService)
    projectless = await session_in(application, org, device, None)
    owner = await caller(application, await issue(org, kind=TokenKind.SESSION, session_id=projectless))
    run = await application.in_unit(
        org.id,
        org.member_id,
        lambda: runs.start_run(
            owner,
            goal="Survey the grid operators",
            mode=RunMode.AUTO,
            kind_of_work="research",
            estimate_minutes=30,
            project_id=None,
            session_id=None,
            steps=[Step(uuid.uuid4(), 0, "survey")],
        ),
    )
    assert run.project_id is None  # the organization's chain
    session_id = await session_in(application, org, device, org.project_id)
    token = await issue(org, kind=TokenKind.SESSION, session_id=session_id)
    worker = await caller(application, token)
    step_id = run.steps[0].id
    await application.in_unit(org.id, org.member_id, lambda: runs.transition_step(worker, run.id, step_id, "start"))
    return Crossing(token, session_id, run.id, step_id)


async def chain_of(baton: Any, org: Organization, project_id: uuid.UUID | None) -> uuid.UUID:
    async with baton.connect() as connection:
        if project_id is None:
            found = await connection.fetchval(
                "SELECT id FROM baton.journal_chains WHERE org_id = $1 AND kind = 'organization'", org.id
            )
        else:
            found = await connection.fetchval(
                "SELECT id FROM baton.journal_chains WHERE org_id = $1 AND project_id = $2", org.id, project_id
            )
    assert isinstance(found, uuid.UUID)
    return found


async def waiting_on_a_lock(baton: Any) -> None:
    async with baton.connect() as observer:
        for _ in range(5000):
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock' "
                "AND usename = 'baton_app'"
            ):
                return
    raise AssertionError("the request never waited for the organization's chain head")


async def against_the_revocation_order(
    baton: Any, org: Organization, send: Callable[[], Coroutine[Any, Any, httpx2.Response]], cause: str
) -> tuple[httpx2.Response, int]:
    """``send`` while another unit locks the organization's head, then the project's: the request's answer and how
    many ``cause`` entries had committed when the other unit got the project's head."""
    organization_chain = await chain_of(baton, org, None)
    project_chain = await chain_of(baton, org, org.project_id)
    holding, let_go = asyncio.Event(), asyncio.Event()

    async def revocation() -> int:
        async with baton.connect() as connection, connection.transaction():
            await connection.execute("SET LOCAL deadlock_timeout = '30s'")  # the request is the one PostgreSQL aborts
            lock = "SELECT seq FROM baton.journal_heads WHERE org_id = $1 AND chain_id = $2 FOR UPDATE"
            await connection.fetchval(lock, org.id, organization_chain)
            holding.set()
            await let_go.wait()
            await connection.fetchval(lock, org.id, project_chain)  # waits for the request, which holds it
            committed = await connection.fetchval(
                "SELECT count(*) FROM baton.journal_entries WHERE org_id = $1 AND type = $2", org.id, cause
            )
            return int(committed)

    other = asyncio.create_task(revocation())
    await holding.wait()
    request = asyncio.create_task(send())
    await waiting_on_a_lock(baton)  # the request holds the project's head and waits for the organization's
    let_go.set()
    committed_then = await other
    return await request, committed_then


async def checkpoints(baton: Any, org: Organization, step_id: uuid.UUID, cause: str) -> list[uuid.UUID]:
    """The chains of the step's checkpoints of ``cause``."""
    async with baton.connect() as connection:
        rows = await connection.fetch(
            "SELECT chain_id FROM baton.journal_entries WHERE org_id = $1 AND type = 'step.checkpointed' "
            "AND subject_id = $2 AND payload->>'cause' = $3 ORDER BY seq",
            org.id,
            str(step_id),
            cause,
        )
    return [row["chain_id"] for row in rows]


async def test_a_claim_grant_that_checkpoints_a_step_in_another_chain_survives_the_deadlock_and_commits_once(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    work = await crossing(application, organization, issue)
    claim = {
        "resource": {"kind": "path", "source": encode("src", organization.source_id), "patterns": ["chapters/**"]},
        "mode": "exclusive",
    }

    async def grant() -> httpx2.Response:
        async with http(work.token) as client:
            return await client.post(f"{application.url}/v1/claims", json=claim)

    answer, committed_then = await against_the_revocation_order(baton, organization, grant, "claim.granted")

    assert answer.status_code == 200, answer.text
    assert answer.json()["outcome"] == "granted"
    assert committed_then == 0  # the request's first run was aborted (40P01), so the grant committed on its retry
    assert await checkpoints(baton, organization, work.step_id, "claim") == [await chain_of(baton, organization, None)]


async def test_a_result_that_checkpoints_a_step_in_another_chain_survives_the_deadlock_and_commits_once(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    work = await crossing(application, organization, issue)
    result = {
        "kind": "commit",
        "details": {"repository": encode("src", organization.source_id), "sha": SHA, "branch": "main"},
        "project": encode("prj", organization.project_id),
        "step": encode("stp", work.step_id),
    }

    async def record() -> httpx2.Response:
        async with http(work.token) as client:
            return await client.post(f"{application.url}/v1/results", json=result)

    answer, committed_then = await against_the_revocation_order(baton, organization, record, "result.recorded")

    assert answer.status_code == 201, answer.text
    assert committed_then == 0
    assert await checkpoints(baton, organization, work.step_id, "result") == [await chain_of(baton, organization, None)]
