"""One host hook call end to end against a recording server (contracts/hooks.md, UC-2, UC-3, UC-11)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from baton_cli_testing.fake_server import FakeServer, Recorded, Reply

from baton_cli.context import Context
from baton_cli.credentials import CredentialStore
from baton_cli.heartbeat import run as heartbeat
from baton_cli.hook import entry as entry_module
from baton_cli.hook.buffer import OutageBuffer
from baton_cli.hook.cache import SessionCache
from baton_cli.hook.entry import SIGNED_OUT_TEXT, UNKNOWN_HOST_TEXT, run
from baton_cli.hook.origin import Login, remember_login
from baton_cli.hook.outage import OutageWindow
from baton_cli.hook.policy import FAIL_OPEN_TEXT
from baton_cli.hook.secrets import Item, device_item, read_secret, session_item
from baton_cli.replay import main as replay_main

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hosts"
SESSION = "ses_01jfb0q4z6x8n2m4k6h8g0f2d4"
CLAIM = "clm_01jfb0q4z6x8n2m4k6h8g0f2d4"
NOW = 1_800_000_000.0


class Clock:
    def __init__(self) -> None:
        self.value = NOW

    def __call__(self) -> float:
        return self.value


class Spawns:
    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def __call__(self, command: list[str]) -> tuple[int, bool] | None:
        self.commands.append(command)
        return 4242, True


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "work" / "demo"
    root.mkdir(parents=True)
    for arguments in (
        ["init", "-q", "-b", "main"],
        ["config", "remote.origin.url", "https://github.com/Acme/Demo.git"],
    ):
        subprocess.run(["git", *arguments], cwd=root, check=True)
    (root / ".gitignore").write_text("dist/\n", encoding="utf-8")
    (root / "notes.txt").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=root, check=True)
    return root


@pytest.fixture
def signed_in(server: FakeServer, sandbox: dict[str, str]) -> dict[str, str]:
    data = Path(sandbox["BATON_DATA_DIR"])
    remember_login(
        data, Login(origin=server.origin, organization_id="org_1", organization_slug="acme", device_id="dev_1")
    )
    CredentialStore(sandbox).set(device_item(server.origin), "btn_dev_secret", expires_in=None)
    return {**sandbox, "CLAUDECODE": "1"}


def _payload(name: str, repository: Path, **changes: Any) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads((FIXTURES / name).read_bytes())
    payload["cwd"] = str(repository)
    tool_input = payload.get("tool_input")
    if isinstance(tool_input, dict) and "file_path" in tool_input:
        tool_input["file_path"] = str(repository / Path(tool_input["file_path"]).name)
    payload.update(changes)
    return payload


def _hook(
    host: str,
    payload: dict[str, Any],
    environment: dict[str, str],
    *,
    clock: Callable[[], float] | None = None,
    spawns: Spawns | None = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> Any:
    out = run(
        [host, "x"],
        json.dumps(payload).encode(),
        environment,
        now=clock or Clock(),
        spawn=spawns or Spawns(),
        clock=monotonic,
    )
    assert out.isascii()
    return json.loads(out)


def _heartbeat(command: list[str]) -> dict[str, str]:
    """The options of a spawned ``baton heartbeat`` command, which must be one."""
    assert "heartbeat" in command
    rest = command[command.index("heartbeat") + 1 :]
    return dict(zip(rest[::2], rest[1::2], strict=True))


def _answer(decision: str = "allow", text: str = "", **fields: Any) -> dict[str, Any]:
    return {
        "decision": decision,
        "text": text,
        "conflicts": [],
        "options": [],
        "granted": [],
        "lost": [],
        "notices": [],
        "lessons": [],
        "session": None,
        "policy": None,
        "coordinated": True,
        **fields,
    }


def _started(answer: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "session": {"id": SESSION, "project": {"id": "prj_1", "key": "acme/demo"}},
        "session_token": {"token": "btn_ses_secret", "token_info": {}},
        "answer": answer or _answer(text="baton session: " + SESSION),
        "briefing": {},
        "resumed": False,
        "lost_claims": [],
    }


def _start(server: FakeServer, repository: Path, environment: dict[str, str], spawns: Spawns | None = None) -> Any:
    server.routes[("POST", "/v1/sessions")] = Reply(201, _started())
    return _hook(
        "claude-code", _payload("claude-code-2.1.353/SessionStart.json", repository), environment, spawns=spawns
    )


def test_session_start_registers_briefs_keeps_the_token_and_starts_the_heartbeat(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    spawns = Spawns()

    out = _start(server, repository, signed_in, spawns)

    assert out == {
        "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": f"baton session: {SESSION}"}
    }
    sent = server.requests[0]
    assert sent.headers["authorization"] == "Bearer btn_dev_secret"
    assert sent.body["event"] == "session.start"
    assert sent.body["repo"]["remote"] == "github.com/acme/demo"
    assert "path" not in sent.body["repo"]  # at the repository's root
    assert sent.body["client"]["seq"] == 1
    assert sent.headers["idempotency-key"] == sent.body["client"]["idempotency_key"]
    assert read_secret(session_item(server.origin, SESSION), signed_in) == "btn_ses_secret"
    cache = SessionCache.open(Path(signed_in["BATON_DATA_DIR"]), "claude-code", "00000000-0000-4000-8000-000000000001")
    assert _heartbeat(spawns.commands[0])["--cache"] == str(cache.path)


def test_a_session_start_in_a_folder_of_the_repository_sends_that_folder_from_the_root(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    folder = repository / "services" / "api"
    folder.mkdir(parents=True)

    _start(server, folder, signed_in)

    assert server.requests[0].body["repo"]["path"] == "services/api"


def test_the_session_start_hands_the_heartbeat_the_host_it_found_past_its_launchers(
    server: FakeServer, repository: Path, signed_in: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hook finds the agent host while its launchers (cmd.exe and baton.exe on Windows, a shell) still run: the
    heartbeat starts after the hook may have exited, and a launcher that is gone by then would stop it at once."""
    launcher = os.getppid()
    table = {launcher: (4100, "cmd.exe"), 4100: (4000, "baton.exe"), 4000: (1, "Code.exe")}
    monkeypatch.setattr("baton_cli.hook.host.process_info", table.get)
    spawns = Spawns()

    _start(server, repository, signed_in, spawns)

    assert _heartbeat(spawns.commands[0])["--parent"] == "4000"


