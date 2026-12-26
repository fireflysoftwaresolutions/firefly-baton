"""Execution's operations over HTTP: sessions, lanes, status blocks, the session log, presence, activities, runs and
their steps, messages, calibration and decisions. Every answer is checked against contracts/openapi.yaml; versioned
writes need their version; scopes and ownership answer as the contract's problems."""

import dataclasses
import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import decode, encode
from baton_server.execution.application.ports import ProjectName, SourceRef
from baton_server.execution.domain.sessions import Liveness, Session
from baton_server.identity.domain.tokens import TokenKind
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import OrgRole, Scope
from packages.server.tests.unit.coordination.builders import ORG, PROJECT
from packages.server.tests.unit.execution.slices import (
    EXECUTION_BEANS,
    HOOK_BEANS,
    Slice,
    console_caller,
    device,
    device_caller,
    member,
)
from packages.server.tests.unit.shared.clock import START
from packages.server.tests.web.support import answer, bearer, web_client

CALLERS = {
    "ana": device_caller("ana"),
    "ana-console": console_caller("ana", OrgRole.MEMBER),
    "ben": device_caller("ben"),
    "ben-console": console_caller("ben", OrgRole.MEMBER),
    "reader": device_caller("ana", Scope.READ),
    "auditor": console_caller("carl", OrgRole.AUDITOR),
    "lea": device_caller("lea"),
    "lea-console": console_caller("lea", OrgRole.MEMBER),
    "ben-admin-console": console_caller("ben", OrgRole.ADMIN),
}
MOVED = "The readout moved to Q1; the study stops here"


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


def test_a_lane_on_a_step_of_another_projects_run_answers_409_naming_that_project(
    client: PyFlyTestClient, world: Slice
) -> None:
    """R54.12, EC-152: Ana's session in Fee pricing study starts a lane on the step of her run in Payments; the
    problem names Payments by name and key, and no lane is bound."""
    fees = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000fee01")
    world.projects.named[fees] = ProjectName("acme/fee-pricing", "Fee pricing study")
    world.projects.also_visible.add(fees)
    run = run_of(client, session_of(client), {"name": "Fact check"})
    start = {"host_kind": "claude-code", "host_session_id": "ana-fees", "project": encode("prj", fees)}
    elsewhere = answer(client.post("/v1/sessions", json=start, headers=bearer("ana")), "startSession", 201)
    lanes = f"/v1/sessions/{elsewhere['session']['id']}/lanes"

    refused = answer(
        client.post(lanes, json={"label": "fact check", "step": run["steps"][0]["id"]}, headers=bearer("ana")),
        "startLane",
        409,
    )

    assert (refused["slug"], refused["run_project"]) == (
        "run-in-another-project",
        {"id": encode("prj", PROJECT), "key": "acme/payments", "name": "Payments"},
    )
    assert (
        answer(client.get(f"/v1/sessions/{elsewhere['session']['id']}", headers=bearer("ana")), "getSession")["lanes"]
        == []
    )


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
    # the run by the goal its owner wrote, the name the console gives a run a handoff carries; the headline is its
    # progress line (D997)
    assert body["run"] == {"id": run["id"], "goal": "ship refunds", "headline": "0 of 1 steps"}
    assert body["member"]["display_name"] == "Ana"
    assert body["agent"]["member"]["display_name"] == "Ana"
    assert body["claims_held"] == 0
    ended = answer(
        client.post(f"/v1/sessions/{session}/lanes/{lane['id']}:end", json={"outcome": "done"}, headers=bearer("ana")),
        "endLane",
        200,
    )
    assert ended["outcome"] == "done"


def test_a_session_reads_with_the_surface_it_runs_on_as_its_session_ref_names_it(client: PyFlyTestClient) -> None:
    """D1039, D791: a session read names the surface it runs on, as SessionRef does, so a chat through the Claude
    connector reads claude.ai wherever the person opened it, and the console names it by that, never by how its host
    was detected."""
    start = {"host_kind": "mcp:claude-ai", "host_session_id": "lea-chat"}
    chat = answer(client.post("/v1/sessions", json=start, headers=bearer("lea")), "startSession", 201)["session"]
    coding = session_of(client)

    read = answer(client.get(f"/v1/sessions/{chat['id']}", headers=bearer("lea")), "getSession", 200)
    listed = answer(client.get("/v1/sessions?live=true", headers=bearer("ana")), "listSessions", 200)

    assert read.get("surface") == "claude.ai"
    assert [session.get("surface") for session in listed["items"] if session["id"] == coding] == ["Claude Code"]


