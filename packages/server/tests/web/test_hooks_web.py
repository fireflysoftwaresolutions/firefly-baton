"""The hook endpoints over HTTP, as the CLI uses them: ``startSession`` (and its replay with a new token),
``postSessionEvent``, ``postGitEvent`` and ``replaySession``, every answer checked against contracts/openapi.yaml.

The last tests run the CLI's own code against this server: its recorded canonical events, its replay batch builder
and the adoption of the server's session ids, and its hook entry from a host payload to the host's output, with the
CLI's transport sending each call to the server in this process.
"""

import json
import subprocess
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient

from baton_cli.hook import entry as hook_entry
from baton_cli.hook.buffer import BufferedEvent
from baton_cli.hook.transport import Response
from baton_cli.replay import _adopt_sessions, build_batch
from baton_protocol.ids import decode, encode
from baton_protocol.problems import ProblemType
from baton_server.coordination.application.claims import ClaimSpec
from baton_server.coordination.domain.claims import Mode, ResourceKind
from baton_server.coordination.domain.policy import CoordinationPolicy, Enforcement
from baton_server.execution.application.ports import KnowledgeGateway, SourceRef
from baton_server.execution.domain.sessions import SessionState
from baton_server.identity.domain.tokens import TokenKind
from baton_server.integration.hooks.answers import SHELL_NOTE, UNCOORDINATED
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Unauthorized
from baton_server.shared.kernel.principal import (
    CallerAuthenticator,
    OrgRole,
    Principal,
    PrincipalKind,
    RefusedCaller,
    Scope,
    Surface,
    with_refused_caller,
)
from packages.server.tests.unit.coordination.builders import SOURCE
from packages.server.tests.unit.execution.slices import (
    EXECUTION_BEANS,
    HOOK_BEANS,
    INSTALL,
    PROJECT,
    Briefings,
    Slice,
    console_caller,
    device_caller,
    member,
)
from packages.server.tests.web.support import TokenCallers, answer, bearer, web_client

FIXTURES = Path(__file__).resolve().parents[3] / "cli" / "tests" / "fixtures" / "hosts" / "claude-code-2.1.353"
DELEGATED = Principal(
    org_id=device_caller("ana").org_id,
    kind=PrincipalKind.MEMBER,
    scopes=frozenset({Scope.READ, Scope.CLAIMS}),
    trust=TrustLevel.SERVICE,
    surface=Surface.API_TOKENS,
    member_id=member("ana"),
    service_account_id=uuid.uuid5(uuid.NAMESPACE_URL, "service-account:reporting"),
    on_behalf_of=member("ana"),
    token_kind=TokenKind.DELEGATED.value,
)
"""A service account's delegated token acting for Ana: no device and no session of its own."""
CALLERS = {
    "ana": device_caller("ana"),
    "ben": device_caller("ben"),
    "reporting": DELEGATED,
    "ana-console": console_caller("ana", OrgRole.MEMBER),
}


def fixture_event(name: str, **changes: Any) -> dict[str, Any]:
    """A canonical event the CLI recorded for a real Claude Code payload, pointed at this test's repository."""
    event = json.loads((FIXTURES / f"{name}.event.json").read_text(encoding="utf-8"))
    event["repo"]["remote"] = "github.com/acme/payments"
    event.update(changes)
    return event


@pytest.fixture
def world() -> Slice:
    return Slice(policy=CoordinationPolicy(enforcement=Enforcement.ENFORCE))


@pytest.fixture
async def client(world: Slice) -> AsyncIterator[PyFlyTestClient]:
    async with web_client(*EXECUTION_BEANS, *HOOK_BEANS, callers=CALLERS, overrides=world.overrides()) as started:
        yield started


def start(client: PyFlyTestClient, who: str = "ana", key: str = "start:1", **changes: Any) -> Any:
    event = fixture_event("SessionStart", **changes)
    event["host"]["session_id"] = f"{who}-host"
    return client.post("/v1/sessions", json=event, headers=bearer(who, **{"Idempotency-Key": key}))


