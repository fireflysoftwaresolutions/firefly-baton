"""A cloud task's session from the CLI (contracts/hooks.md "Cloud sessions"): in a Codex cloud task no hook of baton's
runs, so the environment's setup script starts the task's session with ``baton session start --host codex`` on the
member's connector token in ``BATON_TOKEN``. The cloud has no credential store: the CLI keeps that session and its
token in its data folder, and ``baton check`` sends the session token, never the connector token, so the check
answers as the cloud session."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import time
from pathlib import Path

import pytest
from baton_cli_testing.cli import Baton, git_folder
from baton_cli_testing.contract import ApiServer
from baton_cli_testing.fake_server import FakeServer, Reply

from baton_cli.hook import git_hook
from baton_cli.hook.cloud import CloudSession, keep
from baton_cli.hook.outage import OutageWindow

CONNECTOR_TOKEN = "btn_con_" + "b" * 43 + "_" + "c" * 6  # a test token in the contract's shape
CLOUD_TOKEN = "btn_ses_" + "k" * 43 + "_" + "c" * 6  # a test token in the contract's shape
NEXT_TOKEN = "btn_ses_" + "n" * 43 + "_" + "c" * 6  # a test token in the contract's shape
CLOUD_SESSION = "ses_01jfb0q4z6x8n2m4k6h8g0f2d5"
NEXT_SESSION = "ses_01jfb0q4z6x8n2m4k6h8g0f2d6"
PROJECT = "prj_01jfb0q4z6x8n2m4k6h8g0f2d4"
SOURCE = "src_01jfb0q4z6x8n2m4k6h8g0f2d4"
CLAIM = "clm_01jfb0q4z6x8n2m4k6h8g0f2d4"


@pytest.fixture
def cloud(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    """A Codex cloud task's checkout: no device login, the connector token in ``BATON_TOKEN``."""
    baton = Baton(sandbox, api.origin, git_folder(tmp_path / "payments", "git@github.com:Acme/Payments.git"))
    baton.env.update(BATON_TOKEN=CONNECTOR_TOKEN, BATON_URL=api.origin)
    return baton


def started(api: ApiServer, session: str, token: str, *, trust: str = "cloud_reported") -> None:
    api.answer(
        "startSession",
        {
            "session": {"id": session, "host_kind": "codex", "trust": trust},
            "session_token": {"token": token, "token_info": {"kind": "session"}},
        },
        status=201,
    )


def checked(api: ApiServer) -> None:
    api.answer("resolveProject", {"project": {"id": PROJECT}, "source": {"id": SOURCE}})
    api.answer("checkPaths", {"results": [{"path": "src/api/users.py", "status": "ok", "conflicts": []}]})


def bearer(api: ApiServer, operation: str) -> list[str]:
    return [request.headers["authorization"] for request in api.by_operation.get(operation, [])]


def test_the_setup_scripts_start_keeps_the_cloud_session_and_check_sends_its_token(
    cloud: Baton, api: ApiServer
) -> None:
    started(api, CLOUD_SESSION, CLOUD_TOKEN)
    checked(api)

    start = cloud("session", "start", "--host", "codex", "--json")
    check = cloud("check", "src/api/users.py")

    assert start[0] == 0, start[2]
    assert json.loads(start[1]) == {"session": CLOUD_SESSION}
    (body,) = [request.body for request in api.by_operation["startSession"]]
    assert (body["host_kind"], body["hooks"]) == ("codex", "none")
    assert bearer(api, "startSession") == [f"Bearer {CONNECTOR_TOKEN}"]
    assert check[0] == 0, check[2]
    assert bearer(api, "checkPaths") == [f"Bearer {CLOUD_TOKEN}"]
    assert api.violations == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_the_kept_cloud_session_is_readable_by_its_owner_only(cloud: Baton, api: ApiServer) -> None:
    started(api, CLOUD_SESSION, CLOUD_TOKEN)

    assert cloud("session", "start", "--host", "codex")[0] == 0

    kept = [path for path in cloud.data.rglob("*") if path.is_file() and CLOUD_TOKEN in path.read_text("utf-8")]
    assert kept, "the session token was kept nowhere"
    assert {stat.S_IMODE(path.stat().st_mode) for path in kept} == {0o600}