def test_a_session_read_answers_the_journal_position_it_reflects(client: PyFlyTestClient) -> None:
    """ADR 0036: getSession answers ``Baton-Journal-Position``, the head its read saw, as every read of state does;
    ``as_of`` a position, that position and its commit time (Baton-As-Of), and a malformed moment is refused."""
    session = session_of(client)
    read = client.get(f"/v1/sessions/{session}", headers=bearer("ana"))
    assert answer(read, "getSession", 200)["id"] == session
    assert (read.headers["baton-journal-position"], read.headers.get("baton-as-of")) == ("9", None)
    past = client.get(f"/v1/sessions/{session}?as_of=4", headers=bearer("ana"))
    assert answer(past, "getSession", 200)["id"] == session
    assert (past.headers["baton-journal-position"], past.headers["baton-as-of"]) == ("4", "2026-12-21T10:04:00.000000Z")
    refused = client.get(f"/v1/sessions/{session}?as_of=yesterday", headers=bearer("ana"))
    assert [error["pointer"] for error in answer(refused, "getSession", 422)["errors"]] == ["/query/as_of"]


def test_the_briefing_answers_the_position_it_reflects_as_the_session_read_does(client: PyFlyTestClient) -> None:
    """getBriefing reads at a journal position (ADR 0036): it answers ``Baton-Journal-Position``, the head its read
    saw, as getSession does, and a client's ``Baton-Min-Position`` (its own write) is read at or after it."""
    session = session_of(client)
    session_read = client.get(f"/v1/sessions/{session}", headers=bearer("ana"))
    position = session_read.headers["baton-journal-position"]
    read = client.get(f"/v1/sessions/{session}/briefing", headers=bearer("ana", **{"Baton-Min-Position": position}))
    assert answer(read, "getBriefing", 200)["text"].startswith("baton briefing for ")
    assert (read.headers["baton-journal-position"], read.headers.get("baton-as-of")) == (position, None)


@pytest.mark.parametrize("as_of", ["4", "2026-12-21T10:04:00Z", "yesterday"])
def test_the_briefing_refuses_a_past_moment_rather_than_answer_the_present(client: PyFlyTestClient, as_of: str) -> None:
    """AC-458: The briefing is a digest of the work now (Now items, live sessions, this hour's lessons), whose
    sources keep no history to compose it as of a past moment: ``as_of`` answers 422 on ``/query/as_of``, as
    ``baton_briefing`` does at ``/mcp``, never the present under a past position."""
    session = session_of(client)
    refused = client.get(f"/v1/sessions/{session}/briefing?as_of={as_of}", headers=bearer("ana"))
    problem = answer(refused, "getBriefing", 422)
    assert ([error["pointer"] for error in problem["errors"]], refused.headers.get("baton-as-of")) == (
        ["/query/as_of"],
        None,
    )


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


def test_the_console_ends_one_of_its_members_sessions(client: PyFlyTestClient, world: Slice) -> None:
    """D615: the console's principal names its own sign-in's session, and still ends the member's laptop session."""
    session = session_of(client)
    ended = client.post(f"/v1/sessions/{session}:end", json={"reason": "cli"}, headers=bearer("ana-console"))
    assert ended.status_code == 202
    assert world.types().count("session.ended") == 1


def test_an_admin_in_the_console_ends_another_members_session_with_a_reason(
    client: PyFlyTestClient, world: Slice
) -> None:
    """The session sheet's "End (admin)": the admin signed in to the console is the person (D623, D636), so Ana's
    laptop session ends although the console's principal names a session of its own."""
    session = session_of(client)
    body = {"reason": "admin", "admin_reason": "left the laptop running overnight"}
    ended = client.post(f"/v1/sessions/{session}:end", json=body, headers=bearer("ben-admin-console"))
    assert ended.status_code == 202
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