def test_a_hook_start_answers_session_started_with_its_token_and_the_briefing(
    client: PyFlyTestClient, world: Slice
) -> None:
    body = answer(start(client), "startSession", 201)
    assert body["resumed"] is False
    assert body["session"]["project"] == {"id": body["briefing"]["project"], "key": "acme/payments"}
    assert body["session"]["device"]["name"] == "ana-mbp"
    assert body["session_token"]["token"]
    assert body["session_token"]["token_info"]["session"] == body["session"]["id"]
    assert body["answer"]["coordinated"] is True
    assert f"baton session: {body['session']['id']}" in body["answer"]["text"]
    assert body["answer"]["text"].startswith("baton briefing for acme/payments")
    assert body["answer"]["policy"]["enforcement"] == "enforce"
    assert world.types() == ["session.started"]


class FullBriefing(Briefings):
    """A briefing whose text takes every character the hook answer leaves it."""

    text = ""

    async def briefing_body(
        self,
        principal: Principal,
        session_id: uuid.UUID,
        *,
        reserve: int = 0,
        adopted: Sequence[uuid.UUID] = (),
        adopting: int = 0,
        recall: bool = False,
    ) -> Mapping[str, Any]:
        header = "baton briefing for acme/payments"
        lines = [header, *("- " + "x" * 98 for _ in range(30))]
        while len("\n".join(lines)) > 2_000 - reserve:
            lines.pop()
        self.text = "\n".join(lines)
        return {**await super().briefing_body(principal, session_id, reserve=reserve), "text": self.text}


async def test_a_full_briefing_keeps_the_session_handle_and_the_check_line_whole(world: Slice) -> None:
    """AC-481: A shell command that writes a file is caught at commit."""
    full = FullBriefing()
    overrides = {**world.overrides(), KnowledgeGateway: full}
    async with web_client(*EXECUTION_BEANS, *HOOK_BEANS, callers=CALLERS, overrides=overrides) as client:
        body = answer(start(client), "startSession", 201)

    text = body["answer"]["text"]
    assert len(text) <= 2_000
    assert text.splitlines()[-2:] == [f"baton session: {body['session']['id']}", SHELL_NOTE]  # never cut (D330)
    assert text.splitlines()[:-2] == full.text.splitlines(), "the composer made room: no briefing line is cut"
    assert text.endswith(
        "\nshell commands that write files are not checked before they run; the git hooks catch them at commit."
    )


def test_a_replayed_start_answers_the_same_session_with_a_new_token(client: PyFlyTestClient, world: Slice) -> None:
    first = answer(start(client), "startSession", 201)
    again = start(client)
    replayed = answer(again, "startSession", 201)
    assert again.headers["idempotency-replayed"] == "true"
    assert replayed["session"]["id"] == first["session"]["id"]
    assert replayed["session_token"]["token"] != first["session_token"]["token"]
    session_id = decode(first["session"]["id"], "ses")
    assert world.identity.ended_tokens == [session_id]
    assert len(world.state.sessions) == 1


def test_a_cli_start_request_of_a_live_host_session_resumes_it(client: PyFlyTestClient) -> None:
    first = answer(start(client), "startSession", 201)
    request = {
        "host_kind": "claude-code",
        "host_session_id": "ana-host",
        "repo": {"remote": "github.com/acme/payments"},
    }
    resumed = answer(client.post("/v1/sessions", json=request, headers=bearer("ana")), "startSession", 200)
    assert resumed["resumed"] is True
    assert resumed["session"]["id"] == first["session"]["id"]


def test_a_start_request_names_the_project_and_the_place_it_works_in(client: PyFlyTestClient, world: Slice) -> None:
    study = uuid.uuid5(uuid.NAMESPACE_URL, "project:fee-study")
    report = uuid.uuid5(uuid.NAMESPACE_URL, "source:fee-report")
    world.projects.also_visible.add(study)
    world.projects.sources[report] = SourceRef(report, "documents", "EU fee report", frozenset({PROJECT, study}))
    request = {
        "host_kind": "mcp:claude-ai",
        "project": encode("prj", study),
        "place": {"source": encode("src", report), "part": {"kind": "section", "label": "3 Fees by country"}},
    }
    body = answer(client.post("/v1/sessions", json=request, headers=bearer("ana")), "startSession", 201)
    session = world.state.sessions[decode(body["session"]["id"], "ses")]
    assert (session.project_id, session.source_id) == (study, report)
    assert body["session"]["place"]["part"] == {"kind": "section", "label": "3 Fees by country"}


