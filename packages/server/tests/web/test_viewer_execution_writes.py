"""A viewer's writes to execution over HTTP (ADR 0048, D200): the authentication filter marks every operation the
contract marks ``viewer: refused`` (``VIEWER_REFUSED_OPERATIONS``), and each of execution's writes answers 403
``forbidden`` to a viewer of the project, their console included, while the viewer's session itself still starts
and reads. Every answer is checked against contracts/openapi.yaml."""

from collections.abc import AsyncIterator, Callable

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import encode
from baton_server.shared.kernel.principal import OrgRole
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

CALLERS = {"ana": device_caller("ana"), "ana-console": console_caller("ana", OrgRole.MEMBER)}
ITEM = "T-ihu5cyodam75"
SESSION = {"host_kind": "claude-code", "host_session_id": "ana-host", "repo": {"remote": "github.com/acme/payments"}}
GUIDED = {
    "project": encode("prj", PROJECT),
    "question": "Stop the survey?",
    "options": [{"letter": "A", "text": "Stop"}, {"letter": "B", "text": "Go on"}],
    "recommended": "A",
    "mode": "guided",
}

Write = tuple[str, str, str, dict[str, object]]
"""Who calls, the path, the operation and the body."""


@pytest.fixture
def world() -> Slice:
    return Slice()


@pytest.fixture
async def client(world: Slice) -> AsyncIterator[PyFlyTestClient]:
    async with web_client(*EXECUTION_BEANS, *HOOK_BEANS, callers=CALLERS, overrides=world.overrides()) as started:
        yield started


def created(client: PyFlyTestClient, path: str, operation: str, body: dict[str, object]) -> str:
    return answer(client.post(path, json=body, headers=bearer("ana")), operation, 201)["id"]


def activity_of(client: PyFlyTestClient, world: Slice, session: str) -> str:
    world.items.add(ITEM, PROJECT)
    return created(client, "/v1/activities", "startActivity", {"item": ITEM, "title": "survey", "session": session})


def decision_for_ana(client: PyFlyTestClient) -> str:
    return created(client, "/v1/decisions", "createDecision", {**GUIDED, "addressee": encode("mbr", member("ana"))})


def start_activity(client: PyFlyTestClient, world: Slice, session: str) -> Write:
    world.items.add(ITEM, PROJECT)
    return "ana", "/v1/activities", "startActivity", {"item": ITEM, "title": "survey", "session": session}


def transition_activity(client: PyFlyTestClient, world: Slice, session: str) -> Write:
    activity = activity_of(client, world, session)
    return "ana", f"/v1/activities/{activity}/transitions", "transitionActivity", {"event": "succeed"}


def checkpoint_activity(client: PyFlyTestClient, world: Slice, session: str) -> Write:
    activity = activity_of(client, world, session)
    return "ana", f"/v1/activities/{activity}/checkpoints", "postActivityCheckpoint", {"note": "halfway"}


def post_status(client: PyFlyTestClient, world: Slice, session: str) -> Write:
    return "ana", f"/v1/sessions/{session}/status", "postStatusBlock", {"text": "- **Done:** viewer text"}


def create_decision(client: PyFlyTestClient, world: Slice, session: str) -> Write:
    return "ana", "/v1/decisions", "createDecision", {**GUIDED, "addressee": encode("mbr", member("ben"))}


def decide(client: PyFlyTestClient, world: Slice, session: str) -> Write:
    return "ana-console", f"/v1/decisions/{decision_for_ana(client)}:decide", "decide", {"chosen": "A"}


def withdraw_decision(client: PyFlyTestClient, world: Slice, session: str) -> Write:
    path = f"/v1/decisions/{decision_for_ana(client)}:withdraw"
    return "ana", path, "withdrawDecision", {"reason": "the survey moved to another team"}


def end_lane(client: PyFlyTestClient, world: Slice, session: str) -> Write:
    lane = created(client, f"/v1/sessions/{session}/lanes", "startLane", {"label": "reviewer"})
    return "ana", f"/v1/sessions/{session}/lanes/{lane}:end", "endLane", {"outcome": "done"}