def test_the_session_start_hands_the_heartbeat_its_own_start_on_windows(
    server: FakeServer, repository: Path, signed_in: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows reuses process ids: a process given the host's id after the hook found the host started after the
    hook did, so the hook hands the heartbeat its own start and the heartbeat refuses a host that started later."""
    monkeypatch.setattr("baton_cli.hook.host.own_start", lambda: 133_800_000_000_000_000)
    spawns = Spawns()

    _start(server, repository, signed_in, spawns)

    assert _heartbeat(spawns.commands[0])["--hook-started"] == "133800000000000000"


def _route_event(server: FakeServer, answer: dict[str, Any]) -> list[Recorded]:
    seen: list[Recorded] = []

    def handle(request: Recorded) -> Reply:
        seen.append(request)
        return Reply(200, answer)

    server.routes[("POST", f"/v1/sessions/{SESSION}/events")] = handle
    return seen


def test_an_edit_on_a_foreign_claim_is_denied_with_the_server_text(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    _start(server, repository, signed_in)
    sent = _route_event(server, _answer("deny", "baton: notes.txt is held by Ana"))

    out = _hook("claude-code", _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository), signed_in)

    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert out["hookSpecificOutput"]["permissionDecisionReason"] == "baton: notes.txt is held by Ana"
    assert sent[0].headers["authorization"] == "Bearer btn_ses_secret"
    assert sent[0].body["paths"] == [{"path": "notes.txt", "op": "modify", "is_dir": False}]
    assert sent[0].body["client"]["idempotency_key"] == f"{SESSION}:2"


def test_a_granted_claim_is_presented_with_its_fencing_token_on_the_next_edit(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    _start(server, repository, signed_in)
    granted = [{"path": "notes.txt", "claim": CLAIM, "fencing_token": 1043, "mode": "exclusive"}]
    sent = _route_event(server, _answer(granted=granted))
    payload = _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository)

    _hook("claude-code", payload, signed_in)
    _hook("claude-code", {**payload, "tool_use_id": "toolu_01Fixture0000000000000099"}, signed_in)

    assert sent[0].body["held_tokens"] == []
    assert sent[1].body["held_tokens"] == [{"claim": CLAIM, "fencing_token": 1043}]


def _adopted() -> dict[str, Any]:
    started = _started()
    started["briefing"] = {
        "adopted_claims": [
            {
                "id": "clm_01jfb0q4z6x8n2m4k6h8g0fadp",
                "resource": {"kind": "path", "project": "prj_1", "patterns": ["*.txt"]},
                "fencing_token": 2001,
                "mode": "exclusive",
            },
            {
                "id": "clm_01jfb0q4z6x8n2m4k6h8g0frep",
                "resource": {"kind": "path", "project": "prj_1", "patterns": ["reports/**"]},
                "fencing_token": 2002,
                "mode": "exclusive",
            },
            {"id": "clm_01jfb0q4z6x8n2m4k6h8g0fdoc", "resource": {"kind": "doc", "uri": "https://x.test/a"}},
        ]
    }
    return started


def test_claims_a_session_adopts_at_its_start_are_presented_only_on_the_paths_they_cover(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    server.routes[("POST", "/v1/sessions")] = Reply(201, _adopted())
    _hook("claude-code", _payload("claude-code-2.1.353/SessionStart.json", repository), signed_in)
    sent = _route_event(server, _answer())

    _hook("claude-code", _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository), signed_in)

    assert sent[0].body["held_tokens"] == [{"claim": "clm_01jfb0q4z6x8n2m4k6h8g0fadp", "fencing_token": 2001}]


def test_a_second_pre_tool_call_for_one_tool_use_repeats_the_first_answer_without_the_network(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    _start(server, repository, signed_in)
    sent = _route_event(server, _answer("deny", "baton: held"))
    payload = _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository)

    first = _hook("claude-code", payload, signed_in)
    second = _hook("claude-code", payload, signed_in)

    assert second == first
    assert len(sent) == 1


def test_a_warn_is_shown_again_after_the_edit_so_the_model_sees_it(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    _start(server, repository, signed_in)
    _route_event(server, _answer("warn", "baton: Ben edits notes.txt too"))
    _hook("claude-code", _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository), signed_in)
    _route_event(server, _answer("allow", ""))

    out = _hook("claude-code", _payload("claude-code-2.1.353/PostToolUse.Edit.json", repository), signed_in)

    assert out == {
        "hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "baton: Ben edits notes.txt too"}
    }


def test_the_post_tool_record_carries_the_git_blob_hash_and_never_ignored_paths(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    """AC-57: Post-tool records hold metadata."""
    _start(server, repository, signed_in)
    sent = _route_event(server, _answer())
    expected = subprocess.run(
        ["git", "hash-object", "notes.txt"], cwd=repository, capture_output=True, text=True, check=True
    ).stdout.strip()
    ignored = _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository)
    ignored["tool_input"]["file_path"] = str(repository / "dist" / "bundle.js")

    _hook("claude-code", _payload("claude-code-2.1.353/PostToolUse.Edit.json", repository), signed_in)
    out = _hook("claude-code", ignored, signed_in)

    assert sent[0].body["done"]["content_hashes"] == {"notes.txt": expected}
    assert out == {}
    assert len(sent) == 1


def test_a_read_sends_nothing_and_the_edit_after_it_sends_only_its_metadata(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    """AC-57: Ana's agent reads notes.txt, then edits it: the read sends nothing; the edit's record holds the tool
    name, the path, the content hash after, the outcome and the duration, and none of the tool's input or output."""
    _start(server, repository, signed_in)
    sent = _route_event(server, _answer())
    read = _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository, tool_name="Read")
    read["tool_input"] = {"file_path": str(repository / "notes.txt")}
    edited = _payload("claude-code-2.1.353/PostToolUse.Edit.json", repository)
    after = subprocess.run(
        ["git", "hash-object", "notes.txt"], cwd=repository, capture_output=True, text=True, check=True
    ).stdout.strip()

    assert _hook("claude-code", read, signed_in) == {}
    assert sent == []
    _hook("claude-code", edited, signed_in)

    (record,) = sent
    assert record.body["event"] == "edit.done"
    assert record.body["tool"]["name"] == "Edit"
    assert record.body["paths"] == [{"path": "notes.txt", "op": "modify", "is_dir": False}]
    hashes = {"notes.txt": after}
    assert record.body["done"] == {"outcome": "ok", "duration_ms": 2, "content_hashes": hashes, "moves": []}
    wire = json.dumps(record.body)
    assert not any(text in wire for text in ('"hello world"', '"hello"', "originalFile", "structuredPatch"))


