"""Playbook runs over HTTP: startPlaybookRun, the evidence gate of transitionStep with outcomes, postCheckpoint,
listStepCheckpoints and resumeStep. Every answer, problems included, is checked against contracts/openapi.yaml.

The work is a market study (a question about fees on instant payouts), on the built-in playbook."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import encode
from baton_server.identity.application.api import Agent
from packages.server.tests.unit.coordination.builders import ORG, PROJECT
from packages.server.tests.unit.execution.slices import EXECUTION_BEANS, HOOK_BEANS, Slice, device_caller, member
from packages.server.tests.unit.shared.clock import START
from packages.server.tests.web.support import answer, bearer, web_client

CALLERS = {"ana": device_caller("ana"), "ben": device_caller("ben")}
QUESTION = "How do small merchants react to a fee on instant payouts?"


@pytest.fixture
def world() -> Slice:
    return Slice()


@pytest.fixture
async def client(world: Slice) -> AsyncIterator[PyFlyTestClient]:
    async with web_client(*EXECUTION_BEANS, *HOOK_BEANS, callers=CALLERS, overrides=world.overrides()) as started:
        yield started


def session_of(client: PyFlyTestClient, who: str = "ana", host: str = "host") -> str:
    request = {
        "host_kind": "claude-code",
        "host_session_id": f"{who}-{host}",
        "repo": {"remote": "github.com/acme/payments", "branch": "main"},
    }
    return answer(client.post("/v1/sessions", json=request, headers=bearer(who)), "startSession", 201)["session"]["id"]


def start(client: PyFlyTestClient, session: str, **changes: Any) -> Any:
    body = {"project": encode("prj", PROJECT), "session": session, "inputs": {"question": QUESTION}, **changes}
    return client.post("/v1/playbooks/baton/market-research:start", json=body, headers=bearer("ana"))


def step(run: dict[str, Any], key: str) -> dict[str, Any]:
    return next(found for found in run["steps"] if found["definition_key"] == key)


def move(client: PyFlyTestClient, run: dict[str, Any], key: str, event: str, **body: Any) -> Any:
    path = f"/v1/runs/{run['id']}/steps/{step(run, key)['id']}/transitions"
    return client.post(path, json={"event": event, **body}, headers=bearer("ana"))


def test_a_playbook_starts_as_a_run_pinned_to_its_version(client: PyFlyTestClient) -> None:
    run = answer(start(client, session_of(client)), "startPlaybookRun", 201)
    assert run["playbook"] == "baton:playbook/market-research@1"
    assert len(run["playbook_digest"]) == 64
    assert [found["definition_key"] for found in run["steps"]][:3] == ["frame", "plan-sources", "collect"]
    frame = step(run, "frame")
    assert frame["performer"] == {"role": "requester"}
    assert frame["outcomes"] == ["done"]
    assert frame["needs"] == []
    assert frame["assignee"]["member"]["display_name"] == "Ana"
    assert step(run, "review")["outcomes"] == ["approved", "changes_requested"]
    assert step(run, "plan-sources")["needs"] == [
        {"type": "step_closed", "detail": "step 1. Frame the question closed"}
    ]
    assert run["inputs"]["question"]["text"] == QUESTION
    assert run["unassigned_steps"] == ["plan-sources", "collect", "screen", "extract", "fact-check", "synthesize"]


def test_a_start_answers_the_contracts_problems(client: PyFlyTestClient) -> None:
    session = session_of(client)
    unknown = client.post(
        "/v1/playbooks/baton/vendor-review:start",
        json={"project": encode("prj", PROJECT), "session": session},
        headers=bearer("ana"),
    )
    assert answer(unknown, "startPlaybookRun", 404)["slug"] == "not-found"
    missing = answer(start(client, session, inputs={}), "startPlaybookRun", 422)
    assert missing["errors"] == [{"pointer": "/inputs/question", "message": "required"}]
    skipped = answer(start(client, session, skip=["collect"]), "startPlaybookRun", 422)
    assert skipped["errors"] == [{"pointer": "/skip/0", "message": "collect"}]


def test_a_step_starts_and_closes_only_when_its_criteria_hold(client: PyFlyTestClient) -> None:
    run = answer(start(client, session_of(client)), "startPlaybookRun", 201)
    early = answer(move(client, run, "plan-sources", "start"), "transitionStep", 409)
    assert (early["slug"], early["criterion"]) == ("entry-criteria-unmet", {"type": "step_closed", "step": "frame"})
    answer(move(client, run, "frame", "start"), "transitionStep", 200)
    wrong = answer(
        move(client, run, "frame", "close", glyph="✓", text="Framed", outcome="approved"), "transitionStep", 422
    )
    assert wrong["errors"][0]["pointer"] == "/outcome"
    waiting = answer(
        move(client, run, "frame", "close", glyph="✓", text="The question is framed"), "transitionStep", 200
    )
    assert waiting["state"] == "running"
    assert waiting["needs"] == [{"type": "approval", "detail": "1 approval by maintainer"}]


def test_a_running_step_records_checkpoints_listed_newest_first(client: PyFlyTestClient) -> None:
    run = answer(start(client, session_of(client)), "startPlaybookRun", 201)
    frame = step(run, "frame")
    path = f"/v1/runs/{run['id']}/steps/{frame['id']}/checkpoints"
    early = answer(client.post(path, json={"note": "Read the brief"}, headers=bearer("ana")), "postCheckpoint", 409)
    assert early["slug"] == "transition-not-allowed"
    answer(move(client, run, "frame", "start"), "transitionStep", 200)
    first = answer(client.post(path, json={"note": "Read the brief"}, headers=bearer("ana")), "postCheckpoint", 201)
    assert (first["cause"], first["note"]["text"]) == ("resume_note", "Read the brief")
    listed = client.get(path, headers=bearer("ben"))
    page = answer(listed, "listStepCheckpoints", 200)
    assert [found["id"] for found in page["items"]] == [first["id"]]
    assert listed.headers["baton-journal-position"]
    read = answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200)
    assert step(read, "frame")["last_checkpoint"]["id"] == first["id"]


def test_a_step_its_ended_session_left_unverified_is_resumed_in_a_new_one(client: PyFlyTestClient) -> None:
    session = session_of(client)
    run = answer(start(client, session), "startPlaybookRun", 201)
    answer(move(client, run, "frame", "start"), "transitionStep", 200)
    answer(client.post(f"/v1/sessions/{session}:end", json={"reason": "cli"}, headers=bearer("ana")), "endSession", 202)
    read = answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200)
    stopped = step(read, "frame")
    assert stopped["state"] == "unverified"
    assert stopped["last_checkpoint"]["cause"] == "session_ended"
    fresh = session_of(client, host="host-2")
    answer(client.post(f"/v1/runs/{run['id']}:carry", json={"session": fresh}, headers=bearer("ana")), "carryRun", 200)
    path = f"/v1/runs/{run['id']}/steps/{stopped['id']}:resume"
    refused = answer(client.post(path, json={"session": fresh}, headers=bearer("ben")), "resumeStep", 404)
    assert refused["slug"] == "not-found"
    resumed = answer(client.post(path, json={"session": fresh}, headers=bearer("ana")), "resumeStep", 200)
    assert resumed["state"] == "running"


def test_only_the_capability_steps_nobody_could_take_are_listed_unassigned(
    world: Slice, client: PyFlyTestClient
) -> None:
    researcher = Agent(
        org_id=ORG,
        id=uuid.uuid4(),
        host_kind="claude-code",
        label="desk research",
        created_at=START,
        member_id=member("ana"),
        capabilities=("research",),
    )
    world.identity.known_agents[(member("ana"), "claude-code", "desk research")] = researcher
    world.identity.member_agents[member("ana")] = [researcher.id]
    run = answer(start(client, session_of(client)), "startPlaybookRun", 201)
    assert run["unassigned_steps"] == ["fact-check", "synthesize"]
    assert step(run, "collect")["assignee"]["agent"]["id"] == encode("agt", researcher.id)
