"""The ``baton`` commands against a recording server: output, JSON fields and exit codes (R14.1, R14.2, R14.4)."""

from __future__ import annotations

import io
import json
import subprocess
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from baton_cli_testing.cli import git_folder, signed_in
from baton_cli_testing.directory_keyring import DirectoryKeyring
from baton_cli_testing.fake_server import FakeServer, Recorded, Reply
from keyring.errors import PasswordDeleteError

from baton_cli.cli import run
from baton_cli.context import Context
from baton_cli.credentials import CredentialStore
from baton_cli.hook.origin import Login, load_logins, remember_login
from baton_cli.hook.secrets import admin_item, device_item, read_secret, session_item
from baton_protocol.ids import encode

if TYPE_CHECKING:
    from baton_cli_testing.cli import Baton
    from baton_cli_testing.contract import ApiServer

SESSION = "ses_01jfb0q4z6x8n2m4k6h8g0f2d4"
ANA = "mbr_01jfb0q4z6x8n2m4k6h8g0f2d9"
CLAIM = "clm_01jfb0q4z6x8n2m4k6h8g0f2d4"
PROJECT = "prj_01jfb0q4z6x8n2m4k6h8g0f2d4"
ORG = {"id": "org_01jfb0q4z6x8n2m4k6h8g0f2d4", "slug": "acme", "name": "Acme"}
DEVICE = {"id": "dev_01jfb0q4z6x8n2m4k6h8g0f2d4", "kind": "local", "name": "ana-mbp", "status": "active", "version": 1}
# The public id of the device token record (a TypeID, not a credential).
DEVICE_TOKEN_ID = encode("tok", uuid.UUID(int=0x0123456789ABCDEF0123456789ABCDEF))


class Run:
    def __init__(self, sandbox: dict[str, str], cwd: Path) -> None:
        self.environment = dict(sandbox)
        self.cwd = cwd
        self.slept: list[float] = []

    def __call__(self, *arguments: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        context = Context(self.environment, out=out, err=err, cwd=str(self.cwd), sleep=self.slept.append)
        code = run(list(arguments), context)
        return code, out.getvalue(), err.getvalue()


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "payments"
    (root / "src" / "api").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "feat/refunds"], cwd=root, check=True)
    subprocess.run(["git", "config", "remote.origin.url", "git@github.com:Acme/Payments.git"], cwd=root, check=True)
    (root / "src" / "api" / "users.py").write_text("x\n", encoding="utf-8")
    return root


@pytest.fixture
def baton(sandbox: dict[str, str], repository: Path, server: FakeServer) -> Run:
    remember_login(
        Path(sandbox["BATON_DATA_DIR"]),
        Login(origin=server.origin, organization_id=ORG["id"], organization_slug="acme", device_id=DEVICE["id"]),
    )
    CredentialStore(sandbox).set(device_item(server.origin), "btn_dev_secret", expires_in=None)
    server.routes[("GET", "/v1/projects:resolve")] = Reply(
        200, {"project": {"id": PROJECT, "key": "acme/payments"}, "coordinated": True}
    )
    return Run(sandbox, repository)


def _conflict() -> dict[str, Any]:
    return {
        "claim": CLAIM,
        "holder": {"member": {"id": "mbr_1", "display_name": "Ana"}, "your_other_session": False},
        "mode": "exclusive",
        "patterns": ["src/api/**"],
        "granted_at": "2026-12-21T10:02:00Z",
        "lease_end": {"at": "2026-12-21T10:32:00Z", "seconds_remaining": 1800},
        "queue_length": 0,
    }


def test_login_runs_the_device_grant_and_stores_the_token_under_its_origin(
    sandbox: dict[str, str], repository: Path, server: FakeServer
) -> None:
    polls: list[Recorded] = []

    def poll(request: Recorded) -> Reply:
        polls.append(request)
        if len(polls) == 1:
            return Reply(400, {"error": "authorization_pending"})
        if len(polls) == 2:
            return Reply(400, {"error": "slow_down"})
        return Reply(
            200,
            {
                "access_token": "btn_dev_new",
                "token_type": "Bearer",
                "expires_in": 7_776_000,
                "device": DEVICE,
                "organization": ORG,
            },
        )

    server.routes[("POST", "/v1/auth/device/code")] = Reply(
        200,
        {
            "device_code": "dc",
            "user_code": "BCDF-GHJK",
            "verification_uri": f"{server.origin}/device",
            "expires_in": 600,
            "interval": 5,
        },
    )
    server.routes[("POST", "/v1/auth/device/token")] = poll
    baton = Run(sandbox, repository)

    code, out, err = baton("login", "--url", server.origin, "--name", "ana-mbp")

    assert code == 0
    assert "BCDF-GHJK" in err
    assert f"{server.origin}/device" in err
    assert "Acme" in out
    assert baton.slept == [5, 5, 10]
    assert read_secret(device_item(server.origin), sandbox) == "btn_dev_new"
    assert load_logins(Path(sandbox["BATON_DATA_DIR"]))[0] == server.origin
    assert "install_id_hash=" in server.requests[0].body
    assert "device_name=ana-mbp" in server.requests[0].body
    assert "btn_dev_new" not in out + err


def test_login_to_another_server_says_to_point_codex_at_it_again(
    sandbox: dict[str, str], repository: Path, server: FakeServer
) -> None:
    """D312: Codex's [mcp_servers.baton] table is written at the login origin; a new origin needs the install again."""
    config = Path(sandbox["CODEX_HOME"]) / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text('[mcp_servers.baton]\nurl = "https://old.example/mcp"\n', encoding="utf-8")
    server.routes[("POST", "/v1/auth/device/code")] = Reply(
        200, {"device_code": "dc", "user_code": "BCDF-GHJK", "verification_uri": "x", "expires_in": 600, "interval": 5}
    )
    server.routes[("POST", "/v1/auth/device/token")] = Reply(
        200, {"access_token": "btn_dev_new", "expires_in": 7_776_000, "device": DEVICE, "organization": ORG}
    )

    code, _, err = Run(sandbox, repository)("login", "--url", server.origin)

    assert code == 0
    assert (
        "Codex's baton MCP server stays at https://old.example/mcp; run baton hooks install --codex to point it to "
        f"{server.origin}.\n"
    ) in err


def test_a_command_rotates_a_device_token_a_day_old_and_sends_the_new_one(baton: Run, server: FakeServer) -> None:
    """ADR 0009: rotated on use at most daily; the CLI shares the hooks' one-at-a-time rotation (C-BE-11)."""
    import time

    from baton_cli.hook import rotation

    rotation.record(Path(baton.environment["BATON_DATA_DIR"]), server.origin, now=time.time() - 2 * 24 * 3600)
    server.routes[("POST", "/v1/tokens/current:rotate")] = Reply(200, {"token": "btn_dev_next", "token_info": {}})
    server.routes[("GET", "/v1/me")] = Reply(
        200, {"member": {"display_name": "Ana"}, "organization": ORG, "principal": {"kind": "device"}}
    )

    code, _, _ = baton("whoami")

    assert code == 0
    assert server.paths()[-2:] == ["POST /v1/tokens/current:rotate", "GET /v1/me"]
    assert server.requests[-1].headers["authorization"] == "Bearer btn_dev_next"
    assert read_secret(device_item(server.origin), baton.environment) == "btn_dev_next"


def test_login_starts_the_device_tokens_day_so_the_new_token_is_not_rotated_at_once(
    sandbox: dict[str, str], repository: Path, server: FakeServer
) -> None:
    server.routes[("POST", "/v1/auth/device/code")] = Reply(
        200, {"device_code": "dc", "user_code": "BCDF-GHJK", "verification_uri": "x", "expires_in": 600, "interval": 5}
    )
    server.routes[("POST", "/v1/auth/device/token")] = Reply(
        200, {"access_token": "btn_dev_new", "expires_in": 7_776_000, "device": DEVICE, "organization": ORG}
    )
    import time

    state = Path(sandbox["BATON_DATA_DIR"]) / "rotation" / f"{server.origin.replace(':', '_').replace('/', '_')}.json"
    state.parent.mkdir(parents=True)
    state.write_text('{"rotated_at": 0}', encoding="utf-8")  # the previous token's day, long past

    Run(sandbox, repository)("login", "--url", server.origin)

    assert json.loads(state.read_text(encoding="utf-8"))["rotated_at"] > time.time() - 60


def test_login_reports_a_denied_approval_with_exit_2(
    sandbox: dict[str, str], repository: Path, server: FakeServer
) -> None:
    server.routes[("POST", "/v1/auth/device/code")] = Reply(
        200,
        {
            "device_code": "dc",
            "user_code": "BCDF-GHJK",
            "verification_uri": f"{server.origin}/device",
            "expires_in": 600,
            "interval": 1,
        },
    )
    server.routes[("POST", "/v1/auth/device/token")] = Reply(400, {"error": "access_denied"})

    code, _, err = Run(sandbox, repository)("login", "--url", server.origin)

    assert code == 2
    assert "denied" in err


def test_an_admin_login_keeps_the_device_token_and_stores_a_separate_admin_token(
    baton: Run, server: FakeServer
) -> None:
    server.routes[("POST", "/v1/auth/device/code")] = Reply(
        200,
        {
            "device_code": "dc",
            "user_code": "BCDF-GHJK",
            "verification_uri": f"{server.origin}/device",
            "expires_in": 600,
            "interval": 1,
        },
    )
    server.routes[("POST", "/v1/auth/device/token")] = Reply(
        200,
        {
            "access_token": "btn_dev_admin",
            "token_type": "Bearer",
            "expires_in": 3600,
            "token_kind": "admin",
            "device": DEVICE,
            "organization": ORG,
        },
    )

    code, _, _ = baton("login", "--admin")

    assert code == 0
    assert read_secret(admin_item(server.origin), baton.environment) == "btn_dev_admin"
    assert read_secret(device_item(server.origin), baton.environment) == "btn_dev_secret"