def test_a_running_activity_records_a_checkpoint_with_a_resume_note_of_its_own_session_only(
    client: PyFlyTestClient, world: Slice
) -> None:
    session = session_of(client)
    item = "T-ihu5cyodam75"
    world.items.add(item)
    activity = answer(
        client.post(
            "/v1/activities", json={"item": item, "title": "survey", "session": session}, headers=bearer("ana")
        ),
        "startActivity",
        201,
    )
    path = f"/v1/activities/{activity['id']}/checkpoints"
    note = {"note": "Three of eight operators answered; resume with the Nordic ones."}
    checkpoint = answer(client.post(path, json=note, headers=bearer("ana")), "postActivityCheckpoint", 201)
    assert (checkpoint["activity"], checkpoint["step"], checkpoint["cause"]) == (activity["id"], None, "resume_note")
    assert (checkpoint["session"], checkpoint["note"]["text"]) == (session, note["note"])
    assert answer(client.post(path, json=note, headers=bearer("ben")), "postActivityCheckpoint", 404)
    client.post(f"/v1/activities/{activity['id']}/transitions", json={"event": "pause"}, headers=bearer("ana"))
    paused = answer(client.post(path, json=note, headers=bearer("ana")), "postActivityCheckpoint", 409)
    assert paused["allowed_transitions"] == ["resume"]


async def test_every_call_with_a_session_token_is_its_sessions_heartbeat_and_a_device_tokens_is_not(
    world: Slice,
) -> None:
    session = Session.start(
        org_id=ORG,
        session_id=uuid.uuid4(),
        agent_id=uuid.uuid4(),
        host_kind="claude-code",
        liveness=Liveness.HEARTBEAT,
        trust=TrustLevel.DEVICE_HOOK,
        now=world.clock.current,
        lease_time=dt.timedelta(minutes=10),
        member_id=member("ana"),
        device_id=device("ana"),
    )[0]
    world.state.sessions[session.id] = session
    token = dataclasses.replace(
        device_caller("ana"), session_id=session.id, token_kind=TokenKind.SESSION.value, token_id=uuid.uuid4()
    )
    callers = {**CALLERS, "ana-session": token}
    handle = encode("ses", session.id)
    async with web_client(*EXECUTION_BEANS, *HOOK_BEANS, callers=callers, overrides=world.overrides()) as client:
        world.clock.advance(minutes=4)
        answer(client.get("/v1/runs", headers=bearer("ana-session")), "listRuns", 200)
        touched = (world.state.heartbeats, world.state.sessions[session.id].last_activity_at)
        answer(client.get("/v1/runs", headers=bearer("ana")), "listRuns", 200)
        by_device = world.state.heartbeats
        beat = client.post(f"/v1/sessions/{handle}/heartbeat", json={"activity": False}, headers=bearer("ana-session"))
        answer(beat, "heartbeatSession", 200)
    assert touched == (1, START + dt.timedelta(minutes=4))  # a call is activity: the lease and the last activity move
    assert by_device == 1
    assert world.state.heartbeats == 2  # the heartbeat itself beats once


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


def test_a_step_of_a_run_without_a_playbook_reads_with_its_last_checkpoint_now_and_as_of_a_moment(
    client: PyFlyTestClient,
) -> None:
    """R52.8 resumes any step from its last checkpoint, so getRun answers it for a run started with its own steps as
    it does for a playbook's: the newest one listStepCheckpoints lists, read now and as of a moment after it."""
    run = run_of(client, session_of(client), {"name": "validate data"})
    path = f"/v1/runs/{run['id']}/steps/{run['steps'][0]['id']}"
    answer(client.post(f"{path}/transitions", json={"event": "start"}, headers=bearer("ana")), "transitionStep", 200)
    noted = client.post(f"{path}/checkpoints", json={"note": "Validated 3 of 5 tables"}, headers=bearer("ana"))
    checkpoint = answer(noted, "postCheckpoint", 201)
    listed = answer(client.get(f"{path}/checkpoints", headers=bearer("ana")), "listStepCheckpoints", 200)["items"]
    assert [found["id"] for found in listed] == [checkpoint["id"]]

    read = client.get(f"/v1/runs/{run['id']}", headers=bearer("ana"))
    past = client.get(f"/v1/runs/{run['id']}?as_of={read.headers['baton-journal-position']}", headers=bearer("ana"))

    assert answer(read, "getRun", 200)["steps"][0]["last_checkpoint"] == listed[0]
    assert answer(past, "getRun", 200)["steps"][0]["last_checkpoint"] == listed[0]


