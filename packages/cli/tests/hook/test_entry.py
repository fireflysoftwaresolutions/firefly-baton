"""One host hook call end to end against a recording server (contracts/hooks.md, UC-2, UC-3, UC-11)."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from baton_cli_testing.fake_server import FakeServer, Recorded, Reply

from baton_cli.credentials import CredentialStore
from baton_cli.hook.buffer import OutageBuffer
from baton_cli.hook.cache import SessionCache
from baton_cli.hook.entry import SIGNED_OUT_TEXT, UNKNOWN_HOST_TEXT, run
from baton_cli.hook.origin import Login, remember_login
from baton_cli.hook.outage import OutageWindow
from baton_cli.hook.policy import FAIL_OPEN_TEXT
from baton_cli.hook.secrets import device_item, read_secret, session_item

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
) -> Any:
    out = run([host, "x"], json.dumps(payload).encode(), environment, now=clock or Clock(), spawn=spawns or Spawns())
    assert out.isascii()
    return json.loads(out)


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
    assert sent.body["client"]["seq"] == 1
    assert sent.headers["idempotency-key"] == sent.body["client"]["idempotency_key"]
    assert read_secret(session_item(server.origin, SESSION), signed_in) == "btn_ses_secret"
    assert spawns.commands[0][-5:-2] == ["heartbeat", "--cache", spawns.commands[0][-3]]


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


def test_fail_closed_denies_offline_with_the_contact(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    policy = {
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
    server.routes[("POST", "/v1/sessions")] = Reply(201, _started(_answer(policy=policy)))
    _hook("claude-code", _payload("claude-code-2.1.353/SessionStart.json", repository), signed_in)
    server.stop()

    out = _hook("claude-code", _payload("claude-code-2.1.353/PreToolUse.Edit.json", repository), signed_in)

    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "acme/demo requires a claim" in out["hookSpecificOutput"]["permissionDecisionReason"]
    assert "ops@acme.example" in out["hookSpecificOutput"]["permissionDecisionReason"]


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