def test_who_names_the_holder_with_exit_3_and_a_free_path_exits_0(baton: Run, server: FakeServer) -> None:
    """AC-68: baton who answers in text and JSON with an exit code."""

    def check(request: Recorded) -> Reply:
        path = request.body["paths"][0]
        held = path == "src/api/users.py"
        return Reply(
            200,
            {
                "results": [
                    {"path": path, "status": "conflict" if held else "ok", "conflicts": [_conflict()] if held else []}
                ],
                "lost": [],
                "decision": "deny" if held else "allow",
                "enforcement": "enforce",
                "text": "baton: src/api/users.py is held by Ana" if held else "",
            },
        )

    server.routes[("POST", "/v1/checks")] = check

    held_code, held_out, _ = baton("who", "src/api/users.py")
    json_code, json_out, _ = baton("who", "src/api/users.py", "--json")
    free_code, _, _ = baton("who", "README.md")

    assert (held_code, json_code, free_code) == (3, 3, 0)
    assert "held by Ana" in held_out
    assert json.loads(json_out)["results"][0]["conflicts"][0]["claim"] == CLAIM
    sent = server.requests[1].body
    assert sent == {"project": PROJECT, "paths": ["src/api/users.py"], "branch": "feat/refunds"}


def test_who_takes_a_path_relative_to_the_current_folder(baton: Run, server: FakeServer, repository: Path) -> None:
    server.routes[("POST", "/v1/checks")] = Reply(
        200, {"results": [], "lost": [], "decision": "allow", "enforcement": "advise", "text": ""}
    )
    baton.cwd = repository / "src"

    baton("who", "api/users.py")

    assert server.requests[-1].body["paths"] == ["src/api/users.py"]


def test_a_path_outside_the_repository_is_refused_with_exit_2(baton: Run, tmp_path: Path) -> None:
    code, _, err = baton("who", str(tmp_path / "elsewhere.txt"))

    assert code == 2
    assert "outside the repository" in err


def _claim(state: str = "granted", fencing: int = 1043) -> dict[str, Any]:
    return {
        "id": CLAIM,
        "resource": {"kind": "path", "patterns": ["src/api/**"]},
        "resource_key": "path:src/api/**",
        "mode": "exclusive",
        "state": state,
        "lease_class": "session",
        "holder": {"member": None, "your_other_session": False},
        "fencing_token": fencing,
        "queue_length": 0,
        "auto": False,
        "lease_end": {"at": "2026-12-21T10:32:00Z", "seconds_remaining": 1800},
    }


def test_claim_opens_a_direct_session_and_renew_and_release_send_the_fencing_token(
    baton: Run, server: FakeServer
) -> None:
    server.routes[("POST", "/v1/sessions")] = Reply(
        201,
        {
            "session": {"id": SESSION},
            "session_token": {"token": "btn_ses_direct", "token_info": {}},
            "answer": {},
            "briefing": {},
            "resumed": False,
            "lost_claims": [],
        },
    )
    server.routes[("POST", "/v1/claims")] = Reply(
        200, {"outcome": "granted", "claim": _claim(), "conflicts": [], "listed": [], "options": [], "text": ""}
    )
    server.routes[("POST", f"/v1/claims/{CLAIM}:renew")] = Reply(200, _claim(fencing=1043))
    server.routes[("POST", f"/v1/claims/{CLAIM}:release")] = Reply(200, _claim(state="released"))

    claimed = baton("claim", "src/api/**", "--reason", "refund refactor")
    renewed = baton("renew", CLAIM)
    released = baton("release", CLAIM)

    assert [claimed[0], renewed[0], released[0]] == [0, 0, 0]
    start, request = server.requests[1].body, server.requests[2].body
    assert start["host_kind"] == "direct"
    assert request == {
        "resource": {"kind": "path", "project": PROJECT, "patterns": ["src/api/**"], "branches": "feat/refunds"},
        "mode": "exclusive",
        "session": SESSION,
        "wait": False,
        "reason": "refund refactor",
    }
    assert server.requests[3].body == {"fencing_token": 1043}
    assert server.requests[4].body == {"fencing_token": 1043}
    assert read_secret(session_item(server.origin, SESSION), baton.environment) == "btn_ses_direct"


ENDED = {
    "type": "https://baton.firefly.dev/problems/session-ended",
    "title": "Session ended",
    "status": 409,
    "detail": "The session has ended; start a new one.",
}
NEW_SESSION = "ses_01jfb0q4z6x8n2m4k6h8g0f2d5"
OTHER_SESSION = "ses_01jfb0q4z6x8n2m4k6h8g0f2d7"


def _new_session(token: str = "btn_ses_new") -> Reply:  # noqa: S107 (a test token)
    return Reply(
        201,
        {
            "session": {"id": NEW_SESSION},
            "session_token": {"token": token, "token_info": {}},
            "answer": {},
            "briefing": {},
            "resumed": False,
            "lost_claims": [],
        },
    )


def _claims_while_session_ended(server: FakeServer) -> None:
    def create(request: Recorded) -> Reply:
        if request.body["session"] == SESSION:
            return Reply(409, ENDED)
        return Reply(200, {"outcome": "granted", "claim": _claim(), "conflicts": [], "listed": [], "options": []})

    server.routes[("POST", "/v1/claims")] = create
    server.routes[("POST", "/v1/sessions")] = _new_session()


def test_a_blank_baton_token_leaves_the_direct_session_token_stored(baton: Run, server: FakeServer) -> None:
    """A blank BATON_TOKEN is unset, as when the command chose the server and the device token: the session's token
    is stored, so the session's own calls use it."""
    baton.environment["BATON_TOKEN"] = "  "  # noqa: S105 (a blank variable)
    server.routes[("POST", "/v1/sessions")] = _new_session("btn_ses_direct")
    server.routes[("POST", "/v1/claims")] = Reply(
        200, {"outcome": "granted", "claim": _claim(), "conflicts": [], "listed": [], "options": [], "text": ""}
    )

    code, _, err = baton("claim", "src/api/**", "--reason", "refund refactor")

    assert (code, err) == (0, "")
    assert server.requests[-2].headers["authorization"] == "Bearer btn_dev_secret"
    assert read_secret(session_item(server.origin, NEW_SESSION), baton.environment) == "btn_ses_direct"


def test_a_blank_baton_token_leaves_the_agent_sessions_token_in_use(baton: Run, server: FakeServer) -> None:
    CredentialStore(baton.environment).set(session_item(server.origin, SESSION), "btn_ses_agent", expires_in=60)
    context = Context({**baton.environment, "BATON_SESSION": SESSION, "BATON_TOKEN": "  "}, out=io.StringIO())

    assert context.agent_session_token(server.origin) == "btn_ses_agent"


def test_a_command_whose_direct_session_ended_runs_once_more_in_a_new_session(baton: Run, server: FakeServer) -> None:
    """ADR 0037 decision 3: the server refused before changing anything, so the command runs again in a new one."""
    (Path(baton.environment["BATON_DATA_DIR"]) / "direct-session.json").write_text(
        json.dumps({server.origin: SESSION}), encoding="utf-8"
    )
    _claims_while_session_ended(server)

    code, _, _ = baton("claim", "src/api/**")

    assert code == 0
    posts = [path for path in server.paths() if path.startswith("POST")]
    assert posts == ["POST /v1/claims", "POST /v1/sessions", "POST /v1/claims"]
    assert server.requests[-1].body["session"] == NEW_SESSION
    stored = json.loads((Path(baton.environment["BATON_DATA_DIR"]) / "direct-session.json").read_text("utf-8"))
    assert stored == {server.origin: NEW_SESSION}


def test_a_named_session_that_ended_leaves_the_live_direct_session_alone(baton: Run, server: FakeServer) -> None:
    """The server's session-ended is about the session the command named, so nothing runs again in a new one."""
    stored = Path(baton.environment["BATON_DATA_DIR"]) / "direct-session.json"
    stored.write_text(json.dumps({server.origin: SESSION}), encoding="utf-8")
    server.routes[("POST", "/v1/runs/run_1:carry")] = Reply(409, ENDED)
    server.routes[("POST", "/v1/sessions")] = _new_session()

    code, _, _ = baton("run", "carry", "run_1", "--session", NEW_SESSION)

    assert (code, [path for path in server.paths() if path.startswith("POST")]) == (3, ["POST /v1/runs/run_1:carry"])
    assert json.loads(stored.read_text(encoding="utf-8")) == {server.origin: SESSION}


def test_ending_another_session_keeps_the_direct_session(baton: Run, server: FakeServer) -> None:
    stored = Path(baton.environment["BATON_DATA_DIR"]) / "direct-session.json"
    stored.write_text(json.dumps({server.origin: SESSION}), encoding="utf-8")
    server.routes[("POST", f"/v1/sessions/{NEW_SESSION}:end")] = Reply(202)

    code, _, _ = baton("session", "end", NEW_SESSION)

    assert (code, json.loads(stored.read_text(encoding="utf-8"))) == (0, {server.origin: SESSION})


def test_an_agent_session_that_ended_is_left_to_its_hooks(baton: Run, server: FakeServer) -> None:
    """BATON_SESSION is the host's session: its next hook call starts the new one, never a CLI command."""
    baton.environment["BATON_SESSION"] = SESSION
    _claims_while_session_ended(server)

    code, out, err = baton("claim", "src/api/**")

    assert code == 3
    assert "POST /v1/sessions" not in server.paths()
    assert "start a new one" in out + err