def test_a_step_of_a_run_without_a_playbook_its_ended_session_left_unverified_resumes_from_its_last_checkpoint(
    client: PyFlyTestClient,
) -> None:
    """AC-237 on a run started with its own steps: the end of the session records the step's last checkpoint, which
    getRun shows the unverified step with and resumeStep answers the running step with."""
    session = session_of(client)
    run = run_of(client, session, {"name": "validate data", "assignee_member": encode("mbr", member("ana"))})
    path = f"/v1/runs/{run['id']}/steps/{run['steps'][0]['id']}"
    answer(client.post(f"{path}/transitions", json={"event": "start"}, headers=bearer("ana")), "transitionStep", 200)
    answer(client.post(f"/v1/sessions/{session}:end", json={"reason": "cli"}, headers=bearer("ana")), "endSession", 202)
    latest = answer(client.get(f"{path}/checkpoints", headers=bearer("ana")), "listStepCheckpoints", 200)["items"][0]

    stopped = answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200)["steps"][0]
    fresh = session_of(client, host="host-2")
    answer(client.post(f"/v1/runs/{run['id']}:carry", json={"session": fresh}, headers=bearer("ana")), "carryRun", 200)
    resumed = answer(client.post(f"{path}:resume", json={"session": fresh}, headers=bearer("ana")), "resumeStep", 200)

    assert latest["cause"] == "session_ended"
    assert (stopped["state"], stopped["last_checkpoint"]) == ("unverified", latest)
    assert (resumed["state"], resumed["last_checkpoint"]) == ("running", latest)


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
    by_agent = client.post(
        f"/v1/decisions/{decision['id']}:decide", json={"chosen": "B"}, headers=bearer("ana", **{"If-Match": '"1"'})
    )
    assert answer(by_agent, "decide", 403)["slug"] == "person-required"  # her device token is not Ana (AC-134)
    decided = client.post(
        f"/v1/decisions/{decision['id']}:decide",
        json={"chosen": "B"},
        headers=bearer("ana-console", **{"If-Match": '"1"'}),
    )
    assert answer(decided, "decide", 200)["chosen"] == "B"
    assert decided.headers["etag"] == '"2"'
    ended = answer(client.post(f"/v1/runs/{run['id']}:end", json={}, headers=bearer("ana")), "endRun", 200)
    assert ended["state"] == "done"


def readout(client: PyFlyTestClient, session: str, *steps: dict[str, Any]) -> dict[str, Any]:
    body = {
        "goal": "EU pricing readout",
        "mode": "auto",
        "kind_of_work": "market-research",
        "estimate_minutes": 60,
        "session": session,
        "steps": list(steps),
    }
    return answer(client.post("/v1/runs", json=body, headers=bearer("ana")), "startRun", 201)


def end(client: PyFlyTestClient, run: dict[str, Any], who: str = "ana", **body: Any) -> Any:
    return client.post(f"/v1/runs/{run['id']}:end", json=body, headers=bearer(who))