def test_a_start_request_for_a_project_the_member_cannot_see_answers_not_found(client: PyFlyTestClient) -> None:
    request = {"host_kind": "mcp:claude-ai", "project": encode("prj", uuid.uuid4())}
    answer(client.post("/v1/sessions", json=request, headers=bearer("ana")), "startSession", 404)


def test_an_event_with_a_field_the_contract_does_not_name_is_refused(client: PyFlyTestClient) -> None:
    session = answer(start(client), "startSession", 201)["session"]["id"]
    event = fixture_event("PreToolUse.Edit")
    event["host"]["cwd"] = "/Users/dev/src/demo"
    refused = client.post(f"/v1/sessions/{session}/events", json=event, headers=bearer("ana"))
    problem = answer(refused, "postSessionEvent", 422)
    assert [error["pointer"] for error in problem["errors"]] == ["/host/cwd"]


async def test_an_edit_inside_anothers_claim_is_denied_in_enforce_with_the_holder_named(
    client: PyFlyTestClient, world: Slice
) -> None:
    ben = decode(answer(start(client, "ben", "start:ben"), "startSession", 201)["session"]["id"], "ses")
    ana = answer(start(client), "startSession", 201)["session"]["id"]
    claim = await world.coordination.claims.request(
        session_caller("ben", ben),
        ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("notes.txt",), mode=Mode.EXCLUSIVE),
    )
    response = client.post(
        f"/v1/sessions/{ana}/events",
        json=fixture_event("PreToolUse.Edit"),
        headers=bearer("ana", **{"Idempotency-Key": "edit:1"}),
    )
    body = answer(response, "postSessionEvent", 200)
    assert body["decision"] == "deny"
    assert body["conflicts"][0]["claim"] == encode("clm", claim.claim.id)
    assert body["conflicts"][0]["holder"]["device"]["name"] == "ben-mbp"
    assert "notes.txt is held by Ben (Claude Code on ben-mbp)" in body["text"]
    assert "edit.inside_foreign_claim" in world.types()


def test_a_free_path_is_claimed_automatically_and_the_event_counts_once(client: PyFlyTestClient, world: Slice) -> None:
    ana = answer(start(client), "startSession", 201)["session"]["id"]
    headers = bearer("ana", **{"Idempotency-Key": "edit:2"})
    first = answer(
        client.post(f"/v1/sessions/{ana}/events", json=fixture_event("PreToolUse.Edit"), headers=headers),
        "postSessionEvent",
        200,
    )
    again = client.post(f"/v1/sessions/{ana}/events", json=fixture_event("PreToolUse.Edit"), headers=headers)
    assert [g["path"] for g in first["granted"]] == ["notes.txt"]
    assert again.headers["idempotency-replayed"] == "true"
    assert answer(again, "postSessionEvent", 200)["granted"] == first["granted"]
    assert len(world.claims_store.rows) == 1


async def test_an_edit_in_a_repository_bound_to_no_project_proceeds_and_writes_nothing() -> None:
    """AC-5 (in part: the one-line briefing): An unbound repository is not coordinated."""
    unbound = Slice(policy=CoordinationPolicy(enforcement=Enforcement.ENFORCE))
    unbound.projects.project = None
    async with web_client(*EXECUTION_BEANS, *HOOK_BEANS, callers=CALLERS, overrides=unbound.overrides()) as client:
        started = answer(start(client), "startSession", 201)
        written = list(unbound.types())
        edit = client.post(
            f"/v1/sessions/{started['session']['id']}/events",
            json=fixture_event("PreToolUse.Edit"),
            headers=bearer("ana", **{"Idempotency-Key": "edit:unbound"}),
        )
        edited = answer(edit, "postSessionEvent", 200)

    assert (started["answer"]["coordinated"], started["answer"]["text"].splitlines()[0]) == (False, UNCOORDINATED)
    assert (edited["coordinated"], edited["decision"], edited["granted"], edited["text"]) == (
        False,
        "allow",
        [],
        UNCOORDINATED,
    )
    assert (unbound.claims_store.rows, unbound.types()) == ({}, written)


