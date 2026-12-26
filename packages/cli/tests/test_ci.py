"""``baton ci check-pr``: the pull request check the GitHub Action runs (D46, ADR 0027, packaging.md).

It asks ``checkPaths`` about every path the change touches (both sides of a rename) on the base branch, with the head
branch as the change's own (none for a fork's pull request); a ``deny`` fails the job and goes to the job summary.
When baton cannot answer, or a fork's run has no token, the workflow's ``on-unreachable`` decides, and the check says
``not checked`` (ADR 0027, decisions 5 and 6).
"""

from __future__ import annotations

import io
import json
import socket
import subprocess
from pathlib import Path
from typing import Any

import pytest
from baton_cli_testing.fake_server import FakeServer, Recorded, Reply

from baton_cli.cli import run
from baton_cli.context import Context

PROJECT = "prj_01jfb0q4z6x8n2m4k6h8g0f2d4"
SOURCE = "src_01jfb0q4z6x8n2m4k6h8g0f2d4"
TEXT = "baton: chapters/03-pricing.md is held by Ana (exclusive) for the EU fee launch"


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(["git", *arguments], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def change(tmp_path: Path) -> tuple[Path, str, str]:
    """A report's repository: the pull request edits, renames, adds and deletes one file each."""
    root = tmp_path / "market-study"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "remote.origin.url", "https://github.com/acme/market-study.git")
    for name in ("chapters/01-intro.md", "chapters/02-old-name.md", "data/fees.csv"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(f"{name}\n" * 20, encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "first draft")
    base = _git(root, "rev-parse", "HEAD")
    _git(root, "switch", "-q", "-c", "feat/pricing")
    (root / "chapters/01-intro.md").write_text("a new opening\n", encoding="utf-8")
    _git(root, "mv", "chapters/02-old-name.md", "chapters/03-pricing.md")
    (root / "chapters/04-résumé.md").write_text("summary\n", encoding="utf-8")
    _git(root, "rm", "-q", "data/fees.csv")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "pricing chapter")
    return root, base, _git(root, "rev-parse", "HEAD")


def _answer(decision: str, text: str = "") -> dict[str, Any]:
    return {"results": [], "lost": [], "decision": decision, "enforcement": "enforce", "text": text}


def _check(
    sandbox: dict[str, str],
    server: FakeServer,
    change: tuple[Path, str, str],
    tmp_path: Path,
    *flags: str,
    **variables: str,
) -> tuple[int, str, list[Recorded]]:
    code, summary, checks, _, _ = _run_check(sandbox, server, change, tmp_path, *flags, **variables)
    return code, summary, checks


def _run_check(
    sandbox: dict[str, str],
    server: FakeServer,
    change: tuple[Path, str, str],
    tmp_path: Path,
    *flags: str,
    **variables: str,
) -> tuple[int, str, list[Recorded], str, str]:
    """``baton ci check-pr`` as the action runs it: the exit code, the job summary, the checks sent, stdout, stderr."""
    root, base, head = change
    summary = tmp_path / "summary.md"
    environment = {
        **sandbox,
        "BATON_URL": server.origin,
        "BATON_TOKEN": "btn_svc_check",
        "GITHUB_STEP_SUMMARY": str(summary),
        **variables,
    }
    server.routes[("GET", "/v1/projects:resolve")] = Reply(
        200, {"project": {"id": PROJECT, "key": "acme/market-study"}, "source": {"id": SOURCE}, "coordinated": True}
    )
    arguments = [
        "ci",
        "check-pr",
        "--base",
        base,
        "--head",
        head,
        "--base-branch",
        "main",
        "--head-branch",
        "feat/pricing",
        *flags,
    ]
    out, err = io.StringIO(), io.StringIO()
    context = Context(environment, out=out, err=err, cwd=str(root), sleep=lambda _: None)
    code = run(arguments, context)
    checks = [request for request in server.requests if request.path == "/v1/checks"]
    written = summary.read_text(encoding="utf-8") if summary.exists() else ""
    return code, written, checks, out.getvalue(), err.getvalue()