def test_a_run_ended_with_a_step_open_is_ended_names_who_and_why_and_lists_by_its_state(
    client: PyFlyTestClient,
) -> None:
    """R28.4, D423: a run ended with a reason while a step is open is ended, not done; it answers who ended it and
    why, and listRuns finds it by that state."""
    session = session_of(client)
    stopped = readout(client, session, {"name": "write the readout"})
    ended = answer(end(client, stopped, reason=MOVED), "endRun", 200)
    assert (ended["state"], ended["ended_by"]["id"]) == ("ended", encode("mbr", member("ana")))
    assert (ended["end_reason"]["text"], ended["end_reason"]["author"]["display_name"]) == (MOVED, "Ana")
    assert ended["end_reason"]["framed"].startswith("[baton: text by Ana,")

    finished = readout(client, session)
    done = answer(end(client, finished), "endRun", 200)
    assert (done["state"], done["ended_by"]["display_name"], done["end_reason"]) == ("done", "Ana", None)

    listed = answer(client.get("/v1/runs?state=ended", headers=bearer("ben")), "listRuns", 200)
    assert [found["id"] for found in listed["items"]] == [stopped["id"]]
    listed = answer(client.get("/v1/runs?state=done", headers=bearer("ben")), "listRuns", 200)
    assert [found["id"] for found in listed["items"]] == [finished["id"]]
    read = answer(client.get(f"/v1/runs/{stopped['id']}", headers=bearer("ben")), "getRun", 200)
    assert (read["state"], read["ended_by"]["display_name"], read["end_reason"]["text"]) == ("ended", "Ana", MOVED)
    live = answer(client.get(f"/v1/runs/{readout(client, session)['id']}", headers=bearer("ana")), "getRun", 200)
    assert (live["ended_by"], live["end_reason"]) == (None, None)


def test_a_run_names_who_started_it_and_keeps_them_when_a_handoff_moves_its_owner(
    client: PyFlyTestClient, world: Slice
) -> None:
    """``Run.started_by`` is the run.started entry's attribution ("started by Ana"): her device's token started it,
    with no session of its own; an accepted handoff gives the run to Ben, and the run still names Ana."""
    run = readout(client, session_of(client), {"name": "write the readout"})
    started = run["started_by"]
    assert (started["member"]["display_name"], started["session"], started["trust"], started["at"]) == (
        "Ana",
        None,
        "device_hook",
        run["started_at"],
    )
    stored = next(found for found in world.state.runs.values() if encode("run", found.id) == run["id"])
    stored.hand_over(to_member=member("ben"), to_session=None)
    read = answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200)
    assert (read["owner"]["display_name"], read["started_by"]) == ("Ben", started)


def test_a_maintainer_ends_another_members_run_and_a_contributor_may_not(client: PyFlyTestClient, world: Slice) -> None:
    """AC-423 (D453): Lea maintains the project and ends Ana's run with a reason; Ben, a contributor, is refused
    with 403 naming who may; Lea's agent on her device token needs Lea herself (ADR 0044)."""
    world.identity.names[member("lea")] = "Lea"
    world.projects.maintainers.add(member("lea"))
    run = readout(client, session_of(client), {"name": "write the readout"})
    refused = answer(end(client, run, "ben-console", reason="Not mine to stop"), "endRun", 403)
    assert refused["slug"] == "forbidden"
    assert "the run's owner or a maintainer of its project" in refused["detail"]
    by_agent = answer(end(client, run, "lea", reason=MOVED), "endRun", 403)
    assert by_agent["slug"] == "person-required"
    ended = answer(end(client, run, "lea-console", reason=MOVED), "endRun", 200)
    assert (ended["state"], ended["ended_by"]["display_name"]) == ("ended", "Lea")
    assert ended["end_reason"]["author"]["display_name"] == "Lea"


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
    first = decision["options"][0]  # each option is the question author's text, framed as theirs
    assert (first["letter"], first["text"], first["author"]["display_name"]) == ("A", "Yes", "Ana")
    assert first["framed"].startswith("[baton: text by Ana,")
    short = client.post(f"/v1/decisions/{decision['id']}:withdraw", json={"reason": "no"}, headers=bearer("ana"))
    assert answer(short, "withdrawDecision", 422)["slug"] == "validation"
    listed = answer(
        client.get(f"/v1/decisions?run={run['id']}&state=taken", headers=bearer("ana")), "listDecisions", 200
    )
    assert [item["id"] for item in listed["items"]] == [decision["id"]]
    read = client.get(f"/v1/decisions/{decision['id']}", headers=bearer("ana"))
    assert answer(read, "getDecision", 200)["id"] == decision["id"]