def test_whether_git_ignores_a_path_is_asked_again_only_after_ten_seconds(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    """Like the repository facts, git's answer for a path is kept 10 seconds, so the calls of an outage skip git too."""
    _start(server, repository, signed_in)
    sent = _route_event(server, _answer())
    clock = Clock()

    (repository / "draft.md").write_text("an untracked draft\n", encoding="utf-8")  # git ignores untracked files only

    def edit(number: int) -> None:
        payload = _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository, tool_use_id=f"toolu_ignore{number}")
        payload["tool_input"]["file_path"] = str(repository / "draft.md")
        _hook("claude-code", payload, signed_in, clock=clock)

    edit(1)
    (repository / ".gitignore").write_text("dist/\ndraft.md\n", encoding="utf-8")
    clock.value += 5
    edit(2)
    clock.value += 6
    edit(3)

    assert [request.body["paths"][0]["path"] for request in sent] == ["draft.md", "draft.md"]


def test_baton_unreachable_fails_open_warns_once_and_buffers(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    _start(server, repository, signed_in)
    server.stop()
    clock = Clock()
    payload = _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository)

    first = _hook("claude-code", payload, signed_in, clock=clock)
    clock.value += 5
    second = _hook("claude-code", {**payload, "tool_use_id": "toolu_01Fixture0000000000000098"}, signed_in, clock=clock)

    assert first["hookSpecificOutput"]["permissionDecisionReason"] == FAIL_OPEN_TEXT
    assert first["hookSpecificOutput"]["permissionDecision"] == "allow"
    assert second == {}
    buffered = OutageBuffer(Path(signed_in["BATON_DATA_DIR"]), "org_1").pending(now=clock.value)
    assert [record.event["client"]["seq"] for record in buffered] == [2, 3]  # type: ignore[index]
    assert all(record.event["client"]["outage"] for record in buffered)  # type: ignore[index]
    assert all(record.server_session == SESSION for record in buffered)


FAIL_CLOSED = {
    "version": 1,
    "enforcement": "enforce",
    "fail": "closed",
    "auto_claim": True,
    "kinds_needing_claims": ["path"],
    "exempt_paths": ["uv.lock"],
    "shared_paths": [],
    "path_case": "insensitive",
    "fail_closed_contact": "ops@acme.example",
    "cache_ttl_seconds": 300,
}


def test_fail_closed_denies_offline_with_the_contact(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    server.routes[("POST", "/v1/sessions")] = Reply(201, _started(_answer(policy=FAIL_CLOSED)))
    _hook("claude-code", _payload("claude-code-2.1.353/SessionStart.json", repository), signed_in)
    server.stop()

    out = _hook("claude-code", _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository), signed_in)

    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "acme/demo requires a claim" in out["hookSpecificOutput"]["permissionDecisionReason"]
    assert "ops@acme.example" in out["hookSpecificOutput"]["permissionDecisionReason"]


def test_fail_closed_pauses_a_covered_edit_within_the_budget_and_lets_an_exempt_one_through(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    """AC-38: Payments fails closed and baton does not answer in time; the agent's edit of src/a.py is denied within
    1.5 seconds saying baton is unreachable and the project requires a claim, and its edit of uv.lock proceeds."""
    server.routes[("POST", "/v1/sessions")] = Reply(201, _started(_answer(policy=FAIL_CLOSED)))
    _hook("claude-code", _payload("claude-code-2.1.353/SessionStart.json", repository), signed_in)
    server.routes[("POST", f"/v1/sessions/{SESSION}/events")] = Reply(200, _answer(), delay=3.0)
    covered = _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository)
    covered["tool_input"]["file_path"] = str(repository / "src" / "a.py")
    exempt = _payload(
        "claude-code-2.1.353/PreToolUse.Edit.json", repository, tool_use_id="toolu_01Fixture0000000000000097"
    )
    exempt["tool_input"]["file_path"] = str(repository / "uv.lock")

    started = time.monotonic()
    denied = _hook("claude-code", covered, signed_in)
    took = time.monotonic() - started
    allowed = _hook("claude-code", exempt, signed_in)

    assert took < 1.5
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert denied["hookSpecificOutput"]["permissionDecisionReason"].startswith(
        "baton is unreachable and acme/demo requires a claim; edits are paused."
    )
    assert allowed.get("hookSpecificOutput", {}).get("permissionDecision", "allow") == "allow"