def _silent_origin() -> str:
    """An origin nothing listens on: the connection is refused at once."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return f"http://127.0.0.1:{port}"


def test_every_changed_path_is_checked_on_the_base_branch_with_the_head_branch_as_its_own(
    sandbox: dict[str, str], server: FakeServer, change: tuple[Path, str, str], tmp_path: Path
) -> None:
    server.routes[("POST", "/v1/checks")] = Reply(200, _answer("allow"))

    code, _, checks = _check(sandbox, server, change, tmp_path)

    assert code == 0
    body = checks[0].body
    assert sorted(body["paths"]) == [
        "chapters/01-intro.md",
        "chapters/02-old-name.md",
        "chapters/03-pricing.md",
        "chapters/04-résumé.md",
        "data/fees.csv",
    ]
    assert {key: body[key] for key in ("project", "source", "branch", "own_branch")} == {
        "project": PROJECT,
        "source": SOURCE,
        "branch": "main",
        "own_branch": "feat/pricing",
    }
    assert "session" not in body  # a read-only check: no session,
    assert "auto_claim" not in body  # and it never claims
    assert checks[0].headers["authorization"] == "Bearer btn_svc_check"


def test_a_denied_path_fails_the_check_and_its_text_goes_to_the_job_summary(
    sandbox: dict[str, str], server: FakeServer, change: tuple[Path, str, str], tmp_path: Path
) -> None:
    server.routes[("POST", "/v1/checks")] = Reply(200, _answer("deny", TEXT))

    code, summary, _ = _check(sandbox, server, change, tmp_path)

    assert code == 1
    assert TEXT in summary


@pytest.mark.parametrize("decision", ["warn", "allow"])
def test_a_warning_or_an_allow_passes(
    sandbox: dict[str, str], server: FakeServer, change: tuple[Path, str, str], tmp_path: Path, decision: str
) -> None:
    server.routes[("POST", "/v1/checks")] = Reply(200, _answer(decision, "baton: Ben works next to it"))

    code, summary, _ = _check(sandbox, server, change, tmp_path)

    assert code == 0
    assert "Ben works next to it" in summary


def test_an_unreachable_baton_passes_by_default_and_says_not_checked(
    sandbox: dict[str, str], server: FakeServer, change: tuple[Path, str, str], tmp_path: Path
) -> None:
    server.routes[("POST", "/v1/checks")] = Reply(503, {"type": "x/unavailable", "status": 503})

    code, summary, _, out, _ = _run_check(sandbox, server, change, tmp_path, GITHUB_ACTIONS="true")

    assert code == 0
    assert "⚠ baton: not checked" in summary
    assert "It passes because on-unreachable is pass" in summary
    assert "::warning title=baton pull request check::baton unreachable: the pull request was not checked" in out


def test_an_unreachable_baton_fails_with_exit_6_when_on_unreachable_is_fail(
    sandbox: dict[str, str], server: FakeServer, change: tuple[Path, str, str], tmp_path: Path
) -> None:
    code, summary, _, out, _ = _run_check(
        sandbox,
        server,
        change,
        tmp_path,
        "--on-unreachable",
        "fail",
        BATON_URL=_silent_origin(),
        GITHUB_ACTIONS="true",
    )

    assert code == 6
    assert "✗ baton: not checked" in summary
    assert "It fails because on-unreachable is fail" in summary
    assert "::error title=baton pull request check::baton unreachable" in out


def test_a_rate_limited_baton_counts_as_unreachable(
    sandbox: dict[str, str], server: FakeServer, change: tuple[Path, str, str], tmp_path: Path
) -> None:
    server.routes[("POST", "/v1/checks")] = Reply(429, {"type": "x/rate-limited", "status": 429})

    code, summary, checks = _check(sandbox, server, change, tmp_path, "--on-unreachable", "fail")

    assert (code, len(checks) > 1) == (6, True)  # after the client's own retries
    assert "not checked" in summary


@pytest.mark.parametrize("status", [401, 403, 404, 422])
def test_a_refused_request_is_a_setup_error_whatever_on_unreachable_says(
    sandbox: dict[str, str], server: FakeServer, change: tuple[Path, str, str], tmp_path: Path, status: int
) -> None:
    server.routes[("POST", "/v1/checks")] = Reply(status, {"type": "x/refused", "title": "Refused", "status": status})

    code, summary, _, _, err = _run_check(sandbox, server, change, tmp_path, "--on-unreachable", "pass")

    assert (code, "not checked" in summary) == (2, False)
    assert str(status) in err


def test_a_fork_sends_no_own_branch(
    sandbox: dict[str, str], server: FakeServer, change: tuple[Path, str, str], tmp_path: Path
) -> None:
    """A fork's owner names its branch, so no claim counts as the change's own (ADR 0027, decision 6)."""
    server.routes[("POST", "/v1/checks")] = Reply(200, _answer("deny", TEXT))

    code, summary, checks = _check(sandbox, server, change, tmp_path, "--fork")

    assert (code, checks[0].body["branch"], "own_branch" in checks[0].body) == (1, "main", False)
    assert "From a fork: no claim counts as this change's own." in summary
    assert "feat/pricing" not in summary


@pytest.mark.parametrize(("on_unreachable", "exit_code"), [("pass", 0), ("fail", 6)])
def test_a_fork_without_a_token_is_not_checked_and_follows_on_unreachable(
    sandbox: dict[str, str],
    server: FakeServer,
    change: tuple[Path, str, str],
    tmp_path: Path,
    on_unreachable: str,
    exit_code: int,
) -> None:
    code, summary, _ = _check(
        sandbox, server, change, tmp_path, "--fork", "--on-unreachable", on_unreachable, BATON_TOKEN=""
    )

    assert (code, server.requests) == (exit_code, [])
    assert "no baton token: GitHub passes no secrets to pull requests from forks" in summary
    assert f"because on-unreachable is {on_unreachable}" in summary


def test_a_run_without_a_token_outside_a_fork_is_a_setup_error(
    sandbox: dict[str, str], server: FakeServer, change: tuple[Path, str, str], tmp_path: Path
) -> None:
    code, summary, _, _, err = _run_check(sandbox, server, change, tmp_path, BATON_TOKEN="")

    assert (code, server.requests, summary) == (2, [], "")
    assert "the action's token input" in err


def test_the_json_says_whether_baton_checked_the_change(
    sandbox: dict[str, str], server: FakeServer, change: tuple[Path, str, str], tmp_path: Path
) -> None:
    server.routes[("POST", "/v1/checks")] = Reply(503, {"type": "x/unavailable", "status": 503})

    _, _, _, out, _ = _run_check(sandbox, server, change, tmp_path, "--json", "--fork", GITHUB_ACTIONS="true")

    report = json.loads(out)
    assert {key: report[key] for key in ("decision", "checked", "reason", "on_unreachable", "fork")} == {
        "decision": None,
        "checked": False,
        "reason": "unreachable",
        "on_unreachable": "pass",
        "fork": True,
    }
    assert "offline" not in report


def test_commits_the_checkout_does_not_have_say_how_to_fetch_them(
    sandbox: dict[str, str], server: FakeServer, change: tuple[Path, str, str], tmp_path: Path
) -> None:
    root, _, head = change
    err = io.StringIO()
    environment = {**sandbox, "BATON_URL": server.origin, "BATON_TOKEN": "btn_svc_check"}
    arguments = ["ci", "check-pr", "--base", "0" * 40, "--head", head, "--base-branch", "main", "--head-branch", "x"]

    code = run(arguments, Context(environment, out=io.StringIO(), err=err, cwd=str(root)))

    assert code == 2
    assert "fetch-depth" in err.getvalue()
    assert server.requests == []