def test_a_start_that_is_not_a_cloud_session_keeps_no_token(cloud: Baton, api: ApiServer) -> None:
    """``BATON_TOKEN`` holding a device token (a container, a CI runner) starts an ordinary session: its token is not
    kept, and a check keeps sending ``BATON_TOKEN``."""
    started(api, CLOUD_SESSION, CLOUD_TOKEN, trust="device_cli")
    checked(api)

    assert cloud("session", "start", "--host", "codex")[0] == 0
    assert cloud("check", "src/api/users.py")[0] == 0

    assert bearer(api, "checkPaths") == [f"Bearer {CONNECTOR_TOKEN}"]
    assert not [path for path in cloud.data.rglob("*") if path.is_file() and CLOUD_TOKEN in path.read_text("utf-8")]


@pytest.mark.parametrize("slug", ["token-revoked", "token-expired"])
def test_a_check_after_the_cloud_session_ended_starts_it_again_and_checks_once_more(
    cloud: Baton, api: ApiServer, slug: str
) -> None:
    """A cloud session no hook keeps alive ends after its lease, and its token with it: the next check starts the
    host's cloud session again with ``BATON_TOKEN``, keeps it, and runs once more with the new session's token (ADR
    0037 decision 3)."""
    started(api, CLOUD_SESSION, CLOUD_TOKEN)
    started(api, NEXT_SESSION, NEXT_TOKEN)
    assert cloud("session", "start", "--host", "codex")[0] == 0
    api.answer("resolveProject", {"project": {"id": PROJECT}, "source": {"id": SOURCE}})
    api.problem("checkPaths", 401, slug)
    api.answer("checkPaths", {"results": [{"path": "src/api/users.py", "status": "ok", "conflicts": []}]})

    code, _, err = cloud("check", "src/api/users.py")

    assert code == 0, err
    assert bearer(api, "checkPaths") == [f"Bearer {CLOUD_TOKEN}", f"Bearer {NEXT_TOKEN}"]
    starts = api.by_operation["startSession"]
    assert [request.headers["authorization"] for request in starts] == [f"Bearer {CONNECTOR_TOKEN}"] * 2
    assert [request.body["host_kind"] for request in starts] == ["codex", "codex"]
    assert cloud("check", "src/api/users.py")[0] == 0
    assert bearer(api, "checkPaths")[-1] == f"Bearer {NEXT_TOKEN}"  # the new session is the one kept
    assert api.violations == []


def test_a_claim_in_an_ended_cloud_session_starts_it_again_and_claims_in_the_new_one(
    cloud: Baton, api: ApiServer
) -> None:
    """A 409 ``session-ended`` to the kept session's claim: the claim runs again in the host's new cloud session."""
    started(api, CLOUD_SESSION, CLOUD_TOKEN)
    started(api, NEXT_SESSION, NEXT_TOKEN)
    assert cloud("session", "start", "--host", "codex")[0] == 0
    api.answer("resolveProject", {"project": {"id": PROJECT}, "source": {"id": SOURCE}})
    api.problem("createClaim", 409, "session-ended")
    api.answer("createClaim", {"outcome": "granted", "claim": {"id": CLAIM, "mode": "exclusive"}})

    code, _, err = cloud("claim", "src/api/**")

    assert code == 0, err
    claims = api.by_operation["createClaim"]
    assert [request.headers["authorization"] for request in claims] == [f"Bearer {CLOUD_TOKEN}", f"Bearer {NEXT_TOKEN}"]
    assert [request.body["session"] for request in claims] == [CLOUD_SESSION, NEXT_SESSION]
    assert api.violations == []