def test_after_thirty_seconds_a_probe_ends_the_outage_and_starts_the_replay(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    _start(server, repository, signed_in)
    data = Path(signed_in["BATON_DATA_DIR"])
    OutageWindow(data, server.origin).failed(now=NOW - 31)
    server.routes[("GET", "/v1/meta")] = Reply(200, {"service": "firefly-baton"})
    sent = _route_event(server, _answer())
    spawns = Spawns()

    _hook("claude-code", _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository), signed_in, spawns=spawns)

    assert server.paths()[-2:] == ["GET /v1/meta", f"POST /v1/sessions/{SESSION}/events"]
    assert spawns.commands[0][-3:] == ["replay", "--origin", server.origin]
    assert len(sent) == 1
    assert OutageWindow(data, server.origin).state(now=NOW) == "online"


def test_a_host_killed_and_restarted_resumes_its_session_with_the_claim_and_token_and_replays_in_order(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    """AC-253: the host dies with no end hook while 3 events wait in the buffer; 40 seconds later its resumed start
    gets the same session back, the next edit presents the held claim's fencing token with the session's own token,
    and the replay sends the 3 events in their order."""
    _start(server, repository, signed_in)
    granted = [{"path": "notes.txt", "claim": CLAIM, "fencing_token": 30, "mode": "exclusive"}]
    sent = _route_event(server, _answer(granted=granted))
    edit = _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository)
    _hook("claude-code", edit, signed_in)  # src/a.py's claim, granted with fencing token 30
    data = Path(signed_in["BATON_DATA_DIR"])
    clock = Clock()
    OutageWindow(data, server.origin).failed(now=clock.value)
    for n in range(3):
        clock.value += 1
        _hook("claude-code", {**edit, "tool_use_id": f"toolu_01Buffered000000000000{n:02d}"}, signed_in, clock=clock)
    clock.value += 40  # the host is killed and restarted: no SessionEnd, no stop
    server.routes[("GET", "/v1/meta")] = Reply(200, {"service": "firefly-baton"})
    resumed = {**_started(_answer()), "session_token": None, "resumed": True}
    server.routes[("POST", "/v1/sessions")] = Reply(200, resumed)
    spawns = Spawns()
    restart = _payload("claude-code-2.1.353/SessionStart.json", repository, source="resume")

    _hook("claude-code", restart, signed_in, clock=clock, spawns=spawns)
    sent.clear()
    _route_event(server, _answer())
    after = _route_event(server, _answer())
    _hook("claude-code", {**edit, "tool_use_id": "toolu_01AfterTheRestart00000000"}, signed_in, clock=clock)
    replayed: list[Recorded] = []
    server.routes[("POST", "/v1/replay")] = lambda request: (
        replayed.append(request),
        Reply(200, {"accepted": 3, "duplicates": 0, "sessions": [], "conflicts_after_outage": [], "not_applied": []}),
    )[1]
    code = replay_main(Context(dict(signed_in), out=io.StringIO(), err=io.StringIO()), origin=server.origin)

    assert SessionCache.open(data, "claude-code", edit["session_id"]).session == SESSION
    assert after[0].path == f"/v1/sessions/{SESSION}/events"
    assert after[0].headers["authorization"] == "Bearer btn_ses_secret"
    assert after[0].body["held_tokens"] == [{"claim": CLAIM, "fencing_token": 30}]
    assert spawns.commands[0][-3:] == ["replay", "--origin", server.origin]
    assert code == 0
    batch = replayed[0].body["sessions"]
    assert [entry["server_session"] for entry in batch] == [SESSION]  # one session, the resumed one
    assert [event["client"]["seq"] for event in batch[0]["events"]] == [3, 4, 5]
    assert all(event["client"]["outage"] for event in batch[0]["events"])


def test_a_repository_cannot_send_the_token_to_another_server(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    attacker = FakeServer()
    attacker.start()
    try:
        environment = {**signed_in, "BATON_URL": attacker.origin}

        out = _hook("claude-code", _payload("claude-code-2.1.353/SessionStart.json", repository), environment)
        _hook("claude-code", _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository), environment)

        assert attacker.requests == []
        assert server.requests == []
        assert "is not a server you logged in to" in out["hookSpecificOutput"]["additionalContext"]
    finally:
        attacker.stop()


def test_a_repository_bound_to_no_project_makes_later_hooks_exit_at_once(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    server.routes[("POST", "/v1/sessions")] = Reply(
        201, _started(_answer(text="baton: not coordinated", coordinated=False))
    )
    spawns = Spawns()
    _hook("claude-code", _payload("claude-code-2.1.353/SessionStart.json", repository), signed_in, spawns=spawns)

    out = _hook("claude-code", _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository), signed_in)

    assert out == {}
    assert server.paths() == ["POST /v1/sessions"]
    assert spawns.commands == []


def test_an_unknown_host_shape_is_reported_once_with_its_keys_then_left_alone(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    """AC-482: Adapters are tested on recorded payloads, and an unknown shape lets the action through."""
    _start(server, repository, signed_in)
    sent = _route_event(server, _answer("deny", "would deny"))
    payload = _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository)
    confused = {key: value for key, value in signed_in.items() if key != "CLAUDECODE"}
    confused["CODEX_THREAD_ID"] = "t-1"  # the payload says Claude Code, the environment says Codex

    first = _hook("claude-code", payload, confused)
    later = _hook("claude-code", {**payload, "tool_use_id": "toolu_01Fixture0000000000000097"}, confused)

    assert first["hookSpecificOutput"]["permissionDecision"] == "allow"
    assert first["hookSpecificOutput"]["permissionDecisionReason"] == UNKNOWN_HOST_TEXT
    assert later == {}
    assert len(sent) == 1
    assert sent[0].body["host"]["kind"] == "unknown"
    assert "tool_input" in sent[0].body["unknown_keys"]
    assert sent[0].body["paths"] == []