def test_a_decision_answers_the_deadline_it_was_asked_with_and_refuses_one_already_past(
    client: PyFlyTestClient,
) -> None:
    """AC-515 (R28.15, D748): the asker says when the answer is needed; it is shown, never enforced."""
    run = run_of(client, session_of(client))
    body = {
        "run": run["id"],
        "question": "Which fee tier do we test first?",
        "options": [{"letter": "A", "text": "One percent"}, {"letter": "B", "text": "Flat fee"}],
        "recommended": "A",
        "mode": "guided",
        "addressee": encode("mbr", member("ana")),
        "due_at": "2026-12-28T17:00:00Z",
    }
    asked = answer(client.post("/v1/decisions", json=body, headers=bearer("ana")), "createDecision", 201)
    read = answer(client.get(f"/v1/decisions/{asked['id']}", headers=bearer("ana")), "getDecision", 200)
    past = client.post("/v1/decisions", json={**body, "due_at": "2026-01-02T09:00:00Z"}, headers=bearer("ana"))
    assert (asked["due_at"], read["due_at"]) == ("2026-12-28T17:00:00.000000Z", "2026-12-28T17:00:00.000000Z")
    assert [error["pointer"] for error in answer(past, "createDecision", 422)["errors"]] == ["/due_at"]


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


def test_a_run_starts_with_the_accountable_and_the_team_each_step_names(client: PyFlyTestClient) -> None:
    """``StepCreate`` takes ``accountable`` and ``assignee_team`` (R54.1, R54.2): a step answers to the person it
    names, the others to the run's owner, and a team nobody knows is refused at its own field."""
    ana, ben = encode("mbr", member("ana")), encode("mbr", member("ben"))
    run = run_of(client, session_of(client), {"name": "desk research"}, {"name": "check figures", "accountable": ben})
    assert [step["accountable"]["id"] for step in run["steps"]] == [ana, ben]
    body = {
        "goal": "ship refunds",
        "session": session_of(client, host="laptop"),
        "steps": [{"name": "check figures", "assignee_team": encode("team", uuid.uuid4())}],
    }
    refused = answer(client.post("/v1/runs", json=body, headers=bearer("ana")), "startRun", 422)
    assert [(error["pointer"], error["message"]) for error in refused["errors"]] == [
        ("/steps/0/assignee_team", "unknown team")
    ]


@pytest.mark.parametrize(("field", "prefix"), [("assignee_member", "mbr"), ("assignee_agent", "agt")])
def test_an_added_step_with_an_unknown_holder_is_refused_at_its_own_field(
    client: PyFlyTestClient, field: str, prefix: str
) -> None:
    """``StepCreate`` names the holder in ``assignee_member`` or ``assignee_agent``: the 422 points there."""
    run = run_of(client, session_of(client))
    body = {"steps": [{"name": "desk research"}, {"name": "interviews", field: encode(prefix, uuid.uuid4())}]}
    refused = answer(client.post(f"/v1/runs/{run['id']}/steps", json=body, headers=bearer("ana")), "addSteps", 422)
    assert [error["pointer"] for error in refused["errors"]] == [f"/steps/1/{field}"]


@pytest.mark.parametrize(
    ("field", "prefix"), [("assignee_member", "mbr"), ("assignee_agent", "agt"), ("assignee_lane", "lan")]
)
def test_a_step_update_with_an_unknown_holder_is_refused_at_its_own_field(
    client: PyFlyTestClient, field: str, prefix: str
) -> None:
    run = run_of(client, session_of(client), {"name": "design"})
    path = f"/v1/runs/{run['id']}/steps/{run['steps'][0]['id']}"
    changed = client.patch(
        path, json={field: encode(prefix, uuid.uuid4())}, headers=bearer("ana", **{"If-Match": '"1"'})
    )
    assert [error["pointer"] for error in answer(changed, "updateStep", 422)["errors"]] == [f"/{field}"]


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
            path,
            json={"responsible": {"member": ben}, "informed_add": [{"member": ben}]},
            headers=bearer("ana-console"),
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
    no_reason = client.post(path, json={"responsible": None}, headers=bearer("ana-console"))
    assert answer(no_reason, "assignStep", 422)["slug"] == "reason-required"
    responsible_only = client.post(path, json={"accountable": ben, "reason": "x" * 12}, headers=bearer("ben-console"))
    assert answer(responsible_only, "assignStep", 403)["slug"] == "forbidden"
    lane = client.post(
        path, json={"informed_add": [{"lane": encode("lan", member("x"))}]}, headers=bearer("ana-console")
    )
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