def staged_change(root: Path) -> None:
    """A commit of the scenario's file, then a staged change to it, as the task's agent leaves it before committing."""
    (root / "src" / "api").mkdir(parents=True)
    (root / "src" / "api" / "users.py").write_text("def refund():\n    return 0\n", encoding="utf-8")
    author = ["-c", "user.name=Ben", "-c", "user.email=ben@example.invalid"]
    for arguments in (["add", "--all"], [*author, "commit", "-q", "--no-verify", "-m", "chore: the file"]):
        subprocess.run(["git", *arguments], cwd=root, check=True, capture_output=True)
    (root / "src" / "api" / "users.py").write_text("def refund():\n    return 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "--all"], cwd=root, check=True, capture_output=True)


HELD = {
    "decision": "deny",
    "text": "baton: src/api/users.py is held by Ana (Claude Code on ana-mbp)",
    "coordinated": True,
}


def test_the_git_hooks_send_the_kept_cloud_sessions_token_and_name_its_session(cloud: Baton, api: ApiServer) -> None:
    started(api, CLOUD_SESSION, CLOUD_TOKEN)
    assert cloud("session", "start", "--host", "codex")[0] == 0
    staged_change(cloud.cwd)
    api.answer("postGitEvent", HELD)

    code = git_hook.run("pre-commit", [], cloud.env, cwd=str(cloud.cwd))

    assert code == 1
    (event,) = api.by_operation["postGitEvent"]
    assert event.headers["authorization"] == f"Bearer {CLOUD_TOKEN}"
    assert event.body["session_hint"] == {"session": CLOUD_SESSION, "host_kind": "codex", "host_session_id": None}
    assert api.violations == []


def test_a_git_hook_whose_cloud_session_token_is_refused_sends_the_connector_token(
    cloud: Baton, api: ApiServer
) -> None:
    """The kept session ended and its token is refused: the hook sends the event again with ``BATON_TOKEN``, still
    naming the host, so the server records it on the member's cloud device and the check still enforces."""
    started(api, CLOUD_SESSION, CLOUD_TOKEN)
    assert cloud("session", "start", "--host", "codex")[0] == 0
    staged_change(cloud.cwd)
    api.problem("postGitEvent", 401, "token-revoked")
    api.answer("postGitEvent", HELD)

    code = git_hook.run("pre-commit", [], cloud.env, cwd=str(cloud.cwd))

    assert code == 1
    events = api.by_operation["postGitEvent"]
    assert [event.headers["authorization"] for event in events] == [
        f"Bearer {CLOUD_TOKEN}",
        f"Bearer {CONNECTOR_TOKEN}",
    ]
    assert [event.body["session_hint"]["host_kind"] for event in events] == ["codex", "codex"]


def test_a_refusal_that_leaves_no_time_sends_nothing_more_and_marks_no_outage(
    sandbox: dict[str, str], server: FakeServer, tmp_path: Path
) -> None:
    """A refusal of the kept session's token that arrives near the end of the batch's budget leaves the paths
    unchecked, as a slow answer does: a second request with no time to answer would count as an outage and make the
    next hooks skip baton."""
    root = git_folder(tmp_path / "payments", "git@github.com:Acme/Payments.git")
    environment = {**sandbox, "BATON_TOKEN": CONNECTOR_TOKEN, "BATON_URL": server.origin}
    data = Path(environment["BATON_DATA_DIR"])
    keep(data, server.origin, CloudSession(CLOUD_SESSION, "codex", CLOUD_TOKEN))
    staged_change(root)
    problem = {"type": "https://baton.firefly.dev/problems/token-revoked", "title": "Token revoked", "status": 401}
    answers = [Reply(401, problem, delay=1.4), Reply(200, HELD)]  # 1.4 of the hook's 1.5 seconds for a batch
    server.routes[("POST", "/v1/git-events")] = lambda _: answers.pop(0)

    git_hook.run("pre-commit", [], environment, cwd=str(root))

    assert [request.headers["authorization"] for request in server.requests] == [f"Bearer {CLOUD_TOKEN}"]
    assert OutageWindow(data, server.origin).state(now=time.time()) == "online"