def test_a_sub_agents_hook_calls_are_a_lane_of_its_host_session_and_start_no_session(
    client: PyFlyTestClient, world: Slice
) -> None:
    """AC-469 (in part: Live lists no lane): A sub-agent's work is a lane of its host session."""
    ana = answer(start(client), "startSession", 201)["session"]["id"]
    sub_agent = fixture_event(
        "SubagentStart", client={"seq": 2, "time": "2026-12-21T10:00:00Z", "idempotency_key": "a"}
    )
    sub_agent["host"] |= {"session_id": "ana-host", "agent_type": "test writer"}
    headers = bearer("ana", **{"Idempotency-Key": "agent:1"})
    answer(client.post(f"/v1/sessions/{ana}/events", json=sub_agent, headers=headers), "postSessionEvent", 200)
    edit = fixture_event("PreToolUse.Edit.subagent")
    edit["host"]["session_id"] = "ana-host"
    headers = bearer("ana", **{"Idempotency-Key": "agent-edit:1"})
    answer(client.post(f"/v1/sessions/{ana}/events", json=edit, headers=headers), "postSessionEvent", 200)
    assert [(lane.label, encode("ses", lane.session_id)) for lane in world.state.lanes.values()] == [
        ("test writer", ana)
    ]
    assert [encode("ses", session.id) for session in world.state.sessions.values()] == [ana]
    read = answer(client.get(f"/v1/sessions/{ana}", headers=bearer("ana")), "getSession", 200)
    assert [lane["label"] for lane in read["lanes"]] == ["test writer"]


def test_another_devices_session_is_unknown_to_its_events(client: PyFlyTestClient) -> None:
    ana = answer(start(client), "startSession", 201)["session"]["id"]
    refused = client.post(f"/v1/sessions/{ana}/events", json=fixture_event("PreToolUse.Edit"), headers=bearer("ben"))
    assert answer(refused, "postSessionEvent", 404)["slug"] == "not-found"


@pytest.mark.parametrize("caller", ["reporting", "ana-console"], ids=["delegated", "console"])
def test_a_caller_with_no_device_cannot_post_into_its_members_laptop_session(
    caller: str, client: PyFlyTestClient, world: Slice
) -> None:
    """``postSessionEvent`` takes a baton token or the console session with the claims scope: neither a delegated token
    nor the console holds Ana's laptop session, so an event naming it answers like an unknown id and claims and
    journals nothing in that session's name."""
    ana = answer(start(client), "startSession", 201)["session"]["id"]
    before = world.types()
    refused = client.post(
        f"/v1/sessions/{ana}/events",
        json=fixture_event("PreToolUse.Edit"),
        headers=bearer(caller, **{"Idempotency-Key": f"edit:{caller}"}),
    )
    assert answer(refused, "postSessionEvent", 404)["slug"] == "not-found"
    assert world.types() == before
    assert len(world.claims_store.rows) == 0, "the edit claimed nothing in the laptop session's name"


async def test_a_pre_commit_check_names_the_claim_that_holds_a_staged_path(
    client: PyFlyTestClient, world: Slice
) -> None:
    ben = decode(answer(start(client, "ben", "start:ben"), "startSession", 201)["session"]["id"], "ses")
    await world.coordination.claims.request(
        session_caller("ben", ben), ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("docs/**",))
    )
    ana = answer(start(client), "startSession", 201)["session"]["id"]
    event = {
        "v": 1,
        "event": "commit.intent",
        "repo": {"remote": "github.com/acme/payments", "branch": "main"},
        "session_hint": {"session": ana, "host_kind": "claude-code", "host_session_id": "ana-host"},
        "paths": [{"path": "docs/a.md", "op": "modify"}],
        "held_tokens": [],
        "commit": None,
        "batch": {"index": 0, "count": 1},
        "client": {"time": "2026-12-21T10:00:00Z", "idempotency_key": "git:1:0"},
    }
    body = answer(client.post("/v1/git-events", json=event, headers=bearer("ana")), "postGitEvent", 200)
    assert body["decision"] == "deny"
    assert body["session"]["id"] == ana


