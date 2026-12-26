"""The runs of one work item on PostgreSQL 17 with row-level security (``listRuns?item=``): a page reads only the
runs that serve the item, newest first by start, and pages on; other items' runs and runs that serve none stay out.

The work is a desk study of a regional bakery market, run twice for its item and once for another question."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.execution.adapters.persistence.execution import SqlRuns, SqlSessions
from baton_server.execution.domain.work import ProgressRun, Step
from baton_server.journal.adapters.persistence import TextRepository
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal
from packages.server.tests.integration.test_execution_repositories import (
    T0,
    session_of,
    settings,
    stored,
    work_item,
)
from packages.server.tests.integration.test_execution_services import context, device_principal, services_for
from packages.server.tests.integration.units import in_unit, slice_of

__all__ = ["context"]  # the execution repositories the services test runs on

sessions, runs = SqlSessions(), SqlRuns()


@pytest.fixture
async def execution(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlSessions, SqlRuns, TextRepository, pool_size=4) as context:
        yield context


async def run_of(org: Any, item_id: uuid.UUID | None, started: dt.datetime) -> ProgressRun:
    session = session_of(org, started=started)
    await sessions.add(session)
    run = ProgressRun(
        org.id,
        uuid.uuid4(),
        session.id,
        org.member_id,
        await stored(org, "goal", "Size the regional bakery market"),
        started,
        project_id=org.project_id,
        item_id=item_id,
        steps=[Step(uuid.uuid4(), 1, "Read the sources")],
    )
    await runs.add(run)
    return run


async def test_the_runs_of_an_item_page_newest_first_and_leave_out_every_other_run(
    baton: Any, execution: Any, organization: Any
) -> None:
    item, other = await work_item(baton, organization), await work_item(baton, organization)

    async def add() -> list[ProgressRun]:
        return [
            await run_of(organization, item, T0),
            await run_of(organization, other, T0 + dt.timedelta(minutes=10)),
            await run_of(organization, item, T0 + dt.timedelta(minutes=20)),
            await run_of(organization, None, T0 + dt.timedelta(minutes=30)),
            await run_of(organization, item, T0 + dt.timedelta(minutes=40)),
        ]

    first, elsewhere, second, unplaced, third = await in_unit(settings(organization), add)
    page = await in_unit(
        settings(organization), lambda: runs.list(organization.id, PageRequest.of(2, None), item_id=item)
    )
    assert [run.id for run in page.items] == [third.id, second.id]
    assert page.next_cursor is not None
    rest = await in_unit(
        settings(organization), lambda: runs.list(organization.id, PageRequest.of(2, page.next_cursor), item_id=item)
    )
    assert ([run.id for run in rest.items], rest.next_cursor) == ([first.id], None)
    assert {run.item_id for run in (*page.items, *rest.items)} == {item}
    of_other = await in_unit(
        settings(organization), lambda: runs.list(organization.id, PageRequest.of(10, None), item_id=other)
    )
    assert [run.id for run in of_other.items] == [elsewhere.id]
    assert unplaced.item_id is None


async def test_an_item_whose_runs_the_reader_may_not_see_answers_as_an_unknown_one_with_no_cursor(
    baton: Any, context: ApplicationContext, organization: Any
) -> None:
    """``listRuns?item=`` at ``limit=1`` (R1.5): the runs of an item in a project the reader may not read leave the
    same empty page as an unknown item's, with no cursor to tell them apart; a reader who sees them pages on."""
    org = organization
    item = await work_item(baton, org)
    services = services_for(org)

    async def add() -> None:
        await run_of(org, item, T0)
        await run_of(org, item, T0 + dt.timedelta(minutes=10))

    await services.unit(add)
    elsewhere = dataclasses.replace(
        device_principal(org),
        member_id=uuid.uuid4(),
        org_role=OrgRole.MEMBER,
        project_ids=frozenset({uuid.uuid4()}),
    )

    def read(principal: Principal, item_id: uuid.UUID) -> Any:
        return services.unit(
            lambda: services.runs.list_runs(
                principal,
                PageRequest.of(1, None),
                project_id=None,
                session_id=None,
                state=None,
                owner_member_id=None,
                item_id=item_id,
            )
        )

    hidden, unknown = await read(elsewhere, item), await read(elsewhere, uuid.uuid4())
    assert (hidden.items, hidden.next_cursor) == (unknown.items, unknown.next_cursor) == ([], None)
    seen = await read(device_principal(org), item)
    assert (len(seen.items), seen.next_cursor is not None) == (1, True)