def run_of(client: PyFlyTestClient, session: str) -> tuple[str, str]:
    """A run of Ana's session with one step: its id and the step's."""
    body = {"goal": "Size the Nordic market", "mode": "auto", "session": session, "steps": [{"name": "survey"}]}
    run = answer(client.post("/v1/runs", json=body, headers=bearer("ana")), "startRun", 201)
    return run["id"], run["steps"][0]["id"]


def add_steps(client: PyFlyTestClient, world: Slice, session: str) -> Write:
    run, _ = run_of(client, session)
    return "ana", f"/v1/runs/{run}/steps", "addSteps", {"steps": [{"name": "interviews"}]}


def transition_step(client: PyFlyTestClient, world: Slice, session: str) -> Write:
    run, step = run_of(client, session)
    return "ana", f"/v1/runs/{run}/steps/{step}/transitions", "transitionStep", {"event": "start"}


def take_step(client: PyFlyTestClient, world: Slice, session: str) -> Write:
    run, step = run_of(client, session)
    return "ana", f"/v1/runs/{run}/steps/{step}:take", "takeStep", {}


def post_step_checkpoint(client: PyFlyTestClient, world: Slice, session: str) -> Write:
    run, step = run_of(client, session)
    path = f"/v1/runs/{run}/steps/{step}/transitions"
    answer(client.post(path, json={"event": "start"}, headers=bearer("ana")), "transitionStep", 200)
    return "ana", f"/v1/runs/{run}/steps/{step}/checkpoints", "postCheckpoint", {"note": "halfway"}


def end_run(client: PyFlyTestClient, world: Slice, session: str) -> Write:
    run, _ = run_of(client, session)
    return "ana", f"/v1/runs/{run}:end", "endRun", {"reason": "stopped"}


def post_run_note(client: PyFlyTestClient, world: Slice, session: str) -> Write:
    run, _ = run_of(client, session)
    return "ana", f"/v1/runs/{run}/notes", "postRunNote", {"text": "Four of nine reports read"}


def send_run_message(client: PyFlyTestClient, world: Slice, session: str) -> Write:
    run, _ = run_of(client, session)
    body: dict[str, object] = {
        "kind": "question",
        "text": "Which sources first?",
        "to_member": encode("mbr", member("ben")),
    }
    return "ana", f"/v1/runs/{run}/messages", "sendRunMessage", body


def ack_run_message(client: PyFlyTestClient, world: Slice, session: str) -> Write:
    run, _ = run_of(client, session)
    message = created(client, f"/v1/runs/{run}/messages", "sendRunMessage", {"kind": "notice", "text": "Sources in"})
    return "ana", f"/v1/messages/{message}:ack", "ackRunMessage", {}


WRITES: dict[str, Callable[[PyFlyTestClient, Slice, str], Write]] = {
    "startActivity": start_activity,
    "transitionActivity": transition_activity,
    "postActivityCheckpoint": checkpoint_activity,
    "postStatusBlock": post_status,
    "createDecision": create_decision,
    "decide": decide,
    "withdrawDecision": withdraw_decision,
    "endLane": end_lane,
    "addSteps": add_steps,
    "transitionStep": transition_step,
    "takeStep": take_step,
    "postCheckpoint": post_step_checkpoint,
    "endRun": end_run,
    "postRunNote": post_run_note,
    "sendRunMessage": send_run_message,
    "ackRunMessage": ack_run_message,
}


@pytest.mark.parametrize("operation", list(WRITES))
def test_a_viewer_of_the_project_is_refused_every_execution_write(
    operation: str, client: PyFlyTestClient, world: Slice
) -> None:
    started = client.post("/v1/sessions", json=SESSION, headers=bearer("ana"))
    session = answer(started, "startSession", 201)["session"]["id"]
    who, path, called, body = WRITES[operation](client, world, session)
    world.projects.viewers.add(member("ana"))  # lowered to viewer: the next call reads the role again

    refused = answer(client.post(path, json=body, headers=bearer(who, **{"If-Match": '"1"'})), called, 403)

    assert (refused["slug"], refused["role"]) == ("forbidden", "viewer")
    assert answer(client.get(f"/v1/sessions/{session}", headers=bearer("ana")), "getSession", 200)["id"] == session
