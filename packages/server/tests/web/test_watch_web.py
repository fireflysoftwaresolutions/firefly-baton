"""``postWatchEvents`` over HTTP, as the baton watch companion calls it (ADR 0039 decision 4): every answer, and
every refusal, checked against contracts/openapi.yaml; the watch's ports in memory and the journal's real rules."""

import dataclasses
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.identity.domain.tokens import TokenKind
from baton_server.integration.watch.commands import PostWatchEventsHandler
from baton_server.integration.watch.controller import WatchController
from baton_server.integration.watch.ports import (
    DeviceSessions,
    EditConflicts,
    HolderNotices,
    WatchedSources,
    WatchSequences,
)
from baton_server.integration.watch.service import WatchService
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.principal import ProjectRole, Scope
from packages.server.tests.unit.execution.slices import device_caller
from packages.server.tests.unit.watch.fakes import BEN_SESSION, CLAIM, GIT, PROJECT, World, held_by_ana, observation
from packages.server.tests.web.support import answer, bearer, web_client

BEN = device_caller("ben")
CALLERS = {
    "ben": BEN,
    "ben-session": dataclasses.replace(BEN, token_kind=TokenKind.SESSION.value, session_id=BEN_SESSION),
    "ben-read": device_caller("ben", Scope.READ),
}


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
async def client(world: World) -> AsyncIterator[PyFlyTestClient]:
    overrides: dict[type, Any] = {
        WatchSequences: world.sequences,
        WatchedSources: world.sources,
        EditConflicts: world.conflicts,
        DeviceSessions: world.sessions,
        HolderNotices: world.notices,
        Journal: world.journal,
        DatabaseClock: world.clock,
    }
    beans = (WatchController, WatchService, PostWatchEventsHandler)
    async with web_client(*beans, callers=CALLERS, overrides=overrides) as started:
        yield started


def post(client: PyFlyTestClient, *observations: dict[str, Any], who: str = "ben") -> Any:
    return client.post("/v1/watch/events", json={"observations": list(observations)}, headers=bearer(who))


def test_a_watched_save_answers_the_watch_result(client: PyFlyTestClient, world: World) -> None:
    body = answer(post(client, observation(1), observation(2, "pricing/de.xlsx")), "postWatchEvents", 200)
    assert body == {"accepted": 2, "duplicates": 0, "conflicts": [], "ignored": []}
    assert world.types() == ["watch.observed", "watch.observed"]


def test_a_save_inside_anas_claim_answers_its_conflict_and_notification(client: PyFlyTestClient, world: World) -> None:
    world.conflicts.held["pricing/eu.xlsx"] = (held_by_ana(),)
    body = answer(post(client, observation(1, client_time="2026-12-22T10:00:00Z")), "postWatchEvents", 200)
    (conflict,) = body["conflicts"]
    assert conflict["conflict"]["claim"] == encode("clm", CLAIM)
    assert conflict["conflict"]["holder"]["member"]["display_name"] == "Ana Ruiz"
    assert conflict["notification"].startswith("baton: Ana Ruiz holds pricing/eu.xlsx (exclusive claim)")
    assert world.types() == ["watch.observed", "claim.conflict_observed"]
    assert [member for member, *_ in world.notices.members] == [held_by_ana().member_id]


def test_a_replayed_batch_is_answered_as_duplicates(client: PyFlyTestClient, world: World) -> None:
    answer(post(client, observation(1), observation(2)), "postWatchEvents", 200)
    again = answer(post(client, observation(1), observation(2), observation(3)), "postWatchEvents", 200)
    assert (again["accepted"], again["duplicates"]) == (1, 2)
    assert len(world.entries()) == 3


def test_an_exempt_path_is_listed_in_ignored(client: PyFlyTestClient, world: World) -> None:
    world.conflicts.exempt.add("exports/build/report.pdf")
    body = answer(post(client, observation(5, "exports/build/report.pdf")), "postWatchEvents", 200)
    assert (body["accepted"], body["ignored"]) == (0, [5])


@pytest.mark.parametrize(
    "bad",
    [
        {"contents": "the file's text"},
        {"signal": "a person"},
        {"client_seq": 0},
        {"content_hash": "not-a-hash"},
        {"event": "copied"},
        {"client_time": "0001-01-01T00:00:00+23:59"},
        {"client_time": "2026-12-22 10:00:00Z"},
        {"client_time": 1766400000},
    ],
)
def test_a_field_the_contract_refuses_is_a_bad_request(client: PyFlyTestClient, world: World, bad: dict) -> None:
    response = post(client, observation(1, **bad))
    assert response.status_code in (400, 422)
    answer(response, "postWatchEvents")
    assert world.entries() == []


def test_more_than_500_observations_are_refused(client: PyFlyTestClient, world: World) -> None:
    response = post(client, *(observation(seq) for seq in range(1, 502)))
    assert response.status_code in (400, 422)
    answer(response, "postWatchEvents")
    assert world.sequences.rows == set()


def test_a_path_that_is_not_a_wire_path_is_invalid_path(client: PyFlyTestClient, world: World) -> None:
    body = answer(post(client, observation(1, "../outside.xlsx")), "postWatchEvents", 422)
    assert body["type"].endswith(ProblemType.INVALID_PATH.value)
    assert world.entries() == []


def test_a_session_with_a_signal_that_names_none_is_refused(client: PyFlyTestClient) -> None:
    body = answer(post(client, observation(1, session=encode("ses", BEN_SESSION))), "postWatchEvents", 422)
    assert body["errors"][0]["pointer"] == "/observations/0/session"


def test_a_git_source_is_refused_with_the_hooks_named(client: PyFlyTestClient, world: World) -> None:
    body = answer(post(client, observation(1, source=encode("src", GIT))), "postWatchEvents", 422)
    assert "hooks" in body["detail"]
    assert world.entries() == []


def test_a_session_token_is_forbidden(client: PyFlyTestClient, world: World) -> None:
    answer(post(client, observation(1), who="ben-session"), "postWatchEvents", 403)
    assert world.entries() == []


def test_a_token_without_the_claims_scope_is_forbidden(client: PyFlyTestClient) -> None:
    answer(post(client, observation(1), who="ben-read"), "postWatchEvents", 403)


def test_without_a_token_it_is_unauthorized(client: PyFlyTestClient) -> None:
    response = client.post("/v1/watch/events", json={"observations": [observation(1)]})
    answer(response, "postWatchEvents", 401)


def test_a_viewer_is_forbidden_and_an_unseen_project_is_not_found(client: PyFlyTestClient, world: World) -> None:
    world.sources.role_of[PROJECT] = ProjectRole.VIEWER
    answer(post(client, observation(1)), "postWatchEvents", 403)
    world.sources.role_of.clear()
    answer(post(client, observation(2)), "postWatchEvents", 404)
    assert world.entries() == []