@pytest.mark.parametrize("answer", ["no answer", "unauthorized", "device-revoked"])
def test_mcp_headers_keeps_and_prints_the_stored_host_token_unless_the_session_refuses_it(
    baton: Run, server: FakeServer, answer: str
) -> None:
    """Only an ended session or an expired or revoked session token is a refusal (D738): with no answer, or another
    problem such as an unknown token or a revoked device, the helper prints the stored token and the host's own call
    reports what is wrong."""
    data = Path(baton.environment["BATON_DATA_DIR"])
    baton.environment["CLAUDE_CODE_MCP_SERVER_URL"] = f"{server.origin}/mcp"
    (data / "mcp-sessions.json").write_text(json.dumps({server.origin: {"claude-code": SESSION}}), encoding="utf-8")
    CredentialStore(baton.environment).set(session_item(server.origin, SESSION), "btn_ses_kept", expires_in=60)
    if answer == "no answer":
        server.stop()
    else:
        problem = {"type": f"https://baton.firefly.dev/problems/{answer}", "title": answer, "status": 401}
        server.routes[("GET", f"/v1/sessions/{SESSION}")] = Reply(401, problem)

    code, out, _ = baton("mcp-headers")

    assert (code, json.loads(out)) == (0, {"Authorization": "Bearer btn_ses_kept"})
    assert read_secret(session_item(server.origin, SESSION), baton.environment) == "btn_ses_kept"
    assert [request.path for request in server.requests if request.path == "/v1/sessions"] == []


@pytest.mark.parametrize("stored", ["ended", "token gone"])
def test_mcp_headers_replaces_a_host_session_that_ended_or_whose_token_is_gone(
    baton: Run, server: FakeServer, stored: str
) -> None:
    """ADR 0037 decision 3: never the token of a session that ended; the host's other sessions stay as they are."""
    data = Path(baton.environment["BATON_DATA_DIR"])
    baton.environment["CLAUDE_CODE_MCP_SERVER_URL"] = f"{server.origin}/mcp"
    (data / "mcp-sessions.json").write_text(
        json.dumps({server.origin: {"claude-code": SESSION, "codex": OTHER_SESSION}}), encoding="utf-8"
    )
    if stored == "ended":
        CredentialStore(baton.environment).set(session_item(server.origin, SESSION), "btn_ses_ended", expires_in=60)
        server.routes[("GET", f"/v1/sessions/{SESSION}")] = Reply(409, ENDED)
    server.routes[("POST", "/v1/sessions")] = _new_session("btn_ses_fresh")

    code, out, _ = baton("mcp-headers")

    assert (code, json.loads(out)) == (0, {"Authorization": "Bearer btn_ses_fresh"})
    checks = [r.headers["authorization"] for r in server.requests if r.path == f"/v1/sessions/{SESSION}"]
    assert checks == (["Bearer btn_ses_ended"] if stored == "ended" else [])  # checked with its own token
    starts = [request for request in server.requests if request.path == "/v1/sessions"]
    assert [(r.body["host_kind"], r.headers["authorization"]) for r in starts] == [
        ("claude-code", "Bearer btn_dev_secret")
    ]
    assert json.loads((data / "mcp-sessions.json").read_text("utf-8")) == {
        server.origin: {"claude-code": NEW_SESSION, "codex": OTHER_SESSION}
    }


@pytest.mark.parametrize(("status", "slug"), [(409, "session-ended"), (401, "token-expired"), (401, "token-revoked")])
def test_mcp_headers_removes_the_refused_token_of_the_host_session_it_replaces(
    baton: Run, server: FakeServer, status: int, slug: str
) -> None:
    """macOS and Windows keep a session token past its session's end and its 12 hours (only the Linux kernel keyring
    drops it), so a token the server refused would stay in the credential store for good; the other host's stays."""
    data = Path(baton.environment["BATON_DATA_DIR"])
    baton.environment["CLAUDE_CODE_MCP_SERVER_URL"] = f"{server.origin}/mcp"
    (data / "mcp-sessions.json").write_text(
        json.dumps({server.origin: {"claude-code": SESSION, "codex": OTHER_SESSION}}), encoding="utf-8"
    )
    store = CredentialStore(baton.environment)
    store.set(session_item(server.origin, SESSION), "btn_ses_refused", expires_in=60)
    store.set(session_item(server.origin, OTHER_SESSION), "btn_ses_codex", expires_in=60)
    problem = {"type": f"https://baton.firefly.dev/problems/{slug}", "title": slug, "status": status}
    server.routes[("GET", f"/v1/sessions/{SESSION}")] = Reply(status, problem)
    server.routes[("POST", "/v1/sessions")] = _new_session("btn_ses_fresh")

    code, out, _ = baton("mcp-headers")

    assert (code, json.loads(out)) == (0, {"Authorization": "Bearer btn_ses_fresh"})
    assert read_secret(session_item(server.origin, SESSION), baton.environment) is None
    assert read_secret(session_item(server.origin, NEW_SESSION), baton.environment) == "btn_ses_fresh"
    assert read_secret(session_item(server.origin, OTHER_SESSION), baton.environment) == "btn_ses_codex"


