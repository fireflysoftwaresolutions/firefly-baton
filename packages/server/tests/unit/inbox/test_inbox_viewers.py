"""A viewer of a project sends and answers no requests about it and takes none of its team's work (ADR 0048, D200):
``createRequest``, ``answerRequest`` and ``takeInboxItem`` answer 403 ``forbidden`` to a member whose role in the
project is viewer, and to their agents. Requests that name no project are unaffected.

Carl leads another team, so he views the organization-visible project; Ben and Ana become viewers when their role
in the project's team is lowered to viewer."""

import uuid

import pytest

from baton_server.inbox.domain.requests import RequestState
from baton_server.shared.kernel.errors import Forbidden
from packages.server.tests.unit.inbox.test_inbox_services import (
    ANA,
    BEN,
    BENS_AGENT,
    CARL,
    ORG,
    TEAM,
    Harness,
    principal,
)
from packages.server.tests.unit.inbox.test_take_requests import _asked


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    return built


async def test_a_viewer_sends_no_request_about_the_project_but_may_send_one_about_nothing(harness: Harness) -> None:
    """AC-357 (in part: comment, claim, Members page): A viewer writes no request about the project."""
    with pytest.raises(Forbidden):
        await harness.service.create_request(
            principal(CARL), kind="question", to_member_id=ANA, project_id=harness.project, text="Which rounding?"
        )
    assert harness.entries("request.sent") == []
    view = await harness.service.create_request(principal(CARL), kind="question", to_member_id=ANA, text="Lunch?")
    assert view.request.project_id is None


@pytest.mark.parametrize("agent", [None, BENS_AGENT], ids=["viewer", "viewers-agent"])
async def test_a_member_lowered_to_viewer_answers_no_request_about_the_project(
    harness: Harness, agent: uuid.UUID | None
) -> None:
    view = await harness.service.create_request(
        principal(ANA), kind="question", to_member_id=BEN, project_id=harness.project, text="Which rounding mode?"
    )
    harness.directory.join(BEN, TEAM, "viewer")
    with pytest.raises(Forbidden):
        await harness.service.answer_request(principal(BEN, agent=agent), view.request.id, text="Banker's")
    assert harness.requests.rows[view.request.id].state is RequestState.OPEN


async def test_a_decider_lowered_to_viewer_accepts_no_take_request(harness: Harness) -> None:
    request_id = await _asked(harness)
    request = await harness.service.readable(principal(ANA), request_id)
    harness.directory.join(ANA, TEAM, "viewer")
    with pytest.raises(Forbidden):
        await harness.takes.accept(principal(ANA), request, note=None)
    assert harness.accepted == []
    assert harness.requests.rows[request_id].state is RequestState.OPEN


async def test_a_team_viewer_takes_none_of_the_teams_work_in_the_project(harness: Harness) -> None:
    [copy] = await harness.service.notify(
        ORG,
        member_ids=[BEN],
        kind="team_assignment",
        ref_type="item",
        ref_id="T-ihu5cyodam75",
        summary="T-ihu5cyodam75 assigned to your team",
        project_id=harness.project,
        group_key="item:T-ihu5cyodam75:team",
    )
    harness.directory.join(BEN, TEAM, "viewer")
    with pytest.raises(Forbidden):
        await harness.service.take(principal(BEN), copy.id)
    assert harness.taken == []
    assert harness.inbox.rows[copy.id].done is False