async def test_the_clis_replay_batch_is_recorded_once_and_adopted_by_its_session_cache(
    client: PyFlyTestClient, world: Slice, tmp_path: Path
) -> None:
    ana = answer(start(client), "startSession", 201)["session"]["id"]
    offline = fixture_event("SessionStart")
    offline["host"]["session_id"] = "offline-host"
    edit = fixture_event("PostToolUse.Edit")
    edit["host"]["session_id"] = "offline-host"
    edit["client"] = {"seq": 2, "time": "2026-12-21T10:01:00.000000Z", "idempotency_key": "local-1:2", "outage": True}
    known = fixture_event("PostToolUse.Edit")
    known["client"] = {"seq": 7, "time": "2026-12-21T10:02:00.000000Z", "idempotency_key": f"{ana}:7", "outage": True}
    records = [
        BufferedEvent(local_key="local-1", server_session=None, event=offline, at=1.0),
        BufferedEvent(local_key="local-1", server_session=None, event=edit, at=2.0),
        BufferedEvent(local_key=ana, server_session=ana, event=known, at=3.0),
    ]
    batch, taken = build_batch(records, INSTALL, None)
    assert taken == 3
    result = answer(client.post("/v1/replay", json=batch, headers=bearer("ana")), "replaySession", 200)
    assert (result["accepted"], result["duplicates"]) == (2, 0)
    assert [item["local_key"] for item in result["sessions"]] == ["local-1", ana]
    again = answer(client.post("/v1/replay", json=batch, headers=bearer("ana")), "replaySession", 200)
    assert (again["accepted"], again["duplicates"]) == (0, 2)
    assert world.types().count("tool.recorded") == 2
    cache = tmp_path / "sessions"
    cache.mkdir()
    (cache / "claude-code-offline-host.json").write_text(json.dumps({"local_key": "local-1"}), encoding="utf-8")
    _adopt_sessions(tmp_path, result)
    adopted = json.loads((cache / "claude-code-offline-host.json").read_text(encoding="utf-8"))
    assert adopted["session"] == result["sessions"][0]["session"]


def test_a_replay_from_another_installation_is_refused_and_journaled(client: PyFlyTestClient, world: Slice) -> None:
    answer(start(client), "startSession", 201)
    batch = {"install_id_hash": "0e" * 32, "sessions": []}
    refused = client.post("/v1/replay", json=batch, headers=bearer("ana"))
    assert answer(refused, "replaySession", 403)["slug"] == "forbidden"
    assert "access.refused" in world.types()


class LostDeviceCallers(TokenCallers):
    """The test's callers, plus a lost device's token that still resolves to its device but is refused."""

    def __init__(self, lost: Principal) -> None:
        super().__init__(CALLERS)
        self._lost = lost

    async def authenticate_bearer(self, presented: str, request_id: str) -> Principal:
        if presented == "lost":
            refused = Unauthorized("The token was revoked.", slug=ProblemType.TOKEN_REVOKED)
            caller = RefusedCaller(self._lost.org_id, self._lost.member_id, self._lost.device_id)
            raise with_refused_caller(refused, caller)
        return await super().authenticate_bearer(presented, request_id)


async def test_a_lost_devices_replay_is_refused_at_sign_in_and_journaled_with_its_device(world: Slice) -> None:
    lost = CALLERS["ben"]
    overrides = {**world.overrides(), CallerAuthenticator: LostDeviceCallers(lost)}
    async with web_client(*EXECUTION_BEANS, *HOOK_BEANS, callers=CALLERS, overrides=overrides) as client:
        batch = {"install_id_hash": INSTALL, "sessions": []}
        refused = client.post("/v1/replay", json=batch, headers=bearer("lost"))
        assert answer(refused, "replaySession", 401)["slug"] == "token-revoked"
        other = client.post("/v1/sessions", json=fixture_event("SessionStart"), headers=bearer("lost"))
        assert other.status_code == 401
        unknown = client.post("/v1/replay", json=batch, headers=bearer("stolen"))
        assert unknown.status_code == 401
    chains = world.journal_store.entries_by_chain.values()
    entries = [entry for chain in chains for entry in chain if entry.type == "access.refused"]
    assert len(entries) == 1, "only the lost device's replay is journaled, once"
    (entry,) = entries
    assert (entry.subject_type, entry.subject_id) == ("device", str(lost.device_id))
    assert entry.payload["operation"] == "replaySession"
    assert (entry.payload["reason"], entry.payload["target_type"]) == ("forbidden", "device")
    assert (entry.attribution.member_id, entry.attribution.device_id) == (lost.member_id, lost.device_id)