def test_mcp_headers_prints_the_new_token_when_the_store_will_not_remove_the_refused_one(
    baton: Run, server: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The host connects only with the helper's line: a store that refuses to remove a dead token never stops it."""

    def refuse(self: object, service: str, username: str) -> None:
        raise PasswordDeleteError("the keychain is locked")

    monkeypatch.setattr(DirectoryKeyring, "delete_password", refuse)
    data = Path(baton.environment["BATON_DATA_DIR"])
    baton.environment["CLAUDE_CODE_MCP_SERVER_URL"] = f"{server.origin}/mcp"
    (data / "mcp-sessions.json").write_text(json.dumps({server.origin: {"claude-code": SESSION}}), encoding="utf-8")
    CredentialStore(baton.environment).set(session_item(server.origin, SESSION), "btn_ses_ended", expires_in=60)
    server.routes[("GET", f"/v1/sessions/{SESSION}")] = Reply(409, ENDED)
    server.routes[("POST", "/v1/sessions")] = _new_session("btn_ses_fresh")

    code, out, err = baton("mcp-headers")

    assert (code, json.loads(out)) == (0, {"Authorization": "Bearer btn_ses_fresh"})
    assert "kept a session token the server refused (the keychain is locked); it no longer works" in err


def test_an_ended_hook_session_gives_way_to_the_hosts_own_session(baton: Run, server: FakeServer) -> None:
    """The ended session's token never starts the new one: the device token does, for the host's own session."""
    baton.environment.update(BATON_SESSION=SESSION, CLAUDE_CODE_MCP_SERVER_URL=f"{server.origin}/mcp")
    CredentialStore(baton.environment).set(session_item(server.origin, SESSION), "btn_ses_hook", expires_in=60)
    server.routes[("GET", f"/v1/sessions/{SESSION}")] = Reply(409, ENDED)
    server.routes[("POST", "/v1/sessions")] = _new_session("btn_ses_fresh")

    code, out, _ = baton("mcp-headers")

    assert (code, json.loads(out)) == (0, {"Authorization": "Bearer btn_ses_fresh"})
    starts = [request for request in server.requests if request.path == "/v1/sessions"]
    assert [(r.body["host_kind"], r.headers["authorization"]) for r in starts] == [
        ("claude-code", "Bearer btn_dev_secret")
    ]
    assert not (Path(baton.environment["BATON_DATA_DIR"]) / "direct-session.json").exists()


def test_mcp_headers_prints_a_live_hook_session_token_without_asking_for_the_host(
    baton: Run, server: FakeServer
) -> None:
    """The hooks' session comes first: a run that names no host still gets it while it lives."""
    baton.environment["BATON_SESSION"] = SESSION
    CredentialStore(baton.environment).set(session_item(server.origin, SESSION), "btn_ses_hook", expires_in=60)
    server.routes[("GET", f"/v1/sessions/{SESSION}")] = Reply(200, {"id": SESSION})

    code, out, err = baton("mcp-headers")

    assert (code, json.loads(out), err) == (0, {"Authorization": "Bearer btn_ses_hook"}, "")
    assert server.paths() == [f"GET /v1/sessions/{SESSION}"]


def test_a_claim_is_kept_with_the_session_that_holds_it_also_after_a_renew(baton: Run, server: FakeServer) -> None:
    """baton watch names a session for a save under a claim only when this device knows which session holds it."""
    server.routes[("POST", "/v1/sessions")] = Reply(
        201,
        {"session": {"id": SESSION}, "session_token": {"token": "btn_ses_direct", "token_info": {}}, "answer": {},
         "briefing": {}, "resumed": False, "lost_claims": []},
    )  # fmt: skip
    server.routes[("POST", "/v1/claims")] = Reply(
        200, {"outcome": "granted", "claim": _claim(), "conflicts": [], "listed": [], "options": [], "text": ""}
    )
    server.routes[("POST", f"/v1/claims/{CLAIM}:renew")] = Reply(200, _claim(fencing=1043))

    baton("claim", "src/api/**")
    claimed = json.loads((Path(baton.environment["BATON_DATA_DIR"]) / "claims.json").read_text(encoding="utf-8"))
    baton("renew", CLAIM)
    renewed = json.loads((Path(baton.environment["BATON_DATA_DIR"]) / "claims.json").read_text(encoding="utf-8"))

    assert claimed[CLAIM]["session"] == SESSION
    assert (renewed[CLAIM]["session"], renewed[CLAIM]["fencing_token"]) == (SESSION, 1043)


def test_a_conflicting_claim_exits_3(baton: Run, server: FakeServer) -> None:
    server.routes[("POST", "/v1/sessions")] = Reply(
        201, {"session": {"id": SESSION}, "answer": {}, "briefing": {}, "resumed": False, "lost_claims": []}
    )
    server.routes[("POST", "/v1/claims")] = Reply(
        409,
        {
            "type": "https://baton.firefly.dev/problems/claim-conflict",
            "title": "Claim conflict",
            "status": 409,
            "detail": "src/api/** is held by Ana",
            "conflicts": [_conflict()],
        },
    )

    code, out, _ = baton("claim", "src/api/**", "--json")

    assert code == 3
    assert json.loads(out)["conflicts"][0]["claim"] == CLAIM


def test_an_invalid_pattern_is_refused_before_any_call(baton: Run, server: FakeServer) -> None:
    code, _, err = baton("claim", "../outside/**")

    assert code == 2
    assert server.requests == []
    assert "../outside/**" in err


def test_a_missing_claim_exits_4(baton: Run, server: FakeServer) -> None:
    server.routes[("GET", f"/v1/claims/{CLAIM}")] = Reply(
        404, {"type": "https://baton.firefly.dev/problems/not-found", "title": "Not found", "status": 404}
    )

    assert baton("release", CLAIM)[0] == 4


def test_an_unreachable_server_exits_5(baton: Run, server: FakeServer) -> None:
    server.stop()

    code, _, err = baton("whoami")

    assert code == 5
    assert "unreachable" in err


def test_not_signed_in_exits_2_and_says_how_to_sign_in(sandbox: dict[str, str], repository: Path) -> None:
    code, _, err = Run(sandbox, repository)("whoami")

    assert code == 2
    assert "baton login" in err


def test_whoami_prints_the_member_and_the_json_has_the_api_fields(baton: Run, server: FakeServer) -> None:
    me = {
        "member": {
            "id": "mbr_1",
            "kind": "person",
            "status": "active",
            "org_role": "member",
            "display_name": "Ana",
            "version": 1,
        },
        "organization": {
            **ORG,
            "default_team": "team_1",
            "retention_months": 24,
            "legal_hold": False,
            "stale_end_minutes": 60,
            "surfaces": {},
            "version": 1,
        },
        "principal": {"kind": "device", "scopes": ["read"], "device": {"name": "ana-mbp", "kind": "local"}},
    }
    server.routes[("GET", "/v1/me")] = Reply(200, me)

    text = baton("whoami")
    as_json = baton("whoami", "--json")

    assert "Ana in Acme" in text[1]
    assert json.loads(as_json[1]) == me
    assert server.requests[-1].headers["authorization"] == "Bearer btn_dev_secret"


def test_logout_revokes_the_token_and_removes_every_local_credential(baton: Run, server: FakeServer) -> None:
    server.routes[("GET", "/v1/me")] = Reply(
        200,
        {
            "member": {},
            "organization": {},
            "principal": {"kind": "device", "token": DEVICE_TOKEN_ID, "scopes": []},
        },
    )
    server.routes[("POST", f"/v1/tokens/{DEVICE_TOKEN_ID}:revoke")] = Reply(200, {})
    CredentialStore(baton.environment).set(admin_item(server.origin), "btn_dev_admin", expires_in=3600)
    data = Path(baton.environment["BATON_DATA_DIR"])

    code, _, _ = baton("logout")

    assert code == 0
    assert server.requests[-1].body == {"reason": "signed out with baton logout"}
    assert read_secret(device_item(server.origin), baton.environment) is None
    assert read_secret(admin_item(server.origin), baton.environment) is None
    assert load_logins(data) == (None, {})
    assert not (data / "installation-id").exists()


ELSEWHERE = "https://baton.elsewhere.example"


@pytest.mark.parametrize(
    ("others", "left"),
    [({ELSEWHERE: {"codex": NEW_SESSION}}, {ELSEWHERE: {"codex": NEW_SESSION}}), ({}, None)],
    ids=["another server's host session stays", "no server left: the file goes"],
)
def test_logout_removes_the_mcp_hosts_own_sessions_of_the_server(
    baton: Run, server: FakeServer, others: dict[str, dict[str, str]], left: object
) -> None:
    """The header helper keeps the hosts' own sessions apart from the direct session (D728): a logout that left them
    would let an MCP host act with a stored session token after the person signed out."""
    server.routes[("GET", "/v1/me")] = Reply(
        200, {"member": {}, "organization": {}, "principal": {"kind": "device", "token": DEVICE_TOKEN_ID}}
    )
    server.routes[("POST", f"/v1/tokens/{DEVICE_TOKEN_ID}:revoke")] = Reply(200, {})
    data = Path(baton.environment["BATON_DATA_DIR"])
    hosts = {server.origin: {"claude-code": SESSION, "codex": OTHER_SESSION}, **others}
    (data / "mcp-sessions.json").write_text(json.dumps(hosts), encoding="utf-8")
    store = CredentialStore(baton.environment)
    store.set(session_item(server.origin, SESSION), "btn_ses_claude", expires_in=43_200)
    store.set(session_item(server.origin, OTHER_SESSION), "btn_ses_codex", expires_in=43_200)
    store.set(session_item(ELSEWHERE, NEW_SESSION), "btn_ses_elsewhere", expires_in=43_200)

    code, _, _ = baton("logout")

    assert code == 0
    assert read_secret(session_item(server.origin, SESSION), baton.environment) is None
    assert read_secret(session_item(server.origin, OTHER_SESSION), baton.environment) is None
    assert read_secret(session_item(ELSEWHERE, NEW_SESSION), baton.environment) == "btn_ses_elsewhere"
    assert _mcp_sessions(data) == left


def test_status_works_offline_and_exits_5(baton: Run, server: FakeServer) -> None:
    server.stop()

    code, out, _ = baton("status")

    assert code == 5
    assert server.origin in out
    assert "reachable    no" in out


def test_handoff_carries_the_held_claims_with_their_tokens(baton: Run, server: FakeServer) -> None:
    server.routes[("POST", "/v1/sessions")] = Reply(
        201, {"session": {"id": SESSION}, "answer": {}, "briefing": {}, "resumed": False, "lost_claims": []}
    )
    server.routes[("POST", "/v1/claims")] = Reply(
        200, {"outcome": "granted", "claim": _claim(), "conflicts": [], "listed": [], "options": [], "text": ""}
    )
    server.routes[("POST", "/v1/handoffs")] = Reply(201, {"id": "hof_1", "state": "proposed"})
    baton("claim", "src/api/**")

    code, _, _ = baton("handoff", "--to", "mbr_01jfb0q4z6x8n2m4k6h8g0f2d4", "--claim", CLAIM, "--state", "tests pass")

    assert code == 0
    assert server.requests[-1].body == {
        "receiver": {"kind": "member", "member": "mbr_01jfb0q4z6x8n2m4k6h8g0f2d4"},
        "claims": [{"claim": CLAIM, "fencing_token": 1043}],
        "items": [],
        "context": {"current_state": "tests pass"},
        "session": SESSION,
    }


@pytest.mark.parametrize(
    ("to", "lookups", "receiver"),
    [
        ("ana@acme.example", [{"email": "ana@acme.example"}], {"kind": "member", "member": ANA}),
        (ANA, [], {"kind": "member", "member": ANA}),
        ("next-session", [], {"kind": "next_session"}),
    ],
)
def test_handoff_to_an_email_sends_the_member_baton_finds_for_it(
    sandbox: dict[str, str],
    api: ApiServer,
    tmp_path: Path,
    to: str,
    lookups: list[dict[str, str]],
    receiver: dict[str, str],
) -> None:
    baton = signed_in(sandbox, api.origin, tmp_path)
    api.answer("startSession", {"session": {"id": SESSION}})
    member = {"id": ANA, "kind": "person", "status": "active", "org_role": "member", "display_name": "Ana"}
    api.answer("findMemberByEmail", {"items": [{**member, "version": 1}], "next_cursor": None})
    api.answer("createHandoff", {"id": "hof_01jfb0q4z6x8n2m4k6h8g0f2d4", "state": "proposed"})

    code, out, err = baton("handoff", "--to", to, "--item", "DOC-4d2kq8m1x0ab", "--next", "review chapter 2")

    assert (code, err) == (0, "")
    assert out == "Proposed handoff hof_01jfb0q4z6x8n2m4k6h8g0f2d4 (proposed) with 0 claims.\n"
    assert [call.body for call in api.calls("findMemberByEmail")] == lookups
    assert api.calls("createHandoff")[0].body["receiver"] == receiver
    assert api.violations == []


def test_a_handoff_of_a_claim_this_device_does_not_hold_is_refused(baton: Run, server: FakeServer) -> None:
    code, _, err = baton("handoff", "--to", "next-session", "--claim", CLAIM)

    assert code == 2
    assert "not a claim this device holds" in err
    assert server.requests == []


def test_tasks_lists_my_open_items_through_every_page(baton: Run, server: FakeServer) -> None:
    def items(request: Recorded) -> Reply:
        item = {
            "id": "T-ihu5cyodam75" if "cursor" not in request.path else "T-ihu5cyodam76",
            "title": "Export",
            "state": "ready",
            "bucket": "now",
        }
        return Reply(200, {"items": [item], "next_cursor": None if "cursor" in request.path else "c2"})

    server.routes[("GET", "/v1/items")] = items

    code, out, _ = baton("tasks")

    assert code == 0
    assert "T-ihu5cyodam75" in out
    assert "T-ihu5cyodam76" in out
    assert "assignee=me" in server.requests[0].path
    assert "open=true" in server.requests[0].path


def test_trace_of_a_file_walks_from_its_wire_path(baton: Run, server: FakeServer) -> None:
    server.routes[("GET", "/v1/trace")] = Reply(200, {"items": [], "next_cursor": None})

    baton("trace", "src/api/users.py", "--direction", "up")

    assert "node=path%3Asrc%2Fapi%2Fusers.py" in server.requests[-1].path
    assert "direction=up" in server.requests[-1].path


def test_mcp_headers_prints_a_session_token_and_never_the_device_token(baton: Run, server: FakeServer) -> None:
    baton.environment["CLAUDE_CODE_MCP_SERVER_URL"] = f"{server.origin}/mcp"
    server.routes[("POST", "/v1/sessions")] = Reply(
        201,
        {
            "session": {"id": SESSION},
            "session_token": {"token": "btn_ses_mcp", "token_info": {}},
            "answer": {},
            "briefing": {},
            "resumed": False,
            "lost_claims": [],
        },
    )

    code, out, _ = baton("mcp-headers")

    assert code == 0
    assert json.loads(out) == {"Authorization": "Bearer btn_ses_mcp"}
    assert "btn_dev_secret" not in out


def test_mcp_headers_prints_nothing_for_a_server_that_is_not_the_login_origin(baton: Run, server: FakeServer) -> None:
    baton.environment["CLAUDE_CODE_MCP_SERVER_URL"] = "https://attacker.test/mcp"

    code, out, err = baton("mcp-headers")

    assert (code, out) == (0, "{}\n")
    assert "attacker.test" in err
    assert server.requests == []


def test_mcp_headers_accepts_the_login_origin_mcp_url(baton: Run, server: FakeServer) -> None:
    baton.environment["CLAUDE_CODE_MCP_SERVER_URL"] = f"{server.origin}/mcp"
    server.routes[("POST", "/v1/sessions")] = Reply(
        201,
        {
            "session": {"id": SESSION},
            "session_token": {"token": "btn_ses_mcp", "token_info": {}},
            "answer": {},
            "briefing": {},
            "resumed": False,
            "lost_claims": [],
        },
    )

    assert json.loads(baton("mcp-headers")[1]) == {"Authorization": "Bearer btn_ses_mcp"}


# The header helper's session is the MCP host's own, never the person's direct session (packaging.md, D728) -------

HOST_SESSION = "ses_01jfb0q4z6x8n2m4k6h8g0f2d6"
HOST_TOKEN = "btn_ses_" + "h" * 43 + "_" + "c" * 6  # a test token in the contract's shape
NO_HOST = (
    "baton: mcp-headers cannot tell which agent host runs it; baton hooks install --codex writes the helper for Codex\n"
)


def _host_session_starts(api: ApiServer) -> None:
    api.answer(
        "startSession",
        {"session": {"id": HOST_SESSION}, "session_token": {"token": HOST_TOKEN, "token_info": {"kind": "session"}}},
    )


def _codex(origin: str) -> tuple[str, ...]:
    """The arguments of the header helper ``baton hooks install --codex`` writes for ``origin`` (D728, D741)."""
    return ("--host", "codex", "--url", f"{origin}/mcp")


def _mcp_sessions(data: Path) -> object:
    path = data / "mcp-sessions.json"
    return json.loads(path.read_text("utf-8")) if path.exists() else None


@pytest.mark.parametrize(
    ("variables", "arguments", "host_kind"),
    [
        ({"CLAUDE_CODE_MCP_SERVER_URL": "{origin}/mcp"}, [], "claude-code"),
        ({}, ["--host", "codex", "--url", "{origin}/mcp"], "codex"),
        ({"CLAUDE_CODE_MCP_SERVER_URL": "{origin}/mcp"}, ["--host", "codex"], "claude-code"),
        ({"BATON_MCP_URL": "{origin}/mcp"}, ["--host", "codex", "--url", "{origin}/mcp"], "codex"),
    ],
    ids=["claude code", "codex", "claude code's variable wins", "BATON_MCP_URL names no host"],
)
def test_mcp_headers_without_a_hook_token_starts_the_hosts_own_session(
    sandbox: dict[str, str],
    api: ApiServer,
    tmp_path: Path,
    variables: dict[str, str],
    arguments: list[str],
    host_kind: str,
) -> None:
    baton = signed_in(sandbox, api.origin, git_folder(tmp_path / "study"))
    baton.env.update({name: value.format(origin=api.origin) for name, value in variables.items()})
    _host_session_starts(api)

    code, out, err = baton("mcp-headers", *(argument.format(origin=api.origin) for argument in arguments))

    assert (code, json.loads(out), err) == (0, {"Authorization": f"Bearer {HOST_TOKEN}"}, "")
    start = api.calls("startSession")[0]
    assert start.headers["authorization"] == "Bearer btn_dev_secret"  # the device token starts it, never printed
    assert {key: start.body[key] for key in ("host_kind", "hooks", "repo")} == {
        "host_kind": host_kind,
        "hooks": "none",
        "repo": {"remote": "github.com/acme/market-study", "branch": "main"},
    }
    assert start.body["client"]["version"]
    assert _mcp_sessions(baton.data) == {api.origin: {host_kind: HOST_SESSION}}
    assert read_secret(session_item(api.origin, HOST_SESSION), baton.env) == HOST_TOKEN
    assert api.violations == []


@pytest.mark.parametrize("direct", [True, False], ids=["a live direct session", "no direct session"])
def test_mcp_headers_never_uses_or_creates_the_direct_session(
    sandbox: dict[str, str], api: ApiServer, tmp_path: Path, direct: bool
) -> None:
    baton = signed_in(sandbox, api.origin, tmp_path)
    baton.env["CLAUDE_CODE_MCP_SERVER_URL"] = f"{api.origin}/mcp"
    stored = baton.data / "direct-session.json"
    if direct:
        stored.write_text(json.dumps({api.origin: SESSION}), encoding="utf-8")
        baton.store(session_item(api.origin, SESSION), "btn_ses_direct", 43_200)
    before = stored.read_bytes() if direct else None
    _host_session_starts(api)

    code, out, _ = baton("mcp-headers")

    assert (code, json.loads(out)) == (0, {"Authorization": f"Bearer {HOST_TOKEN}"})
    assert (stored.read_bytes() if stored.exists() else None) == before
    assert api.calls("getSession") == []
    assert api.violations == []


def test_mcp_headers_reuses_the_hosts_session_while_it_lives(
    sandbox: dict[str, str], api: ApiServer, tmp_path: Path
) -> None:
    baton = signed_in(sandbox, api.origin, tmp_path)
    _host_session_starts(api)
    api.answer("getSession", {"id": HOST_SESSION})

    first = baton("mcp-headers", *_codex(api.origin))
    second = baton("mcp-headers", *_codex(api.origin))

    assert first == second == (0, json.dumps({"Authorization": f"Bearer {HOST_TOKEN}"}) + "\n", "")
    assert len(api.calls("startSession")) == 1
    assert [call.headers["authorization"] for call in api.calls("getSession")] == [f"Bearer {HOST_TOKEN}"]
    assert api.violations == []


def test_two_mcp_headers_runs_at_once_start_one_host_session(baton: Run, server: FakeServer) -> None:
    """Two helper runs with no stored session: the second waits for the first's start and prints its token, so no
    unused session shows in Live until it ends."""
    second_start = threading.Event()
    starts: list[Recorded] = []
    outputs: list[tuple[int, str, str]] = []
    racers: list[threading.Thread] = []

    def start(request: Recorded) -> Reply:
        starts.append(request)
        if len(starts) == 1:
            racer = threading.Thread(target=lambda: outputs.append(baton("mcp-headers", *_codex(server.origin))))
            racers.append(racer)
            racer.start()
            second_start.wait(timeout=1.0)  # a second start arrives in this window only while the runs race
        else:
            second_start.set()
        token = {"token": HOST_TOKEN, "token_info": {"kind": "session"}}
        return Reply(201, {"session": {"id": HOST_SESSION}, "session_token": token})

    server.routes[("POST", "/v1/sessions")] = start
    server.routes[("GET", f"/v1/sessions/{HOST_SESSION}")] = Reply(200, {"id": HOST_SESSION, "host_kind": "codex"})

    first = baton("mcp-headers", *_codex(server.origin))
    racers[0].join(timeout=30)

    printed = (0, json.dumps({"Authorization": f"Bearer {HOST_TOKEN}"}) + "\n", "")
    assert [first, *outputs] == [printed, printed]
    assert len(starts) == 1
    assert _mcp_sessions(Path(baton.environment["BATON_DATA_DIR"])) == {server.origin: {"codex": HOST_SESSION}}


def _named(baton: Baton, origin: str, named_by: str) -> None:
    """``SESSION`` with its token stored, named by ``BATON_SESSION`` or by the Codex entry of ``mcp-sessions.json``;
    Claude Code's entry names another session, which stays."""
    hosts = {"claude-code": OTHER_SESSION, **({"codex": SESSION} if named_by == "mcp-sessions.json" else {})}
    (baton.data / "mcp-sessions.json").write_text(json.dumps({origin: hosts}), encoding="utf-8")
    if named_by == "BATON_SESSION":
        baton.env["BATON_SESSION"] = SESSION
    baton.store(session_item(origin, SESSION), "btn_ses_old", 43_200)


@pytest.mark.parametrize("named_by", ["mcp-sessions.json", "BATON_SESSION"])
@pytest.mark.parametrize("slug", ["token-expired", "token-revoked"])
def test_mcp_headers_starts_a_new_host_session_when_the_server_refuses_the_stored_token(
    sandbox: dict[str, str], api: ApiServer, tmp_path: Path, slug: str, named_by: str
) -> None:
    """macOS and Windows keep a session token past its 12 hours (only the Linux kernel keyring drops it), so the
    server's 401 to the check says the token no longer works, as an ended session's 409 does."""
    baton = signed_in(sandbox, api.origin, tmp_path)
    _named(baton, api.origin, named_by)
    api.problem("getSession", 401, slug)
    _host_session_starts(api)

    code, out, err = baton("mcp-headers", *_codex(api.origin))

    assert (code, json.loads(out), err) == (0, {"Authorization": f"Bearer {HOST_TOKEN}"}, "")
    assert [call.headers["authorization"] for call in api.calls("getSession")] == ["Bearer btn_ses_old"]
    assert api.calls("startSession")[0].headers["authorization"] == "Bearer btn_dev_secret"
    assert _mcp_sessions(baton.data) == {api.origin: {"claude-code": OTHER_SESSION, "codex": HOST_SESSION}}
    assert api.violations == []


@pytest.mark.parametrize("named_by", ["mcp-sessions.json", "BATON_SESSION"])
def test_mcp_headers_never_prints_the_direct_sessions_token_whatever_names_it(
    sandbox: dict[str, str], api: ApiServer, tmp_path: Path, named_by: str
) -> None:
    """The check's answer names the session's host kind: the person's direct session gives way to the host's own,
    and its token stays stored for the person's terminal (C-DX-04, AB-78)."""
    baton = signed_in(sandbox, api.origin, tmp_path)
    _named(baton, api.origin, named_by)
    api.answer("getSession", {"id": SESSION, "host_kind": "direct"})
    _host_session_starts(api)

    code, out, err = baton("mcp-headers", *_codex(api.origin))

    assert (code, json.loads(out), err) == (0, {"Authorization": f"Bearer {HOST_TOKEN}"}, "")
    assert len(api.calls("getSession")) == 1  # the check that names the host kind, no other call
    assert _mcp_sessions(baton.data) == {api.origin: {"claude-code": OTHER_SESSION, "codex": HOST_SESSION}}
    assert read_secret(session_item(api.origin, SESSION), baton.env) == "btn_ses_old"
    assert api.violations == []


@pytest.mark.parametrize("variables", [{}, {"BATON_MCP_URL": "{origin}/mcp"}], ids=["no variable", "BATON_MCP_URL"])
def test_mcp_headers_that_cannot_tell_the_host_prints_nothing_and_starts_no_session(
    baton: Run, server: FakeServer, variables: dict[str, str]
) -> None:
    baton.environment.update({name: value.format(origin=server.origin) for name, value in variables.items()})
    data = Path(baton.environment["BATON_DATA_DIR"])
    (data / "direct-session.json").write_text(json.dumps({server.origin: SESSION}), encoding="utf-8")
    CredentialStore(baton.environment).set(session_item(server.origin, SESSION), "btn_ses_direct", expires_in=3600)

    code, out, err = baton("mcp-headers")

    assert (code, out, err) == (0, "{}\n", NO_HOST)
    assert server.requests == []
    assert _mcp_sessions(data) is None


# Codex's helper serves the server its --url names, whichever login is the default (packaging.md, D741) ----------

NO_SERVER = (
    "baton: this Codex helper names no server (--url); run baton hooks install --codex, or baton doctor --repair\n"
)


@pytest.fixture
def other() -> Iterator[FakeServer]:
    """B, a second server this device signs in to, beside A, the ``server`` fixture."""
    fake = FakeServer()
    fake.start()
    yield fake
    fake.stop()


def _also_signed_in_to(baton: Run, other: FakeServer, server: FakeServer) -> None:
    """Signed in to B too, with A the default again, as when Codex's table was written for A."""
    data = Path(baton.environment["BATON_DATA_DIR"])
    remember_login(
        data, Login(origin=other.origin, organization_id=ORG["id"], organization_slug="b", device_id=DEVICE["id"])
    )
    CredentialStore(baton.environment).set(device_item(other.origin), "btn_dev_other", expires_in=None)
    remember_login(
        data, Login(origin=server.origin, organization_id=ORG["id"], organization_slug="acme", device_id=DEVICE["id"])
    )
    other.routes[("POST", "/v1/sessions")] = _new_session("btn_ses_of_b")


def _revocable(server: FakeServer) -> None:
    server.routes[("GET", "/v1/me")] = Reply(
        200, {"member": {}, "organization": {}, "principal": {"kind": "device", "token": DEVICE_TOKEN_ID}}
    )
    server.routes[("POST", f"/v1/tokens/{DEVICE_TOKEN_ID}:revoke")] = Reply(200, {})


def _codex_table(baton: Run, url: str) -> None:
    config = Path(baton.environment["CODEX_HOME"]) / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(f'[mcp_servers.baton]\nurl = "{url}"\n', encoding="utf-8")


def test_the_codex_helper_prints_nothing_after_logout_of_its_server_while_another_stays_signed_in(
    baton: Run, server: FakeServer, other: FakeServer
) -> None:
    """Signed in to A and B with Codex set up for A: after baton logout of A, B becomes the default, and the helper
    for A's /mcp must not print B's session token, which Codex would send to A."""
    _also_signed_in_to(baton, other, server)
    _revocable(server)
    assert baton("logout")[0] == 0
    asked = len(server.requests)

    code, out, err = baton("mcp-headers", *_codex(server.origin))

    assert (code, out) == (0, "{}\n")
    assert err == (
        f"baton: mcp-headers prints no token for {server.origin}/mcp: you are not signed in to {server.origin}; run "
        f"baton login --url {server.origin}, or baton hooks install --codex to point Codex at the server you use\n"
    )
    assert other.requests == []
    assert len(server.requests) == asked


@pytest.mark.parametrize("hook_session", [False, True], ids=["no hook session", "a live hook session"])
def test_a_codex_helper_that_names_no_server_prints_nothing_and_asks_no_server(
    baton: Run, server: FakeServer, hook_session: bool
) -> None:
    """A table written before --url: its helper would follow the default login to whichever server that is, so it
    reads no token at all, not even a live hook session's."""
    if hook_session:
        baton.environment["BATON_SESSION"] = SESSION
        CredentialStore(baton.environment).set(session_item(server.origin, SESSION), "btn_ses_hook", expires_in=3600)

    code, out, err = baton("mcp-headers", "--host", "codex")

    assert (code, out, err) == (0, "{}\n", NO_SERVER)
    assert server.requests == []


def test_the_codex_helper_keeps_its_server_after_baton_login_to_another(
    sandbox: dict[str, str], api: ApiServer, server: FakeServer, tmp_path: Path
) -> None:
    """With Codex set up for A, baton login to B makes B the default; the helper for A's /mcp still starts A's own
    session with A's device token, and B hears nothing of it."""
    baton = signed_in(sandbox, api.origin, tmp_path)
    server.routes[("POST", "/v1/auth/device/code")] = Reply(
        200, {"device_code": "dc", "user_code": "BCDF-GHJK", "verification_uri": "x", "expires_in": 600, "interval": 5}
    )
    server.routes[("POST", "/v1/auth/device/token")] = Reply(
        200, {"access_token": "btn_dev_of_b", "expires_in": 7_776_000, "device": DEVICE, "organization": ORG}
    )
    assert baton("login", "--url", server.origin)[0] == 0
    assert load_logins(baton.data)[0] == server.origin
    asked = len(server.requests)
    _host_session_starts(api)

    code, out, err = baton("mcp-headers", *_codex(api.origin))

    assert (code, json.loads(out), err) == (0, {"Authorization": f"Bearer {HOST_TOKEN}"}, "")
    assert [call.headers["authorization"] for call in api.calls("startSession")] == ["Bearer btn_dev_secret"]
    assert _mcp_sessions(baton.data) == {api.origin: {"codex": HOST_SESSION}}
    assert len(server.requests) == asked
    assert api.violations == []


@pytest.mark.parametrize(
    "url",
    [
        "{origin}/v1",
        "{origin}/mcp/all",
        "{origin}/mcp?server=b",
        "{origin}/mcp#b",
        "http://ana@{authority}/mcp",
        "http://baton.example/mcp",
        "baton.example/mcp",
    ],
    ids=[
        "another path",
        "a longer path",
        "a query",
        "a fragment",
        "a user",
        "plain http off the loopback",
        "no scheme",
    ],
)
def test_a_codex_helper_whose_url_is_not_a_baton_servers_mcp_prints_nothing(
    baton: Run, server: FakeServer, url: str
) -> None:
    named = url.format(origin=server.origin, authority=server.origin.removeprefix("http://"))

    code, out, err = baton("mcp-headers", "--host", "codex", "--url", named)

    assert (code, out, err) == (
        0,
        "{}\n",
        f"baton: mcp-headers prints no token for {named}: it is not a baton server's /mcp\n",
    )
    assert server.requests == []


def test_a_codex_helper_prints_nothing_when_baton_url_names_another_server(
    baton: Run, server: FakeServer, other: FakeServer
) -> None:
    """BATON_URL selects the server of every command; for the helper it must agree with --url, even when it names a
    server this device is signed in to."""
    _also_signed_in_to(baton, other, server)
    baton.environment["BATON_URL"] = other.origin

    code, out, err = baton("mcp-headers", *_codex(server.origin))

    assert (code, out) == (0, "{}\n")
    assert err == f"baton: mcp-headers prints no token for {server.origin}/mcp: BATON_URL names {other.origin}\n"
    assert server.requests == other.requests == []


def test_a_codex_helper_prints_nothing_when_baton_token_is_set_without_baton_url(
    baton: Run, server: FakeServer
) -> None:
    """BATON_TOKEN belongs to the server BATON_URL names; --url names the server Codex calls, never the one the token
    was issued for, so it must not stand in for BATON_URL and carry the token to that server (D745, C-DX-03)."""
    baton.environment["BATON_TOKEN"] = "fake-ci-token-of-another-server"  # noqa: S105 (a test token)
    server.routes[("POST", "/v1/sessions")] = _new_session("btn_ses_would_leak")

    code, out, err = baton("mcp-headers", *_codex(server.origin))

    assert (code, out) == (0, "{}\n")
    assert err == f"baton: mcp-headers prints no token for {server.origin}/mcp: BATON_TOKEN is set without BATON_URL\n"
    assert server.requests == []


def test_a_codex_helper_names_baton_token_before_a_missing_login(
    baton: Run, server: FakeServer, other: FakeServer
) -> None:
    """The BATON_TOKEN refusal comes first: with no login for the --url server either, the person reads the
    variable to unset, not a sign-in that would still be refused."""
    baton.environment["BATON_TOKEN"] = "fake-ci-token-of-another-server"  # noqa: S105 (a test token)

    code, out, err = baton("mcp-headers", *_codex(other.origin))

    assert (code, out) == (0, "{}\n")
    assert err == f"baton: mcp-headers prints no token for {other.origin}/mcp: BATON_TOKEN is set without BATON_URL\n"
    assert server.requests == other.requests == []


@pytest.mark.parametrize(
    ("variables", "arguments"),
    [({}, ["--host", "codex", "--url", "{origin}/mcp"]), ({"CLAUDE_CODE_MCP_SERVER_URL": "{origin}/mcp"}, [])],
    ids=["codex", "claude code"],
)
def test_mcp_headers_with_baton_token_set_starts_no_session(
    baton: Run, server: FakeServer, variables: dict[str, str], arguments: list[str]
) -> None:
    """Nothing stores a session token for BATON_TOKEN, so a session the helper started would only stay unused for its
    12 hours: it refuses before any request, with one line."""
    baton.environment.update({"BATON_TOKEN": "btn_svc_ci", "BATON_URL": server.origin})
    baton.environment.update({name: value.format(origin=server.origin) for name, value in variables.items()})
    server.routes[("POST", "/v1/sessions")] = _new_session("btn_ses_unstored")

    code, out, err = baton("mcp-headers", *(argument.format(origin=server.origin) for argument in arguments))

    assert (code, out) == (0, "{}\n")
    assert err == "baton: mcp-headers prints no token while BATON_TOKEN is set; unset it where the agent host runs\n"
    assert server.requests == []


@pytest.mark.parametrize(
    ("variables", "arguments"),
    [({}, ["--host", "codex", "--url", "{origin}/mcp"]), ({"CLAUDE_CODE_MCP_SERVER_URL": "{origin}/mcp"}, [])],
    ids=["codex", "claude code"],
)
def test_mcp_headers_without_the_device_token_prints_nothing_and_exits_0(
    baton: Run, server: FakeServer, variables: dict[str, str], arguments: list[str]
) -> None:
    """Signed in, but the credential store lost the device token, so the host's session cannot start: a host reads
    the helper's output and not its exit code, so this refusal too is {} with one line on stderr and exit 0."""
    CredentialStore(baton.environment).delete(device_item(server.origin))
    baton.environment.update({name: value.format(origin=server.origin) for name, value in variables.items()})

    code, out, err = baton("mcp-headers", *(argument.format(origin=server.origin) for argument in arguments))

    assert (code, out) == (0, "{}\n")
    assert err == "baton: no session token for MCP (not signed in: run baton login --url https://<your baton server>)\n"
    assert server.requests == []


def test_logout_says_so_only_when_codexs_table_points_to_the_server_signed_out_of(
    baton: Run, server: FakeServer, other: FakeServer
) -> None:
    _also_signed_in_to(baton, other, server)
    _revocable(server)
    _revocable(other)
    _codex_table(baton, f"{server.origin}/mcp")

    elsewhere = baton("logout", "--url", other.origin)
    signed_out = baton("logout", "--url", server.origin)

    assert (elsewhere[0], signed_out[0]) == (0, 0)
    assert "Codex" not in elsewhere[2]
    assert (
        f"Codex's baton MCP server points to {server.origin}/mcp, which you signed out of: its helper prints {{}} "
        f"until you run baton login --url {server.origin}, or baton hooks install --codex to point it to another "
        "server.\n"
    ) in signed_out[2]


def test_the_help_lists_every_command_and_the_exit_codes(baton: Run, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, _ = baton("--help")
    text = capsys.readouterr().out

    assert code == 0
    for command in (
        "login",
        "logout",
        "whoami",
        "status",
        "session",
        "who",
        "check",
        "claim",
        "renew",
        "release",
        "handoff",
        "tasks",
        "task",
        "trace",
        "doctor",
        "hooks",
        "mcp-headers",
        "replay",
    ):
        assert command in text
    assert "3 conflict" in text
    assert "\n    heartbeat" not in text


def test_task_start_takes_the_lock_on_this_branch_in_the_cli_session(baton: Run, server: FakeServer) -> None:
    server.routes[("POST", "/v1/sessions")] = Reply(
        201, {"session": {"id": SESSION}, "answer": {}, "briefing": {}, "resumed": False, "lost_claims": []}
    )
    item = {"id": "T-ihu5cyodam75", "title": "Export", "state": "in_progress", "bucket": "now", "version": 3}
    server.routes[("POST", "/v1/items/T-ihu5cyodam75/transitions")] = Reply(200, item)

    code, out, _ = baton("task", "start", "T-ihu5cyodam75")

    assert code == 0
    assert server.requests[-1].body == {"event": "start", "branch": "feat/refunds", "session": SESSION}
    assert "in_progress" in out


def test_task_edit_sends_the_version_it_read_and_a_stale_version_exits_2(baton: Run, server: FakeServer) -> None:
    item = {"id": "T-ihu5cyodam75", "title": "Export", "state": "ready", "bucket": "next", "version": 7}
    server.routes[("GET", "/v1/items/T-ihu5cyodam75")] = Reply(200, item)
    server.routes[("PATCH", "/v1/items/T-ihu5cyodam75")] = Reply(
        412, {"type": "https://baton.firefly.dev/problems/stale-version", "title": "Stale version", "status": 412}
    )

    code, _, err = baton("task", "edit", "T-ihu5cyodam75", "--bucket", "now", "--reason", "customer escalation")

    assert code == 2
    assert server.requests[-1].headers["if-match"] == '"7"'
    assert server.requests[-1].body == {"bucket": "now", "reason": "customer escalation"}
    assert "Stale version" in err


def test_task_edit_without_a_change_is_refused(baton: Run, server: FakeServer) -> None:
    assert baton("task", "edit", "T-ihu5cyodam75", "--reason", "nothing to change")[0] == 2
    assert server.requests == []


def _cache_a_fail_closed_policy(baton: Run, repository: Path) -> None:
    """What the last answer told this device: the project fails closed, and uv.lock needs no claim."""
    from baton_cli.hook.git import resolve_repository
    from baton_cli.hook.git_hook import RepositoryState

    found = resolve_repository(str(repository))
    assert found is not None
    policy = {
        "fail": "closed",
        "kinds_needing_claims": ["path"],
        "exempt_paths": ["uv.lock"],
        "path_case": "insensitive",
        "fail_closed_contact": "ops@acme.example",
    }
    RepositoryState(Path(baton.environment["BATON_DATA_DIR"]), found).learn({"policy": policy})


def test_check_while_baton_is_unreachable_exits_6_when_the_project_fails_closed(
    baton: Run, server: FakeServer, repository: Path
) -> None:
    _cache_a_fail_closed_policy(baton, repository)
    server.stop()

    closed = baton("check", "src/api/users.py")
    exempt = baton("check", "uv.lock")

    assert closed[0] == 6
    assert "ops@acme.example" in closed[1]
    assert exempt[0] == 5


@pytest.mark.parametrize(
    ("method", "path", "status"),
    [("POST", "/v1/checks", 500), ("POST", "/v1/checks", 505), ("GET", "/v1/projects:resolve", 500)],
)
def test_check_when_the_server_fails_applies_the_cached_policy_like_an_outage(
    baton: Run, server: FakeServer, repository: Path, method: str, path: str, status: int
) -> None:
    """A script gates edits on exit 6: a server failure that the transport does not retry must not open the gate."""
    _cache_a_fail_closed_policy(baton, repository)
    server.routes[(method, path)] = Reply(
        status,
        {
            "type": "https://baton.firefly.dev/problems/unavailable",
            "title": "Internal error",
            "status": status,
            "detail": "Something failed on the server; the request id names it.",
            "instance": "req-e1b386def67fcd17",
        },
    )

    closed = baton("check", "src/api/users.py")
    exempt = baton("who", "uv.lock")

    assert closed == (
        6,
        "baton is unreachable and github.com/acme/payments requires a claim; edits are paused. "
        "Ask an admin: ops@acme.example\n",
        "",
    )
    assert exempt == (5, "baton unreachable: working uncoordinated\n", "")


SOURCE = "src_01jfb0q4z6x8n2m4k6h8g0f2d4"


def _resolved_with_source(server: FakeServer) -> None:
    """A project bound to several sources: the remote's resolution names the repository's own source."""
    server.routes[("GET", "/v1/projects:resolve")] = Reply(
        200,
        {
            "project": {"id": PROJECT, "key": "acme/payments"},
            "source": {"id": SOURCE, "kind": "git", "normalized_url": "github.com/acme/payments"},
            "coordinated": True,
        },
    )


def test_who_and_check_name_the_repositorys_source_so_a_project_with_several_sources_answers(
    baton: Run, server: FakeServer, repository: Path
) -> None:
    _resolved_with_source(server)
    server.routes[("POST", "/v1/checks")] = Reply(
        200, {"results": [], "lost": [], "decision": "allow", "enforcement": "enforce", "text": ""}
    )
    baton.cwd = repository / "src"

    who = baton("who", "api/users.py")
    check = baton("check", "api/users.py", "api/orders.py")

    assert (who[0], check[0]) == (0, 0)
    resolutions = [request.path for request in server.requests if request.path.startswith("/v1/projects:resolve")]
    assert all("path=src%2Fapi%2Fusers.py" in path for path in resolutions)
    bodies = [request.body for request in server.requests if request.path == "/v1/checks"]
    assert bodies == [
        {"project": PROJECT, "source": SOURCE, "paths": ["src/api/users.py"], "branch": "feat/refunds"},
        {
            "project": PROJECT,
            "source": SOURCE,
            "paths": ["src/api/users.py", "src/api/orders.py"],
            "branch": "feat/refunds",
        },
    ]


def test_claim_names_the_repositorys_source_found_from_the_current_folder(
    baton: Run, server: FakeServer, repository: Path
) -> None:
    _resolved_with_source(server)
    server.routes[("POST", "/v1/sessions")] = Reply(
        201, {"session": {"id": SESSION}, "answer": {}, "briefing": {}, "resumed": False, "lost_claims": []}
    )
    server.routes[("POST", "/v1/claims")] = Reply(
        200, {"outcome": "granted", "claim": _claim(), "conflicts": [], "listed": [], "options": [], "text": ""}
    )
    baton.cwd = repository / "src" / "api"

    code, out, _ = baton("claim", "src/api/**")

    assert code == 0
    assert out == f"granted: {CLAIM} (exclusive) on path:src/api/**\n"
    resolution = next(request.path for request in server.requests if request.path.startswith("/v1/projects:resolve"))
    assert "path=src%2Fapi" in resolution
    claimed = next(request.body for request in server.requests if request.path == "/v1/claims")
    assert claimed["resource"] == {
        "kind": "path",
        "project": PROJECT,
        "source": SOURCE,
        "patterns": ["src/api/**"],
        "branches": "feat/refunds",
    }


def test_a_named_source_is_sent_without_asking_baton_which_project_the_remote_is(
    baton: Run, server: FakeServer
) -> None:
    """AC-369 (in part: the remote's git source): A named source is sent as given."""
    server.routes[("POST", "/v1/checks")] = Reply(
        200, {"results": [], "lost": [], "decision": "allow", "enforcement": "enforce", "text": ""}
    )

    code, _, _ = baton("check", "src/api/users.py", "--source", SOURCE)

    assert code == 0
    assert [request.path for request in server.requests] == ["/v1/checks"]
    assert server.requests[0].body == {"source": SOURCE, "paths": ["src/api/users.py"], "branch": "feat/refunds"}


def test_a_project_whose_source_baton_cannot_tell_says_to_name_it(baton: Run, server: FakeServer) -> None:
    server.routes[("POST", "/v1/checks")] = Reply(
        422,
        {
            "type": "https://baton.firefly.dev/problems/validation",
            "title": "Validation failed",
            "status": 422,
            "detail": "The project has no single source; name the source.",
            "errors": [{"pointer": "/source", "message": "required"}],
        },
    )

    code, _, err = baton("check", "src/api/users.py")

    assert code == 2
    assert err.splitlines()[-1] == (
        "baton: name the source with --source <src_ id>; baton source ls lists the project's sources"
    )


def test_a_server_failure_names_its_request_id_and_exits_5(baton: Run, server: FakeServer) -> None:
    """AC-362 (in part: a write's may-have-changed words): A server failure names its request id."""
    server.routes[("GET", "/v1/me")] = Reply(
        500,
        {
            "type": "https://baton.firefly.dev/problems/unavailable",
            "title": "Internal error",
            "status": 500,
            "detail": "Something failed on the server; the request id names it.",
            "instance": "req-e1b386def67fcd17",
        },
    )

    code, out, err = baton("whoami")

    assert code == 5
    assert out == ""
    assert err == (
        "baton: the server failed on this request (500, request req-e1b386def67fcd17); the request changed nothing. "
        "Run the command again; if it fails again, give your baton administrator the request id.\n"
    )


def test_a_change_the_server_fails_may_have_been_made_and_says_to_check_before_running_it_again(
    baton: Run, server: FakeServer
) -> None:
    """A proxy can answer 500 after the server committed, and a second run sends a new idempotency key."""
    server.routes[("POST", f"/v1/claims/{CLAIM}:release")] = Reply(
        500, {"type": "about:blank", "title": "Internal Server Error", "status": 500}
    )

    code, out, err = baton("release", CLAIM, "--fencing-token", "7")

    assert (code, out) == (5, "")
    assert err == (
        "baton: the server failed on this request (500), and it may have made the change before it failed. Check "
        "before you run the command again; if it fails again, give your baton administrator the time it failed.\n"
    )


def test_a_server_that_fails_every_call_says_a_read_changed_nothing_and_a_write_may_have_been_made(
    baton: Run, server: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-362: A server failure says whether to run the command again. Every call fails but the project's
    resolution, so each command's own call fails: `baton task add` resolves its project before it writes, and a read
    that fails writes nothing."""
    failure = Reply(
        500,
        {
            "type": "https://baton.firefly.dev/problems/unavailable",
            "title": "Internal error",
            "status": 500,
            "detail": "Something failed on the server; the request id names it.",
            "instance": "req-e1b386def67fcd17",
        },
    )
    resolved = server.routes[("GET", "/v1/projects:resolve")]
    monkeypatch.setattr(
        server, "route", lambda call: resolved if call.path.startswith("/v1/projects:resolve") else failure
    )

    listed = baton("task", "ls")
    listed_call = server.requests[-1].method
    added = baton("task", "add", "DE figures")
    added_call = server.requests[-1].method

    assert listed == (
        5,
        "",
        "baton: the server failed on this request (500, request req-e1b386def67fcd17); the request changed nothing. "
        "Run the command again; if it fails again, give your baton administrator the request id.\n",
    )
    assert added == (
        5,
        "",
        "baton: the server failed on this request (500, request req-e1b386def67fcd17), and it may have made the change "
        "before it failed. Check before you run the command again; if it fails again, give your baton administrator "
        "the request id.\n",
    )
    assert (listed_call, added_call) == ("GET", "POST")


@pytest.mark.parametrize(
    ("command", "method", "path"),
    [
        (("work", "mine"), "GET", "/v1/assignments"),
        (("verify", "state"), "POST", "/v1/journal/state-verifications"),
    ],
)
def test_an_operation_the_server_does_not_serve_is_named_and_exits_2(
    baton: Run, server: FakeServer, command: tuple[str, ...], method: str, path: str
) -> None:
    server.routes[(method, path)] = Reply(
        404,
        {
            "type": "https://baton.firefly.dev/problems/not-found",
            "title": "Not found",
            "status": 404,
            "detail": "No such operation.",
            "instance": "req-0123456789abcdef",
        },
    )

    code, _, err = baton(*command)

    assert code == 2
    assert err == (
        f"baton: {server.origin} does not serve {method} {path}, which this command needs: the server is older than "
        "this CLI, or that part of baton is not built yet. Nothing changed.\n"
    )


def test_a_method_the_operation_does_not_accept_is_named_by_its_status_whatever_the_detail_says(
    baton: Run, server: FakeServer
) -> None:
    # What baton_server.app._unmatched answers for a method no controller serves: the generic bad-request detail.
    server.routes[("POST", "/v1/journal/state-verifications")] = Reply(
        405,
        {
            "type": "https://baton.firefly.dev/problems/bad-request",
            "title": "Method Not Allowed",
            "status": 405,
            "detail": "The request was refused.",
            "instance": "req-0123456789abcdef",
            "slug": "bad-request",
        },
    )

    code, _, err = baton("verify", "state")

    assert code == 2
    assert err == (
        f"baton: {server.origin} does not serve POST /v1/journal/state-verifications, which this command needs: the "
        "server is older than this CLI, or that part of baton is not built yet. Nothing changed.\n"
    )


def test_a_source_named_by_its_address_is_found_among_the_projects_sources(baton: Run, server: FakeServer) -> None:
    folder = "src_01jfb0q4z6x8n2m4k6h8g0f2d5"
    server.routes[("GET", f"/v1/projects/{PROJECT}/sources")] = Reply(
        200,
        [
            {
                "id": "bnd_1",
                "source": {
                    "id": SOURCE,
                    "kind": "git",
                    "normalized_url": "github.com/acme/payments",
                    "display_url": "github.com/Acme/Payments",
                },
                "path_prefix": "",
            },
            {
                "id": "bnd_2",
                "source": {
                    "id": folder,
                    "kind": "folder",
                    "normalized_url": "urn:baton:folder:shared",
                    "display_url": "urn:baton:folder:shared",
                },
                "path_prefix": "",
            },
        ],
    )
    server.routes[("POST", "/v1/checks")] = Reply(
        200, {"results": [], "lost": [], "decision": "allow", "enforcement": "advise", "text": ""}
    )

    found = baton("check", "src/api/users.py", "--source", "GitHub.com/Acme/Payments")
    missing = baton("check", "src/api/users.py", "--source", "urn:baton:folder:other")

    assert found[0] == 0
    assert next(r.body for r in server.requests if r.path == "/v1/checks")["source"] == SOURCE
    assert missing == (
        4,
        "",
        "baton: no source urn:baton:folder:other in this project: baton source ls lists its sources\n",
    )