@pytest.mark.parametrize(
    "sent",
    ["2026-12-23T19:19:43Z", "2026-12-23T21:19:43+02:00"],
    ids=["whole-seconds-in-utc", "another-offset"],
)
def test_a_heartbeat_takes_its_turn_start_in_any_rfc_3339_form_with_an_offset_and_keeps_it_in_utc(
    client: PyFlyTestClient, sent: str
) -> None:
    """The contract types ``turn_started_at`` as a date-time: whole seconds and another offset are the same moment."""
    session = session_of(client)
    beat = client.post(f"/v1/sessions/{session}/heartbeat", json={"turn_started_at": sent}, headers=bearer("ana"))
    answer(beat, "heartbeatSession", 200)
    read = answer(client.get(f"/v1/sessions/{session}", headers=bearer("ana")), "getSession", 200)
    assert read["turn_started_at"] == "2026-12-23T19:19:43.000000Z"


@pytest.mark.parametrize(
    "sent", ["2026-12-23T19:19:43", "9999-12-31T23:59:59-23:59"], ids=["without-an-offset", "past-the-last-moment"]
)
def test_a_heartbeat_refuses_a_turn_start_that_names_no_moment(client: PyFlyTestClient, sent: str) -> None:
    session = session_of(client)
    beat = client.post(f"/v1/sessions/{session}/heartbeat", json={"turn_started_at": sent}, headers=bearer("ana"))
    problem = answer(beat, "heartbeatSession", 422)
    assert (problem["slug"], problem["detail"]) == ("validation", "Not an RFC 3339 time.")
    assert [error["pointer"] for error in problem["errors"]] == ["/turn_started_at"]


def test_a_new_run_answers_the_calibration_of_the_last_complete_block_of_twenty_runs_of_its_kind_of_work(
    client: PyFlyTestClient, world: Slice
) -> None:
    """AC-109: the last complete block of 20 finished backend runs of Payments took 1.4 times their estimates
    (median), so a run started with a backend step estimated at 60 minutes answers the ratio 1.4 and a suggested
    estimate of 84 minutes. The 5 newer runs of the block being filled count in no number, so the start agrees with
    getCalibration and two starts cannot be subtracted to show one run (OQ-171). A replay of the start answers the
    calibration as first computed; reads of the run leave it out."""
    people = [uuid.UUID(int=n) for n in (1, 2, 3)]
    filling = [(60, 180.0, people[0])] * 5
    block = [(60, 60 * ratio, people[n % 3]) for n, ratio in enumerate([1.6] * 6 + [1.4] * 8 + [1.2] * 6)]
    world.state.calibration_rows = [*filling, *block]
    body = {
        "goal": "ship refunds",
        "mode": "auto",
        "kind_of_work": "backend",
        "estimate_minutes": 60,
        "session": session_of(client),
        "steps": [{"name": "api", "estimate_minutes": 60}],
    }
    headers = bearer("ana", **{"Idempotency-Key": "start:refunds"})
    started = answer(client.post("/v1/runs", json=body, headers=headers), "startRun", 201)
    assert started.get("calibration") == {
        "project": started["project"],
        "kind_of_work": "backend",
        "runs_counted": 20,
        "median_ratio": 1.4,
        "suggested_minutes": 84,
    }
    read = answer(
        client.get(
            "/v1/calibration", params={"kind_of_work": "backend", "project": started["project"]}, headers=bearer("ana")
        ),
        "getCalibration",
        200,
    )
    assert read == {**started["calibration"], "suggested_minutes": None}

    world.state.calibration_rows = [(60, 120.0, people[n % 3]) for n in range(20)] + world.state.calibration_rows
    replay = client.post("/v1/runs", json=body, headers=headers)
    assert replay.headers["idempotency-replayed"] == "true"
    assert answer(replay, "startRun", 201)["calibration"] == started["calibration"]
    assert "calibration" not in answer(client.get(f"/v1/runs/{started['id']}", headers=bearer("ana")), "getRun", 200)
    listed = answer(client.get("/v1/runs", headers=bearer("ana")), "listRuns", 200)
    assert [run["id"] for run in listed["items"] if "calibration" not in run] == [started["id"]]