def test_the_heartbeat_answers_the_lease_and_the_waiting_notices(client: PyFlyTestClient, world: Slice) -> None:
    """AC-11 (in part: no two-hour run or unchanged token): Heartbeats renew a lease without changing its token."""
    ana = answer(start(client), "startSession", 201)["session"]["id"]
    world.clock.advance(minutes=4)
    body = answer(
        client.post(f"/v1/sessions/{ana}/heartbeat", json={"activity": False, "branch": "main"}, headers=bearer("ana")),
        "heartbeatSession",
        200,
    )
    assert body == {
        "state": "active",
        "lease_end": {"at": "2026-12-21T10:14:00.000000Z", "seconds_remaining": 600},
        "pending_notices": 0,
    }


class Bridge:
    """The CLI's transport, sending each call to the server in this process."""

    def __init__(self, client: PyFlyTestClient) -> None:
        self.client = client
        self.paths: list[str] = []

    def __call__(
        self,
        method: str,
        origin: str,
        path: str,
        *,
        token: str | None,
        environment: Mapping[str, str],
        body: Mapping[str, object] | None = None,
        form: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
        budget: float = 1.5,
        connect: float = 0.5,
    ) -> Response:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        self.paths.append(f"{method} {path}")
        send = getattr(self.client, method.lower())
        reply = send(path, json=body, headers=headers) if body is not None else send(path, headers=headers)
        return Response(reply.status_code, bytes(reply.body), dict(reply.headers))


def repository(root: Path) -> Path:
    root.mkdir()
    for command in (
        ["git", "init", "-q", "-b", "main"],
        ["git", "remote", "add", "origin", "https://github.com/acme/payments.git"],
    ):
        subprocess.run(command, cwd=root, check=True, capture_output=True)
    (root / "notes.txt").write_text("notes\n", encoding="utf-8")
    return root


async def test_the_clis_hook_entry_starts_a_session_and_is_denied_inside_anothers_claim(
    client: PyFlyTestClient, world: Slice, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bridge = Bridge(client)
    monkeypatch.setattr(hook_entry, "call", bridge)
    root = repository(tmp_path / "payments")
    environment = {
        "BATON_URL": "http://127.0.0.1:8080",
        "BATON_TOKEN": "ana",
        "BATON_DATA_DIR": str(tmp_path / "data"),
        "HOME": str(tmp_path),
        "CLAUDECODE": "1",
    }

    def hook(name: str) -> dict[str, Any]:
        payload = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
        payload["cwd"] = str(root)
        for key in ("file_path", "notebook_path"):
            if key in (payload.get("tool_input") or {}):
                payload["tool_input"][key] = str(root / "notes.txt")
        output = hook_entry.run(["claude-code"], json.dumps(payload).encode(), environment, spawn=lambda _: None)
        return json.loads(output)

    started = hook("SessionStart")
    assert "baton briefing for acme/payments" in started["hookSpecificOutput"]["additionalContext"]
    (session,) = world.state.sessions.values()
    assert session.state is SessionState.ACTIVE
    ben = decode(answer(start(client, "ben", "start:ben"), "startSession", 201)["session"]["id"], "ses")
    await world.coordination.claims.request(
        session_caller("ben", ben), ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("notes.txt",))
    )
    denied = hook("PreToolUse.Edit")
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "notes.txt is held by Ben" in denied["hookSpecificOutput"]["permissionDecisionReason"]
    hook("SessionEnd")
    assert world.state.sessions[session.id].state is SessionState.ENDED
    assert bridge.paths[0] == "POST /v1/sessions"
    assert bridge.paths[-1] == f"POST /v1/sessions/{encode('ses', session.id)}:end"


def session_caller(name: str, session_id: uuid.UUID) -> Any:
    import dataclasses

    from baton_server.identity.domain.tokens import TokenKind

    return dataclasses.replace(device_caller(name), session_id=session_id, token_kind=TokenKind.SESSION.value)


