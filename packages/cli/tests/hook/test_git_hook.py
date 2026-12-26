"""``baton git-hook``: pre-commit, pre-push and post-commit against foreign claims (R13, UC-10, EC-16)."""

from __future__ import annotations

import hashlib
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from baton_cli_testing.fake_server import FakeServer, Recorded, Reply

from baton_cli.credentials import CredentialStore
from baton_cli.hook.cache import SessionCache
from baton_cli.hook.git_hook import PUSH_BATCH, run
from baton_cli.hook.origin import Login, remember_login
from baton_cli.hook.secrets import device_item


def _git(cwd: Path, *arguments: str) -> str:
    return subprocess.run(["git", *arguments], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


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


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "feat/refunds")
    _git(root, "config", "remote.origin.url", "git@github.com:Acme/Payments.git")
    (root / "src").mkdir()
    (root / "src" / "users.py").write_text("a\n", encoding="utf-8")
    (root / "old.py").write_text("old\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "initial")
    return root


@pytest.fixture
def signed_in(server: FakeServer, sandbox: dict[str, str]) -> dict[str, str]:
    remember_login(
        Path(sandbox["BATON_DATA_DIR"]),
        Login(origin=server.origin, organization_id="org_1", organization_slug="acme", device_id="dev_1"),
    )
    CredentialStore(sandbox).set(device_item(server.origin), "btn_dev_secret", expires_in=None)
    return dict(sandbox)


def _events(server: FakeServer, answer: dict[str, Any]) -> list[Recorded]:
    seen: list[Recorded] = []

    def handle(request: Recorded) -> Reply:
        seen.append(request)
        return Reply(200, answer)

    server.routes[("POST", "/v1/git-events")] = handle
    return seen


def test_pre_commit_sends_staged_paths_with_both_sides_of_a_rename_and_deletions(
    server: FakeServer, repository: Path, signed_in: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    sent = _events(server, _answer())
    (repository / "lib").mkdir()
    _git(repository, "mv", "src/users.py", "lib/users.py")
    _git(repository, "rm", "-q", "old.py")
    (repository / "new.py").write_text("n\n", encoding="utf-8")
    _git(repository, "add", "new.py")

    code = run("pre-commit", [], signed_in, cwd=str(repository))

    assert code == 0
    body = sent[0].body
    assert body["event"] == "commit.intent"
    assert sorted((entry["path"], entry["op"]) for entry in body["paths"]) == [
        ("lib/users.py", "move_to"),
        ("new.py", "create"),
        ("old.py", "delete"),
        ("src/users.py", "move_from"),
    ]
    assert body["repo"] == {
        "remote": "github.com/acme/payments",
        "branch": "feat/refunds",
        "head": _git(repository, "rev-parse", "HEAD"),
    }
    assert body["batch"] == {"index": 0, "count": 1}
    assert sent[0].headers["authorization"] == "Bearer btn_dev_secret"
    assert capsys.readouterr().err == ""


CACHED_SESSION = "ses_01jcachedhostsession00000y"


def _host_session_holding_users(environment: dict[str, str]) -> dict[str, str]:
    """A Claude Code session whose cache is baton session Y, holding src/users.py with fencing token 41."""
    cache = SessionCache.open(Path(environment["BATON_DATA_DIR"]), "claude-code", "host-1")
    cache.update(
        lambda data: data.update(
            session=CACHED_SESSION, held=[{"claim": "clm_users", "fencing_token": 41, "path": "src/users.py"}]
        )
    )
    return {**environment, "CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "host-1"}


def test_pre_commit_sends_the_tokens_the_hinted_host_session_holds(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    sent = _events(server, _answer())
    environment = _host_session_holding_users(signed_in)
    (repository / "src" / "users.py").write_text("b\n", encoding="utf-8")
    _git(repository, "add", "src/users.py")

    assert run("pre-commit", [], environment, cwd=str(repository)) == 0

    assert sent[0].body["session_hint"]["session"] == CACHED_SESSION
    assert sent[0].body["held_tokens"] == [{"claim": "clm_users", "fencing_token": 41}]


def test_pre_commit_sends_no_tokens_of_a_host_session_the_hint_does_not_name(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    """BATON_SESSION names session X while the host's cache is session Y's: Y's tokens are not X's to present."""
    sent = _events(server, _answer())
    environment = {**_host_session_holding_users(signed_in), "BATON_SESSION": "ses_01jnamedbybatonsession000x"}
    (repository / "src" / "users.py").write_text("b\n", encoding="utf-8")
    _git(repository, "add", "src/users.py")

    assert run("pre-commit", [], environment, cwd=str(repository)) == 0

    assert sent[0].body["session_hint"]["session"] == "ses_01jnamedbybatonsession000x"
    assert sent[0].body["held_tokens"] == []


def test_a_foreign_exclusive_claim_stops_the_commit_in_enforce(
    server: FakeServer, repository: Path, signed_in: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-481: A shell command that writes a file is caught at commit."""
    _events(server, _answer("deny", "baton: src/users.py is held by Ana; options: wait, request a handoff"))
    (repository / "src" / "users.py").write_text("b\n", encoding="utf-8")
    _git(repository, "add", "src/users.py")

    code = run("pre-commit", [], signed_in, cwd=str(repository))

    assert code == 1
    assert "src/users.py is held by Ana" in capsys.readouterr().err


def test_advise_warns_and_lets_the_commit_through(
    server: FakeServer, repository: Path, signed_in: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    _events(server, _answer("warn", "baton: Ana holds src/users.py (advise)"))
    (repository / "src" / "users.py").write_text("b\n", encoding="utf-8")
    _git(repository, "add", "src/users.py")

    assert run("pre-commit", [], signed_in, cwd=str(repository)) == 0
    assert "Ana holds src/users.py" in capsys.readouterr().err


def test_baton_unreachable_lets_the_commit_through_with_a_warning(
    repository: Path, signed_in: dict[str, str], server: FakeServer, capsys: pytest.CaptureFixture[str]
) -> None:
    server.stop()
    (repository / "src" / "users.py").write_text("b\n", encoding="utf-8")
    _git(repository, "add", "src/users.py")

    assert run("pre-commit", [], signed_in, cwd=str(repository)) == 0
    assert "baton unreachable: working uncoordinated" in capsys.readouterr().err


def test_fail_closed_cached_for_the_repository_stops_the_commit_offline(
    server: FakeServer, repository: Path, signed_in: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    policy = {
        "version": 1,
        "enforcement": "enforce",
        "fail": "closed",
        "auto_claim": True,
        "kinds_needing_claims": ["path"],
        "exempt_paths": [],
        "shared_paths": [],
        "path_case": "insensitive",
        "fail_closed_contact": "ops@acme.example",
        "cache_ttl_seconds": 300,
    }
    _events(server, _answer(policy=policy))
    (repository / "src" / "users.py").write_text("b\n", encoding="utf-8")
    _git(repository, "add", "src/users.py")
    run("pre-commit", [], signed_in, cwd=str(repository))
    server.stop()

    assert run("pre-commit", [], signed_in, cwd=str(repository)) == 1
    assert "ops@acme.example" in capsys.readouterr().err


def test_a_repository_bound_to_no_project_exits_at_once_next_time(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    sent = _events(server, _answer(coordinated=False))
    (repository / "src" / "users.py").write_text("b\n", encoding="utf-8")
    _git(repository, "add", "src/users.py")

    run("pre-commit", [], signed_in, cwd=str(repository))
    run("pre-commit", [], signed_in, cwd=str(repository))

    assert len(sent) == 1


def test_post_commit_records_the_commit_with_its_parents_and_never_blocks(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    sent = _events(server, _answer("deny", "ignored after the fact"))
    parent = _git(repository, "rev-parse", "HEAD")
    (repository / "src" / "users.py").write_text("b\n", encoding="utf-8")
    _git(repository, "commit", "-q", "-am", "change")

    code = run("post-commit", [], signed_in, cwd=str(repository))

    assert code == 0
    body = sent[0].body
    assert body["event"] == "commit.done"
    assert body["paths"] == [{"path": "src/users.py", "op": "modify"}]
    assert body["commit"]["sha"] == _git(repository, "rev-parse", "HEAD")
    assert body["commit"]["parents"] == [parent]
    assert body["commit"]["author_email_sha256"] == hashlib.sha256(b"dev@example.invalid").hexdigest()


def test_post_commit_hashes_the_author_email_trimmed_and_lowercased(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    sent = _events(server, _answer())
    (repository / "src" / "users.py").write_text("c\n", encoding="utf-8")
    _git(repository, "-c", "user.email=Ana.Ruiz@Acme.Example", "commit", "-q", "-am", "change")

    run("post-commit", [], signed_in, cwd=str(repository))

    assert sent[0].body["commit"]["author_email_sha256"] == hashlib.sha256(b"ana.ruiz@acme.example").hexdigest()


def test_post_commit_without_an_author_email_leaves_the_hash_out(
    server: FakeServer, repository: Path, signed_in: dict[str, str]
) -> None:
    sent = _events(server, _answer())
    (repository / "src" / "users.py").write_text("d\n", encoding="utf-8")
    _git(repository, "-c", "user.email=", "commit", "-q", "-am", "change")

    run("post-commit", [], signed_in, cwd=str(repository))

    commit = sent[0].body["commit"]
    assert "author_email_sha256" not in commit
    assert commit["sha"] == _git(repository, "rev-parse", "HEAD")


def test_pre_push_checks_the_paths_of_every_commit_the_remote_lacks(
    server: FakeServer, repository: Path, signed_in: dict[str, str], tmp_path: Path
) -> None:
    """AC-484: pre-push checks only the commits the remote does not have."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(remote))
    _git(repository, "remote", "add", "upstream", str(remote))
    _git(repository, "push", "-q", "upstream", "feat/refunds")
    for name in ("a.py", "b.py"):
        (repository / name).write_text(name, encoding="utf-8")
        _git(repository, "add", name)
        _git(repository, "commit", "-q", "-m", name)
    local = _git(repository, "rev-parse", "HEAD")
    pushed = _git(repository, "rev-parse", "upstream/feat/refunds")
    sent = _events(server, _answer())
    line = f"refs/heads/feat/refunds {local} refs/heads/feat/refunds {pushed}\n"

    code = run("pre-push", ["upstream", str(remote)], signed_in, cwd=str(repository), stdin=line)

    assert code == 0
    body = sent[0].body
    assert body["event"] == "push.intent"
    assert sorted(entry["path"] for entry in body["paths"]) == ["a.py", "b.py"]
    assert len(body["push"]["commits"]) == 2
    assert body["push"]["remote_ref"] == "refs/heads/feat/refunds"


def _upstream(repository: Path, tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(remote))
    _git(repository, "remote", "add", "upstream", str(remote))
    _git(repository, "push", "-q", "upstream", "feat/refunds")
    return remote


def _commit_file(repository: Path, name: str) -> str:
    (repository / name).write_text(name, encoding="utf-8")
    _git(repository, "add", name)
    _git(repository, "commit", "-q", "-m", name)
    return _git(repository, "rev-parse", "HEAD")


def test_pre_push_names_the_commits_each_ref_line_pushes_newest_first_and_none_for_a_deleted_ref(
    server: FakeServer, repository: Path, signed_in: dict[str, str], tmp_path: Path
) -> None:
    """AC-124 (in part: the hook's side): the pushed commits a clone without baton hooks made reach baton by name. A
    fast-forward names the commits past the remote's head, a new branch the commits on no remote branch, and a deleted
    ref names none."""
    remote = _upstream(repository, tmp_path)
    pushed = _git(repository, "rev-parse", "upstream/feat/refunds")
    first, second = _commit_file(repository, "a.py"), _commit_file(repository, "b.py")
    _git(repository, "checkout", "-q", "-b", "notes/pricing", pushed)
    note = _commit_file(repository, "pricing.md")
    _git(repository, "checkout", "-q", "feat/refunds")
    zero = "0" * 40
    sent = _events(server, _answer())
    lines = (
        f"refs/heads/feat/refunds {second} refs/heads/feat/refunds {pushed}\n"
        f"refs/heads/notes/pricing {note} refs/heads/notes/pricing {zero}\n"
        f"(delete) {zero} refs/heads/old-survey {pushed}\n"
    )

    assert run("pre-push", ["upstream", str(remote)], signed_in, cwd=str(repository), stdin=lines) == 0

    named = {request.body["push"]["remote_ref"]: request.body["push"]["commits"] for request in sent}
    assert named == {"refs/heads/feat/refunds": [second, first], "refs/heads/notes/pricing": [note]}
    assert {request.body["event"] for request in sent} == {"push.intent"}


def test_a_pushed_commit_that_changes_no_path_still_names_it(
    server: FakeServer, repository: Path, signed_in: dict[str, str], tmp_path: Path
) -> None:
    """AC-124 (in part: the hook's side): a push of an empty commit has no path to check, and still names the commit,
    so baton can record it."""
    remote = _upstream(repository, tmp_path)
    base = _git(repository, "rev-parse", "HEAD")
    _git(repository, "commit", "-q", "--allow-empty", "-m", "rerun the checks")
    empty = _git(repository, "rev-parse", "HEAD")
    sent = _events(server, _answer())
    line = f"refs/heads/feat/refunds {empty} refs/heads/feat/refunds {base}\n"

    assert run("pre-push", ["upstream", str(remote)], signed_in, cwd=str(repository), stdin=line) == 0

    assert [(request.body["paths"], request.body["push"]["commits"]) for request in sent] == [([], [empty])]
    assert sent[0].body["batch"] == {"index": 0, "count": 1}


def test_a_very_large_push_is_sent_in_batches(
    server: FakeServer, repository: Path, signed_in: dict[str, str], tmp_path: Path
) -> None:
    """AC-60: A very large push is checked in batches."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(remote))
    _git(repository, "remote", "add", "upstream", str(remote))
    _git(repository, "push", "-q", "upstream", "feat/refunds")
    many = repository / "many"
    many.mkdir()
    for index in range(PUSH_BATCH + 5):
        (many / f"{index}.txt").write_text("x", encoding="utf-8")
    _git(repository, "add", "many")
    _git(repository, "commit", "-q", "-m", "many")
    sent = _events(server, _answer())
    line = (
        f"refs/heads/feat/refunds {_git(repository, 'rev-parse', 'HEAD')} refs/heads/feat/refunds "
        f"{_git(repository, 'rev-parse', 'upstream/feat/refunds')}\n"
    )

    assert run("pre-push", ["upstream", str(remote)], signed_in, cwd=str(repository), stdin=line) == 0

    assert [request.body["batch"] for request in sent] == [{"index": 0, "count": 2}, {"index": 1, "count": 2}]
    assert sum(len(request.body["paths"]) for request in sent) == PUSH_BATCH + 5
    assert all(len(request.body["paths"]) <= PUSH_BATCH for request in sent)


def test_a_push_of_a_hundred_thousand_paths_is_checked_in_batches_of_ten_thousand_within_fifteen_seconds(
    server: FakeServer, repository: Path, signed_in: dict[str, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-60: a push whose commit changes 100,000 paths, none under a foreign claim, is checked over the loopback in
    batches of at most 10,000 paths, every path checked, within 15 seconds."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(remote))
    _git(repository, "remote", "add", "upstream", str(remote))
    _git(repository, "push", "-q", "upstream", "feat/refunds")
    pushed = _git(repository, "rev-parse", "HEAD")
    files = "".join(f"M 100644 :1 many/{index // 1000:03}/{index % 1000:03}.txt\n" for index in range(100_000))
    stream = (
        "blob\nmark :1\ndata 2\nx\n\n"
        "commit refs/heads/feat/refunds\ncommitter Ben <ben@acme.example> 1766311200 +0000\ndata 4\nmany\n"
        f"from {pushed}\n{files}\n"
    )
    subprocess.run(["git", "fast-import", "--quiet"], cwd=repository, input=stream, text=True, check=True)
    sent = _events(server, _answer())
    line = f"refs/heads/feat/refunds {_git(repository, 'rev-parse', 'feat/refunds')} refs/heads/feat/refunds {pushed}\n"

    started = time.monotonic()
    code = run("pre-push", ["upstream", str(remote)], signed_in, cwd=str(repository), stdin=line)
    took = time.monotonic() - started

    assert code == 0
    assert took < 15
    assert [request.body["batch"] for request in sent] == [{"index": n, "count": 10} for n in range(10)]
    assert all(len(request.body["paths"]) <= PUSH_BATCH == 10_000 for request in sent)
    assert len({entry["path"] for request in sent for entry in request.body["paths"]}) == 100_000
    assert capsys.readouterr().err == ""


def test_a_push_batch_answered_past_its_budget_leaves_its_paths_unchecked_counts_them_and_sends_the_rest(
    server: FakeServer, repository: Path, signed_in: dict[str, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """EC-16: a server that answers one batch of a large push too slowly is still reachable: the push sends its other
    batches, applies the fail policy (open here) to that batch's paths, says how many went unchecked, and the next
    hook reaches the server at once instead of skipping it as in an outage."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(remote))
    _git(repository, "remote", "add", "upstream", str(remote))
    _git(repository, "push", "-q", "upstream", "feat/refunds")
    pushed = _git(repository, "rev-parse", "HEAD")
    files = "".join(f"M 100644 :1 many/{index // 1000:03}/{index % 1000:03}.txt\n" for index in range(25_000))
    stream = (
        "blob\nmark :1\ndata 2\nx\n\n"
        "commit refs/heads/feat/refunds\ncommitter Ben <ben@acme.example> 1766311200 +0000\ndata 4\nmany\n"
        f"from {pushed}\n{files}\n"
    )
    subprocess.run(["git", "fast-import", "--quiet"], cwd=repository, input=stream, text=True, check=True)
    sent: list[Recorded] = []

    def handle(request: Recorded) -> Reply:
        sent.append(request)
        slow = request.body["event"] == "push.intent" and request.body["batch"]["index"] == 0
        return Reply(200, _answer(), delay=2.5 if slow else 0.0)

    server.routes[("POST", "/v1/git-events")] = handle
    line = f"refs/heads/feat/refunds {_git(repository, 'rev-parse', 'feat/refunds')} refs/heads/feat/refunds {pushed}\n"

    assert run("pre-push", ["upstream", str(remote)], signed_in, cwd=str(repository), stdin=line) == 0

    assert [request.body["batch"]["index"] for request in sent] == [0, 1, 2]
    assert "baton: 10000 paths were not checked within the time budget" in capsys.readouterr().err
    _git(repository, "reset", "-q")  # the index takes the imported commit, so only the next change is staged
    (repository / "src" / "users.py").write_text("b\n", encoding="utf-8")
    _git(repository, "add", "src/users.py")
    assert run("pre-commit", [], signed_in, cwd=str(repository)) == 0
    assert [request.body["event"] for request in sent[3:]] == ["commit.intent"]


def test_a_push_baton_cannot_reach_says_how_many_paths_went_unchecked(
    server: FakeServer, repository: Path, signed_in: dict[str, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """EC-16: a push no batch of which baton checked still says how many paths went unchecked."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(remote))
    _git(repository, "remote", "add", "upstream", str(remote))
    _git(repository, "push", "-q", "upstream", "feat/refunds")
    pushed = _git(repository, "rev-parse", "HEAD")
    (repository / "a.py").write_text("a\n", encoding="utf-8")
    (repository / "b.py").write_text("b\n", encoding="utf-8")
    _git(repository, "add", "a.py", "b.py")
    _git(repository, "commit", "-q", "-m", "two")
    server.stop()
    line = f"refs/heads/feat/refunds {_git(repository, 'rev-parse', 'feat/refunds')} refs/heads/feat/refunds {pushed}\n"

    assert run("pre-push", ["upstream", str(remote)], signed_in, cwd=str(repository), stdin=line) == 0

    err = capsys.readouterr().err
    assert "baton: 2 paths were not checked" in err
    assert "baton unreachable: working uncoordinated" in err


def test_outside_a_repository_the_hook_does_nothing(
    tmp_path: Path, signed_in: dict[str, str], server: FakeServer
) -> None:
    assert run("pre-commit", [], signed_in, cwd=str(tmp_path)) == 0
    assert server.requests == []