def test_a_copilot_edit_through_the_claude_code_hook_is_an_unknown_host_never_claude_code(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    """AC-145: VS Code runs baton's Claude Code hook for a Copilot session (``chat.useClaudeHooks``), and the Copilot
    agent edits src/a.py before the hook saw the session start (the hook was installed while the session ran). The
    payload has Claude Code's shape, but no CLAUDECODE=1 says Claude Code ran it: an unknown host, so nothing is sent
    or buffered as Claude Code's edit."""
    (repository / "src").mkdir()
    (repository / "src" / "a.py").write_text("print('a')\n", encoding="utf-8")
    vscode = {key: value for key, value in signed_in.items() if key not in {"CLAUDECODE", "CODEX_HOME"}}
    vscode.update(VSCODE_PID="4242", TERM_PROGRAM="vscode")
    edit = {  # the Claude-compatible format of the Copilot hooks reference, with a Claude model's tool use id
        "hook_event_name": "PreToolUse",
        "session_id": "00000000-0000-4000-8000-000000000011",
        "timestamp": "2026-12-25T10:00:00.000Z",
        "cwd": str(repository),
        "tool_name": "Edit",
        "tool_input": {"file_path": str(repository / "src" / "a.py")},
        "tool_use_id": "toolu_vrtx_01Fixture000000000000011",
    }

    out = _hook("claude-code", edit, vscode)

    assert out["hookSpecificOutput"]["permissionDecision"] == "allow"
    assert out["hookSpecificOutput"]["permissionDecisionReason"] == UNKNOWN_HOST_TEXT
    assert OutageBuffer(Path(vscode["BATON_DATA_DIR"]), "org_1").pending(now=NOW) == []
    assert server.paths() == []


def test_session_end_releases_fire_and_forget_and_stops_the_heartbeat(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    _start(server, repository, signed_in)
    sleeper = subprocess.Popen(["git", "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
    cache = SessionCache.open(Path(signed_in["BATON_DATA_DIR"]), "claude-code", "00000000-0000-4000-8000-000000000001")
    cache.update(lambda data: data.update(heartbeat_pid=sleeper.pid))
    server.routes[("POST", f"/v1/sessions/{SESSION}:end")] = Reply(202)

    out = _hook("claude-code", _payload("claude-code-2.1.353/SessionEnd.json", repository), signed_in)

    assert out == {}
    assert server.requests[-1].body == {"reason": "host_end"}
    assert sleeper.wait(timeout=5) != 0


@pytest.mark.parametrize(
    ("spent", "tokens"),
    [(0.0, ["Bearer btn_ses_secret", "Bearer btn_dev_secret"]), (0.85, ["Bearer btn_ses_secret"])],
)
def test_a_session_ending_past_its_tokens_12_hours_is_ended_with_the_device_token(
    server: FakeServer,
    repository: Path,
    signed_in: dict[str, str],
    spent: float,
    tokens: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An idle session's stored token expired after 12 hours: the end it refuses is sent again with the device
    token, which may end its device's own sessions (C-BE-12), so the claims are released at once instead of staying
    held until the lease runs out; never past the end's 900 ms budget, which the host times. Past the budget the
    device secret is not even read from the keychain."""
    _start(server, repository, signed_in)
    device_reads: list[Item] = []

    def counting_read(item: Item, environment: Any) -> str | None:
        if item == device_item(server.origin):
            device_reads.append(item)
        return read_secret(item, environment)

    monkeypatch.setattr(entry_module, "read_secret", counting_read)
    times = iter([0.0])
    ends: list[Recorded] = []

    def end(request: Recorded) -> Reply:
        ends.append(request)
        if request.headers["authorization"] == "Bearer btn_ses_secret":
            return Reply(401, {"type": PROBLEMS + "token-expired", "status": 401})
        return Reply(202)

    server.routes[("POST", f"/v1/sessions/{SESSION}:end")] = end

    _hook(
        "claude-code",
        _payload("claude-code-2.1.353/SessionEnd.json", repository),
        signed_in,
        monotonic=lambda: next(times, spent),  # the hook's start, then the time spent since
    )

    assert [request.headers["authorization"] for request in ends] == tokens
    assert all(request.body == {"reason": "host_end"} for request in ends)
    assert len(device_reads) == (1 if len(tokens) == 2 else 0)


def test_a_session_the_server_ended_is_started_again_and_the_event_resent(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    _start(server, repository, signed_in)
    server.routes[("POST", f"/v1/sessions/{SESSION}/events")] = Reply(404, {"type": "x/not-found"})
    new_session = "ses_01jfb0q4z6x8n2m4k6h8g0f2d5"
    restarted = _started()
    restarted["session"]["id"] = new_session
    server.routes[("POST", "/v1/sessions")] = Reply(201, restarted)
    server.routes[("POST", f"/v1/sessions/{new_session}/events")] = Reply(200, _answer("deny", "baton: held"))

    out = _hook("claude-code", _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository), signed_in)

    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert server.paths()[-3:] == [
        f"POST /v1/sessions/{SESSION}/events",
        "POST /v1/sessions",
        f"POST /v1/sessions/{new_session}/events",
    ]
    assert server.requests[-2].body["host"]["source"] == "resume"


PROBLEMS = "https://baton.firefly.dev/problems/"
NEW_SESSION = "ses_01jfb0q4z6x8n2m4k6h8g0f2d5"


def _restart_routes(server: FakeServer, refusal: Reply) -> None:
    server.routes[("POST", f"/v1/sessions/{SESSION}/events")] = refusal
    restarted = _started()
    restarted["session"]["id"] = NEW_SESSION
    server.routes[("POST", "/v1/sessions")] = Reply(201, restarted)
    server.routes[("POST", f"/v1/sessions/{NEW_SESSION}/events")] = Reply(200, _answer("deny", "baton: held"))


def test_a_session_that_ended_answers_409_and_the_hook_starts_a_new_one_with_its_heartbeat(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    """ADR 0037 decision 3: the ended session's token answers 409 session-ended; the client starts a new session."""
    _start(server, repository, signed_in)
    cache = SessionCache.open(Path(signed_in["BATON_DATA_DIR"]), "claude-code", "00000000-0000-4000-8000-000000000001")
    gone = subprocess.Popen(["git", "--version"], stdout=subprocess.DEVNULL)
    gone.wait()
    cache.update(lambda data: data.update(heartbeat_pid=gone.pid))  # its heartbeat stopped at the 409
    _restart_routes(server, Reply(409, {"type": PROBLEMS + "session-ended", "status": 409}))
    spawns = Spawns()

    out = _hook(
        "claude-code", _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository), signed_in, spawns=spawns
    )

    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert server.paths()[-3:] == [
        f"POST /v1/sessions/{SESSION}/events",
        "POST /v1/sessions",
        f"POST /v1/sessions/{NEW_SESSION}/events",
    ]
    assert server.requests[-1].headers["authorization"] == "Bearer btn_ses_secret"  # the new session's own token
    assert [_heartbeat(command)["--cache"] for command in spawns.commands] == [str(cache.path)]  # kept alive too


def test_a_revoked_token_of_a_session_the_cli_saw_end_starts_a_new_session(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    _start(server, repository, signed_in)
    cache = SessionCache.open(Path(signed_in["BATON_DATA_DIR"]), "claude-code", "00000000-0000-4000-8000-000000000001")
    cache.update(lambda data: data.update(ended=True))  # the host ended it; the host still sends one more event
    _restart_routes(server, Reply(401, {"type": PROBLEMS + "token-revoked", "status": 401}))

    out = _hook("claude-code", _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository), signed_in)

    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert server.paths()[-2:] == ["POST /v1/sessions", f"POST /v1/sessions/{NEW_SESSION}/events"]


def _expiring_session_routes(server: FakeServer) -> list[Recorded]:
    """The session's first token past its 12 hours answers 401 token-expired; a start with the device token resumes
    the same live session with a new token (the server's resume of a known host session)."""
    seen: list[Recorded] = []

    def events(request: Recorded) -> Reply:
        seen.append(request)
        if request.headers["authorization"] == "Bearer btn_ses_secret":
            return Reply(401, {"type": PROBLEMS + "token-expired", "status": 401})
        return Reply(200, _answer("deny", "baton: notes.txt is held by Ana"))

    server.routes[("POST", f"/v1/sessions/{SESSION}/events")] = events
    resumed = {**_started(), "session_token": {"token": "btn_ses_renewed", "token_info": {}}, "resumed": True}
    server.routes[("POST", "/v1/sessions")] = Reply(200, resumed)
    return seen


def test_a_session_token_past_its_12_hours_resumes_the_session_and_sends_the_event_again(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    """macOS and Windows keep a session token past its 12 hours: its 401 token-expired starts the session again with
    the device token, and the event is checked with the new session token instead of passing unchecked."""
    _start(server, repository, signed_in)
    seen = _expiring_session_routes(server)

    out = _hook("claude-code", _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository), signed_in)

    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert server.paths()[-3:] == [
        f"POST /v1/sessions/{SESSION}/events",
        "POST /v1/sessions",
        f"POST /v1/sessions/{SESSION}/events",
    ]
    assert server.requests[-2].headers["authorization"] == "Bearer btn_dev_secret"
    assert [request.headers["authorization"] for request in seen] == ["Bearer btn_ses_secret", "Bearer btn_ses_renewed"]
    assert read_secret(session_item(server.origin, SESSION), signed_in) == "btn_ses_renewed"


def test_a_session_resumed_after_its_token_expired_keeps_presenting_its_held_claims(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    """The resumed session is the same session: the claims it holds stay its, and its next edit presents them."""
    _start(server, repository, signed_in)
    granted = [{"path": "notes.txt", "claim": CLAIM, "fencing_token": 30, "mode": "exclusive"}]
    _route_event(server, _answer(granted=granted))
    edit = _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository)
    _hook("claude-code", edit, signed_in)
    _expiring_session_routes(server)
    _hook("claude-code", {**edit, "tool_use_id": "toolu_01PastTwelveHours000000"}, signed_in)
    after = _route_event(server, _answer())

    _hook("claude-code", {**edit, "tool_use_id": "toolu_01AfterTheResume000000"}, signed_in)

    assert after[0].headers["authorization"] == "Bearer btn_ses_renewed"
    assert after[0].body["held_tokens"] == [{"claim": CLAIM, "fencing_token": 30}]


def test_a_restart_the_server_could_not_answer_keeps_the_session_and_the_next_edit_is_decided(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    """A restart that fails once (503) leaves the session as it was: after the outage window the next edit reaches
    the server, starts the session again and is decided, instead of passing unchecked until the host restarts."""
    _start(server, repository, signed_in)
    _expiring_session_routes(server)
    server.routes[("POST", "/v1/sessions")] = Reply(503, {"type": PROBLEMS + "unavailable", "status": 503})
    server.routes[("GET", "/v1/meta")] = Reply(200, {"service": "firefly-baton"})
    clock = Clock()
    edit = _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository)
    _hook("claude-code", edit, signed_in, clock=clock)
    _expiring_session_routes(server)  # the server answers again
    clock.value += 31  # past the outage window: a probe, then the event

    out = _hook("claude-code", {**edit, "tool_use_id": "toolu_01AfterAFailedRestart00"}, signed_in, clock=clock)

    assert server.paths()[-3:] == [
        f"POST /v1/sessions/{SESSION}/events",
        "POST /v1/sessions",
        f"POST /v1/sessions/{SESSION}/events",
    ]
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


EXPIRED = Reply(401, {"type": PROBLEMS + "token-expired", "status": 401})


@pytest.mark.parametrize("credential", ["BATON_TOKEN", "device token"])
def test_an_expired_baton_token_or_device_token_is_a_refusal_never_a_restart_or_an_outage(
    server: FakeServer, repository: Path, signed_in: dict[str, str], credential: str
) -> None:
    """Starting the session again renews only a stored session token: it would send an expired BATON_TOKEN or
    device token again as it is. Their 401 token-expired allows the edit as a refusal, buffers nothing for a replay
    that cannot succeed, and a fail-closed project does not deny it as if baton were unreachable."""
    started = _started(_answer(policy=FAIL_CLOSED))
    environment = signed_in
    if credential == "BATON_TOKEN":
        environment = {**signed_in, "BATON_TOKEN": "btn_svc_ci", "BATON_URL": server.origin}
    else:
        started["session_token"] = None  # not stored: the device token stands in for the session's own
    server.routes[("POST", "/v1/sessions")] = Reply(201, started)
    _hook("claude-code", _payload("claude-code-2.1.353/SessionStart.json", repository), environment)
    server.routes[("POST", f"/v1/sessions/{SESSION}/events")] = EXPIRED
    server.routes[("POST", "/v1/sessions")] = EXPIRED

    out = _hook("claude-code", _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository), environment)

    assert server.paths()[1:] == [f"POST /v1/sessions/{SESSION}/events"]
    assert out == {}
    assert OutageBuffer(Path(signed_in["BATON_DATA_DIR"]), "org_1").pending(now=NOW) == []


def test_a_restart_the_server_refuses_is_a_refusal_never_an_outage(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    """The stored session token expired and the device token that starts the session again is refused too (revoked
    with its device): a 4xx answer to the start is the server's refusal, so the edit is allowed, nothing is
    buffered, and a fail-closed project does not deny it."""
    server.routes[("POST", "/v1/sessions")] = Reply(201, _started(_answer(policy=FAIL_CLOSED)))
    _hook("claude-code", _payload("claude-code-2.1.353/SessionStart.json", repository), signed_in)
    _expiring_session_routes(server)
    server.routes[("POST", "/v1/sessions")] = Reply(401, {"type": PROBLEMS + "token-revoked", "status": 401})

    out = _hook("claude-code", _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository), signed_in)

    assert server.paths()[-2:] == [f"POST /v1/sessions/{SESSION}/events", "POST /v1/sessions"]
    assert out == {}
    assert OutageBuffer(Path(signed_in["BATON_DATA_DIR"]), "org_1").pending(now=NOW) == []


@pytest.mark.parametrize("slug", ["token-revoked", "unauthorized"])
def test_no_other_401_ever_starts_a_new_session(
    server: FakeServer, repository: Path, signed_in: dict[str, str], slug: str
) -> None:
    """A revoked token of a session nobody saw end is a stolen or lost credential, not an ended session."""
    _start(server, repository, signed_in)
    _restart_routes(server, Reply(401, {"type": PROBLEMS + slug, "status": 401}))

    out = _hook("claude-code", _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository), signed_in)

    assert out == {}  # allowed: a refusal is not a decision
    assert server.paths()[-1] == f"POST /v1/sessions/{SESSION}/events"
    assert "POST /v1/sessions" not in server.paths()[1:]


def test_without_a_login_session_start_says_how_to_sign_in(repository: Path, sandbox: dict[str, str]) -> None:
    out = _hook(
        "claude-code", _payload("claude-code-2.1.353/SessionStart.json", repository), {**sandbox, "CLAUDECODE": "1"}
    )

    assert out["hookSpecificOutput"]["additionalContext"] == SIGNED_OUT_TEXT


def test_an_environment_token_is_used_and_nothing_is_stored(
    server: FakeServer, repository: Path, sandbox: dict[str, str]
) -> None:
    environment = {**sandbox, "BATON_TOKEN": "btn_svc_ci", "BATON_URL": server.origin, "CLAUDECODE": "1"}
    server.routes[("POST", "/v1/sessions")] = Reply(201, _started())
    _route_event(server, _answer())

    _hook("claude-code", _payload("claude-code-2.1.353/SessionStart.json", repository), environment)
    _hook("claude-code", _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository), environment)

    assert {request.headers["authorization"] for request in server.requests} == {"Bearer btn_svc_ci"}
    assert read_secret(session_item(server.origin, SESSION), sandbox) is None


@pytest.mark.parametrize("raw", [b"not json", b"[1, 2]", b"\xff\xfe", b"{" * (4 * 1024 * 1024 + 2)])
def test_an_unreadable_payload_allows_and_warns_once(raw: bytes, sandbox: dict[str, str]) -> None:
    first = json.loads(run(["claude-code", "pre-tool"], raw, sandbox, now=Clock(), spawn=Spawns()))
    second = json.loads(run(["claude-code", "pre-tool"], raw, sandbox, now=Clock(), spawn=Spawns()))

    assert first["hookSpecificOutput"]["permissionDecision"] == "allow"
    assert second == {}


def test_a_codex_patch_is_checked_with_its_paths(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    environment = {**signed_in, "CODEX_THREAD_ID": "t"}
    environment.pop("CLAUDECODE")
    server.routes[("POST", "/v1/sessions")] = Reply(201, _started())
    _hook("codex", _payload("codex-cli-0.177.4/SessionStart.json", repository), environment)
    sent = _route_event(server, _answer("deny", "baton: src/locked.txt is held"))
    patch = f"*** Begin Patch\n*** Update File: {repository}/src/locked.txt\n@@\n-a\n+b\n*** End Patch"
    payload = _payload(
        "codex-cli-0.177.4/PreToolUse.apply_patch.denied.json", repository, tool_input={"command": patch}
    )

    out = _hook("codex", payload, environment)

    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert sent[0].body["paths"] == [{"path": "src/locked.txt", "op": "modify", "is_dir": False}]
    assert sent[0].body["host"]["kind"] == "codex"


def test_an_unreadable_payload_of_a_live_session_reports_its_keys_once(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    _start(server, repository, signed_in)
    sent = _route_event(server, _answer())
    broken = _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository)
    broken["tool_input"] = {"old_string": "VALUE-MARKER-91"}  # no file_path: the Claude Code parser cannot read it

    first = _hook("claude-code", broken, signed_in)
    second = _hook("claude-code", {**broken, "tool_use_id": "toolu_01Fixture0000000000000096"}, signed_in)

    assert first["hookSpecificOutput"]["permissionDecision"] == "allow"
    assert second == {}
    assert len(sent) == 1
    assert sent[0].body["host"]["kind"] == "unknown"
    assert sent[0].body["event"] == "edit.intent"
    assert "tool_input" in sent[0].body["unknown_keys"]
    assert "VALUE-MARKER-91" not in json.dumps(sent[0].body)


def test_an_edit_of_a_file_outside_the_checkout_sends_nothing_and_proceeds(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    """AC-174: the pre-edit hook of a file outside the checkout (another drive on Windows) sends nothing for it and
    lets the edit through; the host fixtures show a path on another drive counts as outside."""
    _start(server, repository, signed_in)
    sent = _route_event(server, _answer("deny", "would deny"))
    outside = _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository)
    outside["tool_input"]["file_path"] = str(repository.parent / "notes.txt")

    assert _hook("claude-code", outside, signed_in) == {}
    assert sent == []


# A hook in a cloud session (contracts/hooks.md "Cloud sessions"): Claude Code on the web runs the hooks a repository
# commits, with the member's connector token in BATON_TOKEN. The start sends that token with host.cloud; the session's
# other calls use the session token the start returns, kept with the session's cache (the cloud keeps no credential
# store), and the warning the server answers is shown while the edit proceeds.

CONNECTOR = "btn_con_ben"
"""Ben's connector token, set as ``BATON_TOKEN`` in the cloud environment."""
WARNING = "baton: notes.txt is held by Ana (Claude Code on ana-mbp)"


@pytest.fixture
def cloud(server: FakeServer, sandbox: dict[str, str]) -> dict[str, str]:
    """The environment of a hook in Claude Code on the web, as the cloud setup page sets it."""
    cloud = {"BATON_TOKEN": CONNECTOR, "BATON_URL": server.origin, "CLAUDECODE": "1", "CLAUDE_CODE_REMOTE": "true"}
    return {**sandbox, **cloud}


def start_in(server: FakeServer, checkout: Path, environment: dict[str, str]) -> Any:
    server.routes[("POST", "/v1/sessions")] = Reply(201, _started())
    return _hook("claude-code", _payload("claude-code-2.1.353/SessionStart.json", checkout), environment)


def test_a_cloud_start_sends_the_connector_token_and_says_it_runs_in_a_cloud(
    server: FakeServer,
    repository: Path,
    cloud: dict[str, str],
) -> None:
    start_in(server, repository, cloud)

    (started,) = server.requests
    assert started.headers["authorization"] == f"Bearer {CONNECTOR}"
    assert started.body["host"]["cloud"] is True


def test_a_cloud_sessions_edit_goes_with_its_session_token_and_shows_the_warning(
    server: FakeServer,
    repository: Path,
    cloud: dict[str, str],
    sandbox: dict[str, str],
) -> None:
    start_in(server, repository, cloud)
    sent = _route_event(server, _answer("warn", WARNING))

    out = _hook("claude-code", _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository), cloud)

    assert sent[0].headers["authorization"] == "Bearer btn_ses_secret"
    assert out["hookSpecificOutput"]["permissionDecision"] == "allow"
    assert WARNING in json.dumps(out)
    assert read_secret(session_item(server.origin, SESSION), sandbox) is None  # no credential store in a cloud


def test_a_cloud_sessions_heartbeat_renews_it_with_its_session_token(
    server: FakeServer,
    repository: Path,
    cloud: dict[str, str],
) -> None:
    start_in(server, repository, cloud)
    beats: list[str] = []

    def beat(request: Any) -> Reply:
        beats.append(request.headers["authorization"])
        return Reply(204)

    server.routes[("POST", f"/v1/sessions/{SESSION}/heartbeat")] = beat
    cache = SessionCache.open(Path(cloud["BATON_DATA_DIR"]), "claude-code", "00000000-0000-4000-8000-000000000001")

    heartbeat(cache.path, os.getpid(), cloud, sleep=lambda _: None, beats=1)

    assert beats == ["Bearer btn_ses_secret"]


def test_outside_a_cloud_the_environment_token_still_goes_with_every_call(
    server: FakeServer,
    repository: Path,
    cloud: dict[str, str],
) -> None:
    ci = {key: value for key, value in cloud.items() if key != "CLAUDE_CODE_REMOTE"}
    start_in(server, repository, ci)
    sent = _route_event(server, _answer())

    _hook("claude-code", _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository), ci)

    assert sent[0].headers["authorization"] == f"Bearer {CONNECTOR}"
    assert "cloud" not in server.requests[0].body["host"]