def test_a_start_without_hooks_tells_the_agent_to_claim_what_it_changes(client: PyFlyTestClient) -> None:
    request = {"host_kind": "claude-agent-sdk", "repo": {"remote": "github.com/acme/payments"}, "hooks": "none"}
    body = answer(client.post("/v1/sessions", json=request, headers=bearer("ana")), "startSession", 201)
    assert (
        "changes are not checked automatically: claim the parts of shared work you will change; "
        "for files and folders, call baton_check first"
    ) in body["answer"]["text"].split("\n")


async def test_the_clis_pre_edit_hook_sends_nothing_for_paths_git_ignores_and_nothing_is_claimed(
    client: PyFlyTestClient, world: Slice, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-39: .env and coverage/ are ignored by git in Ana's checkout; when her agent writes .env and
    coverage/index.html, the CLI's pre-edit hook sends nothing to baton for them and no claim exists."""
    bridge = Bridge(client)
    monkeypatch.setattr(hook_entry, "call", bridge)
    root = repository(tmp_path / "payments")
    (root / ".gitignore").write_text(".env\ncoverage/\n", encoding="utf-8")
    environment = {
        "BATON_URL": "http://127.0.0.1:8080",
        "BATON_TOKEN": "ana",
        "BATON_DATA_DIR": str(tmp_path / "data"),
        "HOME": str(tmp_path),
        "CLAUDECODE": "1",
    }

    def hook(name: str, path: str | None = None, tool_use_id: str | None = None) -> dict[str, Any]:
        payload = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
        payload["cwd"] = str(root)
        if path is not None:
            payload["tool_input"]["file_path"] = str(root / path)
            payload["tool_use_id"] = tool_use_id
        return json.loads(
            hook_entry.run(["claude-code"], json.dumps(payload).encode(), environment, spawn=lambda _: None)
        )

    hook("SessionStart")
    sent = len(bridge.paths)

    written = [
        hook("PreToolUse.Edit", path, f"toolu_ignored{n}") for n, path in enumerate((".env", "coverage/index.html"))
    ]

    assert written == [{}, {}]
    assert bridge.paths[sent:] == []
    assert world.claims_store.rows == {}


def staged_move(root: Path, source: str, target: str) -> Path:
    """Ben commits ``source``, then stages its move to ``target`` with git mv."""
    (root / source).parent.mkdir(parents=True, exist_ok=True)
    (root / source).write_text("users\n", encoding="utf-8")
    (root / target).parent.mkdir(parents=True, exist_ok=True)
    ben = ["git", "-c", "user.name=Ben", "-c", "user.email=ben@acme.example"]
    for command in ([*ben, "add", "."], [*ben, "commit", "-q", "-m", "initial"], ["git", "mv", source, target]):
        subprocess.run(command, cwd=root, check=True, capture_output=True)
    return root


async def test_the_clis_pre_commit_of_a_move_out_of_anothers_claim_is_stopped_naming_the_source_path(
    client: PyFlyTestClient,
    world: Slice,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """AC-58: Ana holds src/api/** exclusively in an enforce project; Ben stages git mv src/api/users.py
    lib/users.py and commits, and the CLI's pre-commit hook stops the commit naming Ana's claim on the source path."""
    from baton_cli.hook import git_hook

    ana = decode(answer(start(client), "startSession", 201)["session"]["id"], "ses")
    await world.coordination.claims.request(
        session_caller("ana", ana), ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/api/**",))
    )
    monkeypatch.setattr(git_hook, "call", Bridge(client))
    root = staged_move(repository(tmp_path / "payments"), "src/api/users.py", "lib/users.py")
    environment = {
        "BATON_URL": "http://127.0.0.1:8080",
        "BATON_TOKEN": "ben",
        "BATON_DATA_DIR": str(tmp_path / "data"),
        "HOME": str(tmp_path),
    }

    code = git_hook.run("pre-commit", [], environment, cwd=str(root))

    assert code == 1, "a commit moving a file out of Ana's claim is stopped"
    assert "src/api/users.py is held by Ana" in capsys.readouterr().err
