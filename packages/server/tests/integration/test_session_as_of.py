"""A session read as of a past position, on PostgreSQL 17 with row-level security (getSession ``as_of``, ADR 0036):
the session, its live lanes, its latest status block and its live run as they stood then, beside the same read now.

A desk researcher's session: a reviewer lane and a first status, then a second status, the lane ended and the session
ended; the other contexts are the in-memory gateways of the services test."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from pyfly.context import ApplicationContext

from baton_protocol.ids import encode
from baton_server.execution.adapters.persistence.execution import (
    SqlActivities,
    SqlLanes,
    SqlRuns,
    SqlSessions,
    SqlStatusBlocks,
)
from baton_server.execution.application.commands import GetSession
from baton_server.execution.application.handlers import GetSessionHandler
from baton_server.execution.application.ports import SessionProject
from baton_server.execution.application.views import Representations
from baton_server.execution.domain.sessions import EndReason, LaneOutcome
from baton_server.execution.domain.work import RunMode, Step
from baton_server.journal.adapters.persistence import JournalRepository
from baton_server.journal.adapters.persistence.positions import SqlPositions
from baton_server.journal.application.api import Journal
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.test_claim_reads_live import path_claim
from packages.server.tests.integration.test_execution_repositories import work_item
from packages.server.tests.integration.test_execution_services import (
    REPOSITORIES,
    context,
    device_principal,
    services_for,
    started,
)
from packages.server.tests.integration.units import in_unit
from packages.server.tests.unit.execution.fakes import Coordination, Items, Projects

__all__ = ["REPOSITORIES", "context"]  # the execution repositories on the test database

OUTLINE, DRAFT = "- **Done:** source list for the EU fee study", "- **Done:** first draft of the readout"


async def test_a_session_read_as_of_a_position_answers_it_as_it_stood_then(
    context: ApplicationContext, organization: Any, baton: Any
) -> None:
    services = services_for(organization)
    session_id = await started(services)
    principal = device_principal(organization, session_id)
    await services.unit(lambda: services.sessions.post_status(principal, session_id, OUTLINE))
    lane = await services.unit(
        lambda: services.sessions.start_lane(principal, session_id, label="reviewer", host_agent_id="a-1")
    )
    run = await services.unit(
        lambda: services.runs.start_run(
            principal,
            goal="EU fee study",
            mode=RunMode.AUTO,
            kind_of_work="market-research",
            estimate_minutes=60,
            project_id=None,
            session_id=None,
            steps=[Step(uuid.uuid4(), 0, "collect sources")],
        )
    )
    item = await work_item(baton, organization)
    activity = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO activities (org_id, id, session_id, item_id, title, state) "
            "VALUES ($1, $2, $3, $4, 'Collect the EU fee sources', 'running')",
            organization.id,
            activity,
            session_id,
            item,
        )
    claim = await path_claim(baton, organization, session_id, "sources/eu-fees/**")
    async with baton.transaction("baton_app", organization.id) as connection:
        then = int(
            await connection.fetchval(
                "SELECT max(position) FROM baton.journal_transactions WHERE org_id = $1", organization.id
            )
        )
    await services.unit(lambda: services.sessions.post_status(principal, session_id, DRAFT))
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE activities SET state = 'succeeded', ended_at = now() WHERE org_id = $1 AND id = $2",
            organization.id,
            activity,
        )
        await connection.execute(
            "UPDATE claims SET state = 'released', ended_at = now() WHERE org_id = $1 AND id = $2",
            organization.id,
            claim,
        )
    await services.unit(lambda: services.sessions.end_lane(principal, session_id, lane.id, LaneOutcome("done")))
    await services.unit(lambda: services.runs.end_run(principal, run.id, reason="moved to Q1", base_version=None))
    await services.unit(lambda: services.sessions.end(principal, session_id, reason=EndReason("cli")))

    clock = PostgresDatabaseClock()
    journal = Journal(JournalRepository(), clock, positions=SqlPositions())
    views = Representations(
        services.identity,
        Projects(
            SessionProject(organization.project_id, organization.source_id, "acme/repo", dt.timedelta(minutes=10))
        ),
        Coordination(),
        SqlSessions(),
        SqlLanes(),
        SqlActivities(),
        SqlStatusBlocks(),
        SqlRuns(),
        Items(),
    )
    handler = GetSessionHandler(services.sessions, views, clock, SqlSessions())

    async def read(position: int | None) -> Any:
        moment = await journal.resolve_as_of(organization.id, position) if position is not None else None
        return await handler.do_handle(GetSession(principal, session_id, None, moment))

    past = await in_unit(services.settings(), lambda: read(then), snapshot=True)
    now = await in_unit(services.settings(), lambda: read(None), snapshot=True)
    assert (past["state"], past["ended_at"]) == ("active", None)
    assert (past["latest_status"]["text"]["text"], [found["id"] for found in past["lanes"]]) == (
        OUTLINE,
        [encode("lan", lane.id)],
    )
    assert past["run"] == {"id": encode("run", run.id), "goal": "EU fee study", "headline": "0 of 1 steps"}
    assert (past["current_activity"]["id"], past["claims_held"]) == (encode("act", activity), 1)
    assert (now["current_activity"], now["claims_held"]) == (None, 0)
    assert (now["state"], now["latest_status"]["text"]["text"], now["lanes"], now["run"]) == ("ended", DRAFT, [], None)
