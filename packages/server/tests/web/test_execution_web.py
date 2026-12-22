"""Execution's operations over HTTP: sessions, lanes, status blocks, the session log, presence, activities, runs and
their steps, messages, calibration and decisions. Every answer is checked against contracts/openapi.yaml; versioned
writes need their version; scopes and ownership answer as the contract's problems."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import decode, encode
from baton_server.execution.application.ports import SourceRef
from baton_server.shared.kernel.principal import OrgRole, Scope
from packages.server.tests.unit.coordination.builders import PROJECT
from packages.server.tests.unit.execution.slices import (
    EXECUTION_BEANS,
    HOOK_BEANS,
    Slice,
    console_caller,
    device_caller,
    member,
)
from packages.server.tests.web.support import answer, bearer, web_client

CALLERS = {
    "ana": device_caller("ana"),
    "ben": device_caller("ben"),
    "reader": device_caller("ana", Scope.READ),
    "auditor": console_caller("carl", OrgRole.AUDITOR),
}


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


def run_of(client: PyFlyTestClient, session: str, *steps: dict[str, Any], mode: str = "auto") -> dict[str, Any]:
    body = {
        "goal": "ship refunds",
        "mode": mode,
        "kind_of_work": "backend",
        "estimate_minutes": 60,
        "session": session,
        "steps": list(steps),
    }
    return answer(client.post("/v1/runs", json=body, headers=bearer("ana")), "startRun", 201)


def test_a_session_reads_with_its_lanes_status_run_and_claims(client: PyFlyTestClient) -> None:
    session = session_of(client)
    lane = answer(
        client.post(
            f"/v1/sessions/{session}/lanes", json={"label": "reviewer", "host_agent_id": "a-1"}, headers=bearer("ana")
        ),
        "startLane",
        201,
    )
    answer(
        client.post(f"/v1/sessions/{session}/status", json={"text": "- **Done:** api"}, headers=bearer("ana")),
        "postStatusBlock",
        201,
    )
    run = run_of(client, session, {"name": "api"})
    body = answer(client.get(f"/v1/sessions/{session}", headers=bearer("ana")), "getSession", 200)
    assert [item["id"] for item in body["lanes"]] == [lane["id"]]
    assert body["latest_status"]["text"]["text"] == "- **Done:** api"
    assert body["run"] == {"id": run["id"], "headline": "0 of 1 steps"}
    assert body["member"]["display_name"] == "Ana"
    assert body["agent"]["member"]["display_name"] == "Ana"
    assert body["claims_held"] == 0
    ended = answer(
        client.post(f"/v1/sessions/{session}/lanes/{lane['id']}:end", json={"outcome": "done"}, headers=bearer("ana")),
        "endLane",
        200,
    )
    assert ended["outcome"] == "done"


def test_another_members_session_history_needs_the_access_reason(client: PyFlyTestClient, world: Slice) -> None:
    session_of(client)
    ana = encode("mbr", member("ana"))
    refused = client.get(f"/v1/sessions?member={ana}", headers=bearer("ben"))
    assert answer(refused, "listSessions", 403)["slug"] == "forbidden"
    without = client.get(f"/v1/sessions?member={ana}", headers=bearer("auditor"))
    assert answer(without, "listSessions", 422)["status"] == 422
    found = answer(
        client.get(
            f"/v1/sessions?member={ana}", headers=bearer("auditor", **{"X-Baton-Access-Reason": "incident review"})
        ),
        "listSessions",
        200,
    )
    assert len(found["items"]) == 1
    assert world.identity.history_reads == [(member("ana"), "listSessions", ("member",))]


def test_a_session_ends_with_202_once_per_key(client: PyFlyTestClient, world: Slice) -> None:
    session = session_of(client)
    headers = bearer("ana", **{"Idempotency-Key": "end:1"})
    assert (
        answer(client.post(f"/v1/sessions/{session}:end", json={"reason": "cli"}, headers=headers), "endSession", 202)
        is None
    )
    replay = client.post(f"/v1/sessions/{session}:end", json={"reason": "cli"}, headers=headers)
    assert replay.status_code == 202
    assert replay.headers["idempotency-replayed"] == "true"
    assert world.types().count("session.ended") == 1


def test_a_written_log_line_lists_with_its_attribution(client: PyFlyTestClient) -> None:
    session_of(client)
    project = encode("prj", decode_project(client))
    line = answer(
        client.post(
            "/v1/session-log",
            json={"project": project, "outcome": "fixed rounding", "commits": ["a" * 40]},
            headers=bearer("ana"),
        ),
        "writeSessionLogLine",
        201,
    )
    assert line["attribution"]["member"]["display_name"] == "Ana"
    assert line["attribution"]["surface"] == "cli"
    listed = answer(
        client.get(f"/v1/session-log?project={project}&from=2026-12-21T00:00:00Z", headers=bearer("ana")),
        "listSessionLog",
        200,
    )
    assert [item["id"] for item in listed["items"]] == [line["id"]]
    later = answer(
        client.get(f"/v1/session-log?project={project}&from=2026-12-22T00:00:00Z", headers=bearer("ana")),
        "listSessionLog",
        200,
    )
    assert later["items"] == []


def decode_project(client: PyFlyTestClient) -> Any:
    sessions = answer(client.get("/v1/sessions?live=true", headers=bearer("ana")), "listSessions", 200)
    return decode(sessions["items"][0]["project"]["id"], "prj")


def test_presence_groups_live_sessions_by_device(client: PyFlyTestClient) -> None:
    session_of(client)
    session_of(client, "ben")
    body = answer(client.get("/v1/presence", headers=bearer("ana")), "getPresence", 200)
    assert [(entry["device"]["name"], entry["member"]["display_name"]) for entry in body["devices"]] == [
        ("ana-mbp", "Ana"),
        ("ben-mbp", "Ben"),
    ]
    assert all(len(entry["sessions"]) == 1 for entry in body["devices"])


def test_an_activity_moves_through_its_states_and_refuses_a_wrong_event(client: PyFlyTestClient, world: Slice) -> None:
    session = session_of(client)
    item = "T-ihu5cyodam75"
    world.items.add(item)
    activity = answer(
        client.post(
            "/v1/activities", json={"item": item, "title": "refunds", "session": session}, headers=bearer("ana")
        ),
        "startActivity",
        201,
    )
    paused = answer(
        client.post(f"/v1/activities/{activity['id']}/transitions", json={"event": "pause"}, headers=bearer("ana")),
        "transitionActivity",
        200,
    )
    assert paused["state"] == "paused"
    refused = client.post(
        f"/v1/activities/{activity['id']}/transitions", json={"event": "pause"}, headers=bearer("ana")
    )
    assert answer(refused, "transitionActivity", 409)["allowed_transitions"] == ["abandon", "fail", "resume", "succeed"]
    listed = answer(
        client.get(f"/v1/activities?item={item}&state=paused", headers=bearer("ana")), "listActivities", 200
    )
    assert [entry["id"] for entry in listed["items"]] == [activity["id"]]
    assert (
        answer(client.get(f"/v1/activities/{activity['id']}", headers=bearer("ana")), "getActivity", 200)["state"]
        == "paused"
    )


def test_a_run_reads_with_its_etag_and_a_step_closes_only_with_evidence(client: PyFlyTestClient) -> None:
    session = session_of(client)
    run = run_of(client, session, {"name": "design", "estimate_minutes": 30}, {"name": "api", "depends_on": [1]})
    assert run["headline"] == "0 of 2 steps"
    read = client.get(f"/v1/runs/{run['id']}", headers=bearer("ana"))
    assert answer(read, "getRun", 200)["version"] == run["version"]
    assert read.headers["etag"] == f'"{run["version"]}"'
    design, api = run["steps"]
    blocked = client.post(
        f"/v1/runs/{run['id']}/steps/{api['id']}/transitions", json={"event": "start"}, headers=bearer("ana")
    )
    assert answer(blocked, "transitionStep", 409)["slug"] == "transition-not-allowed"
    path = f"/v1/runs/{run['id']}/steps/{design['id']}/transitions"
    answer(client.post(path, json={"event": "start"}, headers=bearer("ana")), "transitionStep", 200)
    no_evidence = client.post(path, json={"event": "close", "glyph": "✓"}, headers=bearer("ana"))
    assert answer(no_evidence, "transitionStep", 422)["slug"] == "validation"
    closed = answer(
        client.post(path, json={"event": "close", "glyph": "✓", "text": "12 tests"}, headers=bearer("ana")),
        "transitionStep",
        200,
    )
    assert closed["evidence"]["glyph"] == "✓"
    assert closed["evidence"]["text"]["text"] == "12 tests"


def test_updating_a_step_needs_its_version(client: PyFlyTestClient) -> None:
    session = session_of(client)
    run = run_of(client, session, {"name": "design"})
    step = run["steps"][0]
    path = f"/v1/runs/{run['id']}/steps/{step['id']}"
    assert (
        answer(client.patch(path, json={"estimate_minutes": 20}, headers=bearer("ana")), "updateStep", 428)["slug"]
        == "precondition-required"
    )
    stale = client.patch(path, json={"estimate_minutes": 20}, headers=bearer("ana", **{"If-Match": '"7"'}))
    assert answer(stale, "updateStep", 412)["slug"] == "stale-version"
    changed = client.patch(path, json={"estimate_minutes": 20}, headers=bearer("ana", **{"If-Match": '"1"'}))
    assert answer(changed, "updateStep", 200)["estimate_minutes"] == 20
    assert changed.headers["etag"] == '"2"'


def test_a_run_with_a_waiting_decision_ends_only_with_a_reason(client: PyFlyTestClient) -> None:
    session = session_of(client)
    run = run_of(client, session, mode="guided")
    decision = answer(
        client.post(
            "/v1/decisions",
            json={
                "run": run["id"],
                "question": "Keep empty lines?",
                "options": [{"letter": "A", "text": "Skip"}, {"letter": "B", "text": "Keep"}],
                "recommended": "A",
            },
            headers=bearer("ana"),
        ),
        "createDecision",
        201,
    )
    assert (decision["state"], decision["addressee"]["display_name"]) == ("open", "Ana")
    refused = client.post(f"/v1/runs/{run['id']}:end", json={}, headers=bearer("ana"))
    assert answer(refused, "endRun", 409)["slug"] == "reason-required"
    decided = client.post(
        f"/v1/decisions/{decision['id']}:decide", json={"chosen": "B"}, headers=bearer("ana", **{"If-Match": '"1"'})
    )
    assert answer(decided, "decide", 200)["chosen"] == "B"
    assert decided.headers["etag"] == '"2"'
    ended = answer(client.post(f"/v1/runs/{run['id']}:end", json={}, headers=bearer("ana")), "endRun", 200)
    assert ended["state"] == "done"


def test_an_auto_decision_is_taken_at_once_and_a_short_withdraw_reason_is_refused(client: PyFlyTestClient) -> None:
    session = session_of(client)
    run = run_of(client, session)
    body = {
        "run": run["id"],
        "question": "Retry?",
        "options": [{"letter": "A", "text": "Yes"}, {"letter": "B", "text": "No"}],
        "recommended": "A",
    }
    decision = answer(client.post("/v1/decisions", json=body, headers=bearer("ana")), "createDecision", 201)
    assert (decision["state"], decision["chosen"], decision["automatic"]) == ("taken", "A", True)
    short = client.post(f"/v1/decisions/{decision['id']}:withdraw", json={"reason": "no"}, headers=bearer("ana"))
    assert answer(short, "withdrawDecision", 422)["slug"] == "validation"
    listed = answer(
        client.get(f"/v1/decisions?run={run['id']}&state=taken", headers=bearer("ana")), "listDecisions", 200
    )
    assert [item["id"] for item in listed["items"]] == [decision["id"]]
    read = client.get(f"/v1/decisions/{decision['id']}", headers=bearer("ana"))
    assert answer(read, "getDecision", 200)["id"] == decision["id"]


def test_messages_reach_their_receiver_until_acknowledged(client: PyFlyTestClient) -> None:
    session = session_of(client)
    run = run_of(client, session)
    ben = encode("mbr", member("ben"))
    message = answer(
        client.post(
            f"/v1/runs/{run['id']}/messages",
            json={"kind": "question", "text": "which branch?", "to_member": ben},
            headers=bearer("ana"),
        ),
        "sendRunMessage",
        201,
    )
    unread = answer(
        client.get(f"/v1/runs/{run['id']}/messages?unacknowledged=true", headers=bearer("ana")), "listRunMessages", 200
    )
    assert [item["id"] for item in unread["items"]] == [message["id"]]
    assert (
        answer(client.post(f"/v1/messages/{message['id']}:ack", headers=bearer("ana")), "ackRunMessage", 404)["slug"]
        == "not-found"
    )
    acked = answer(client.post(f"/v1/messages/{message['id']}:ack", headers=bearer("ben")), "ackRunMessage", 200)
    assert acked["acknowledged_at"] is not None


def test_steps_are_added_noted_carried_and_approved(client: PyFlyTestClient, world: Slice) -> None:
    session = session_of(client)
    run = run_of(client, session)
    added = answer(
        client.post(f"/v1/runs/{run['id']}/steps", json={"steps": [{"name": "docs"}]}, headers=bearer("ana")),
        "addSteps",
        201,
    )
    assert [step["number"] for step in added] == [1]
    assert (
        answer(
            client.post(f"/v1/runs/{run['id']}/notes", json={"text": "half way"}, headers=bearer("ana")),
            "postRunNote",
            204,
        )
        is None
    )
    path = f"/v1/runs/{run['id']}/steps/{added[0]['id']}"
    answer(
        client.post(
            f"{path}/transitions", json={"event": "close", "glyph": "✓", "text": "written"}, headers=bearer("ana")
        ),
        "transitionStep",
        200,
    )
    approval = answer(
        client.post(f"{path}:approve", json={"reason": "reads well"}, headers=bearer("ben")), "approveStep", 201
    )
    assert approval["verdict"] == "approved"
    second = session_of(client, host="second")
    carried = answer(
        client.post(f"/v1/runs/{run['id']}:carry", json={"session": second}, headers=bearer("ana")), "carryRun", 200
    )
    assert carried["session"] == second
    calibration = answer(
        client.get("/v1/calibration?kind_of_work=backend", headers=bearer("ana")), "getCalibration", 200
    )
    assert calibration["runs_counted"] == 0
    assert "run.note_posted" in world.types()


def test_a_read_token_cannot_write_and_an_unknown_field_is_refused(client: PyFlyTestClient) -> None:
    session = session_of(client)
    refused = client.post(f"/v1/sessions/{session}/status", json={"text": "x"}, headers=bearer("reader"))
    assert answer(refused, "postStatusBlock", 403)["slug"] == "insufficient-scope"
    unknown = client.post(f"/v1/sessions/{session}/status", json={"text": "x", "mood": "great"}, headers=bearer("ana"))
    assert [error["pointer"] for error in answer(unknown, "postStatusBlock", 422)["errors"]] == ["/mood"]
    assert (
        answer(client.get("/v1/runs/run_01jfb0q4z6x8n2m4k6h8g0f2d4", headers=bearer("ana")), "getRun", 404)["slug"]
        == "not-found"
    )


def test_a_step_changes_hands_through_assign_step_with_its_roles(client: PyFlyTestClient) -> None:
    session = session_of(client)
    run = run_of(client, session, {"name": "desk research"})
    (step,) = run["steps"]
    path = f"/v1/runs/{run['id']}/steps/{step['id']}:assign"
    ben = encode("mbr", member("ben"))
    result = answer(
        client.post(
            path, json={"responsible": {"member": ben}, "informed_add": [{"member": ben}]}, headers=bearer("ana")
        ),
        "assignStep",
        200,
    )
    assert result["item"] is None
    assert result["warnings"] == []
    assigned = result["step"]
    assert assigned["assignee"]["kind"] == "person"
    assert assigned["assignee"]["member"]["id"] == ben
    assert assigned["accountable"]["display_name"] == "Ana"
    assert [holder["member"]["id"] for holder in assigned["informed"]] == [ben]
    no_reason = client.post(path, json={"responsible": None}, headers=bearer("ana"))
    assert answer(no_reason, "assignStep", 422)["slug"] == "reason-required"
    responsible_only = client.post(path, json={"accountable": ben, "reason": "x" * 12}, headers=bearer("ben"))
    assert answer(responsible_only, "assignStep", 403)["slug"] == "forbidden"
    lane = client.post(path, json={"informed_add": [{"lane": encode("lan", member("x"))}]}, headers=bearer("ana"))
    assert answer(lane, "assignStep", 422)["slug"] == "validation"


def test_an_unassigned_step_is_taken_through_take_step_as_its_work_unit(client: PyFlyTestClient) -> None:
    session = session_of(client)
    run = run_of(client, session, {"name": "desk research"})
    (step,) = run["steps"]
    path = f"/v1/runs/{run['id']}/steps/{step['id']}:take"
    taken = answer(client.post(path, headers=bearer("ben")), "takeStep", 200)
    assert (taken["outcome"], taken["request"], taken["decider"], taken["passed_over"]) == ("taken", None, None, [])
    unit = taken["unit"]
    assert (unit["unit"], unit["kind"], unit["id"], unit["run"]) == (
        f"step:{step['id']}",
        "step",
        step["id"],
        run["id"],
    )
    assert unit["responsible"]["member"]["id"] == encode("mbr", member("ben"))
    assert unit["accountable"]["id"] == encode("mbr", member("ana"))
    malformed = client.post(path, json={"for": "team"}, headers=bearer("ben"))
    assert answer(malformed, "takeStep", 422)["slug"] == "validation"
    unknown = client.post(f"/v1/runs/{run['id']}/steps/{encode('stp', uuid.uuid4())}:take", headers=bearer("ben"))
    assert answer(unknown, "takeStep", 404)["slug"] == "not-found"


def test_a_step_a_live_session_runs_answers_work_in_progress_to_a_take(client: PyFlyTestClient) -> None:
    session = session_of(client)
    run = run_of(client, session, {"name": "desk research"})
    (step,) = run["steps"]
    started = client.post(
        f"/v1/runs/{run['id']}/steps/{step['id']}/transitions", json={"event": "start"}, headers=bearer("ana")
    )
    assert started.status_code == 200, started.body
    taken = client.post(f"/v1/runs/{run['id']}/steps/{step['id']}:take", json={"for": "self"}, headers=bearer("ben"))
    problem = answer(taken, "takeStep", 409)
    assert problem["slug"] == "work-in-progress"
    assert problem["session"]["id"] == session


def test_a_session_starts_and_moves_in_a_source_part_and_reads_with_it(client: PyFlyTestClient, world: Slice) -> None:
    survey = uuid.uuid5(uuid.NAMESPACE_URL, "source:survey")
    world.projects.sources[survey] = SourceRef(survey, "documents", "Market survey 2026", frozenset({PROJECT}))
    place = {"source": encode("src", survey), "part": {"kind": "section", "label": "Market sizing/Germany"}}
    request = {"host_kind": "mcp:claude-ai", "host_session_id": "ana-cowork", "place": place}
    started = answer(client.post("/v1/sessions", json=request, headers=bearer("ana")), "startSession", 201)
    session = started["session"]["id"]
    read = answer(client.get(f"/v1/sessions/{session}", headers=bearer("ana")), "getSession", 200)
    assert read["place"]["source"] == {"id": encode("src", survey), "kind": "documents", "name": "Market survey 2026"}
    assert read["place"]["part"] == {"kind": "section", "label": "Market sizing/Germany"}
    moved = {"source": encode("src", survey), "part": {"kind": "section", "label": "Pricing"}}
    answer(
        client.post(
            f"/v1/sessions/{session}/heartbeat", json={"activity": True, "place": moved}, headers=bearer("ana")
        ),
        "heartbeatSession",
        200,
    )
    again = answer(client.get(f"/v1/sessions/{session}", headers=bearer("ana")), "getSession", 200)
    assert again["place"]["part"]["label"] == "Pricing"
    other = {"source": encode("src", uuid.uuid4())}
    refused = client.post(
        "/v1/sessions", json={**request, "host_session_id": "x", "place": other}, headers=bearer("ana")
    )
    assert answer(refused, "startSession", 422)["slug"] == "validation"


def test_list_runs_finds_the_run_that_holds_a_step_and_nothing_for_an_unknown_step(
    client: PyFlyTestClient, world: Slice
) -> None:
    session = session_of(client)
    run = run_of(client, session, {"name": "desk research"}, {"name": "draft the report"})
    other = session_of(client, host="second")
    run_of(client, other, {"name": "fee volumes"})
    step = run["steps"][1]["id"]
    found = answer(client.get("/v1/runs", params={"step": step}, headers=bearer("ana")), "listRuns")
    assert [item["id"] for item in found["items"]] == [run["id"]]
    unknown = "stp_" + "0" * 26
    assert answer(client.get("/v1/runs", params={"step": unknown}, headers=bearer("ana")), "listRuns")["items"] == []
    done = answer(client.get("/v1/runs", params={"step": step, "state": "done"}, headers=bearer("ana")), "listRuns")
    assert done["items"] == []
    world.projects.outsiders.add(CALLERS["ben"].member_id)  # type: ignore[arg-type]
    hidden = answer(client.get("/v1/runs", params={"step": step}, headers=bearer("ben")), "listRuns")
    assert hidden["items"] == []
