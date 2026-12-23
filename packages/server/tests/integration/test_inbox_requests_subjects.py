"""The subjects of many requests in one read, on the real schema: what an inbox page's approval items are about (a
run step's approval names ``step:<stp_ id>``), with each request's project, and nothing for an id that names no
request of the organization.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.inbox.adapters.persistence.inbox import SqlRequests
from baton_server.inbox.application.ports import RequestSubject, RequestSubjects
from baton_server.inbox.domain.requests import Addressee, RequestKind
from baton_server.journal.adapters.persistence import TextRepository
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from packages.server.tests.integration.test_inbox_repositories import (
    other_project,
    request_of,
    run,
    second_member,
    stored,
)
from packages.server.tests.integration.units import slice_of

requests = SqlRequests()


@pytest.fixture
async def inbox_context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlRequests, TextRepository, pool_size=4) as context:
        yield context


def test_the_request_repository_answers_the_subjects_port(inbox_context: ApplicationContext) -> None:
    assert type(inbox_context.get_bean(RequestSubjects)) is SqlRequests


async def test_the_subjects_of_many_requests_come_with_their_projects_in_one_read(
    baton: Any, inbox_context: Any, organization: Any
) -> None:
    bea = await second_member(baton, organization)
    elsewhere = await other_project(baton, organization)
    ana = Attribution(organization.id, TrustLevel.CONSOLE, member_id=organization.member_id)
    step = "step:stp_01jfxyz0000000000000000000"

    async def send() -> list[Any]:
        text = await stored(organization, "request", "Approve the step?")
        made = [
            request_of(
                organization, 1, ana, Addressee(member_id=bea), text, kind=RequestKind.APPROVAL, subject_ref=step
            ),
            request_of(organization, 2, ana, Addressee(member_id=bea), text, project_id=elsewhere),
        ]
        for request in made:
            await requests.add(request)
        return made

    made = await run(organization, send)
    absent = uuid.UUID(int=99, version=4)
    found = await run(organization, lambda: requests.subjects(organization.id, [made[0].id, made[1].id, absent]))
    assert found == {
        made[0].id: RequestSubject(step, organization.project_id),
        made[1].id: RequestSubject(None, elsewhere),
    }
    assert await run(organization, lambda: requests.subjects(organization.id, [])) == {}
