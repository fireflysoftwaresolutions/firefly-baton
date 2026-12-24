"""The repository facts the CLI adds to each event (contracts/hooks.md ``repo``, R8.8, R39.4)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from baton_cli.hook.git import blob_hashes, ignored_paths, resolve_repository


def _git(cwd: Path, *arguments: str) -> str:
    return subprocess.run(["git", *arguments], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "Ana María" / "payments"
    root.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "feat/refunds")
    _git(root, "config", "user.email", "dev@example.invalid")
    _git(root, "config", "user.name", "Dev")
    _git(root, "config", "remote.origin.url", "git@github.com:Acme/Payments.git")
    (root / ".gitignore").write_text("build/\n*.log\n", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("print('a')\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "initial")
    return root


def test_the_repository_gives_its_root_normalized_remote_branch_and_head(repository: Path) -> None:
    head = _git(repository, "rev-parse", "HEAD").strip()

    found = resolve_repository(str(repository / "src"))

    assert found is not None
    assert Path(found.root).resolve() == repository.resolve()
    assert (found.remote, found.branch, found.head) == ("github.com/acme/payments", "feat/refunds", head)


def test_a_fresh_repository_without_commits_still_gives_its_branch(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q", "-b", "main")

    found = resolve_repository(str(tmp_path))

    assert found is not None
    assert (found.branch, found.head, found.remote) == ("main", None, None)


def test_a_detached_head_has_no_branch(repository: Path) -> None:
    _git(repository, "checkout", "-q", "--detach")

    found = resolve_repository(str(repository))

    assert found is not None
    assert found.branch is None
    assert found.head is not None


def test_outside_a_repository_there_is_no_repository(tmp_path: Path) -> None:
    assert resolve_repository(str(tmp_path / "missing")) is None
    assert resolve_repository(str(tmp_path)) is None


def test_ignored_paths_are_the_ones_git_ignores(repository: Path) -> None:
    """AC-39: Ignored paths are never sent."""
    keys = ["src/a.py", "build/out.js", "debug.log", "src/new file.py"]

    assert ignored_paths(str(repository), keys) == {"build/out.js", "debug.log"}
    assert ignored_paths(str(repository), []) == set()


def test_the_same_three_lines_hash_alike_in_a_crlf_checkout_and_an_lf_one(tmp_path: Path) -> None:
    """AC-175: Ana's Windows checkout has core.autocrlf=true and Ben's Linux checkout does not; both agents write the
    same three lines to README.md, each in its checkout's line endings. The hashes both post-tool records carry are
    the same, and equal to git hash-object README.md in Ben's checkout."""
    checkouts = {}
    for person, autocrlf, ending in (("ana", "true", b"\r\n"), ("ben", "false", b"\n")):
        root = tmp_path / person / "payments"
        root.mkdir(parents=True)
        _git(root, "init", "-q")
        _git(root, "config", "core.autocrlf", autocrlf)
        (root / "README.md").write_bytes(ending.join([b"# Payments", b"Refunds per currency.", b"Owner: Ana"]) + ending)
        checkouts[person] = root

    ana = blob_hashes(str(checkouts["ana"]), ["README.md"])
    ben = blob_hashes(str(checkouts["ben"]), ["README.md"])

    assert ana == ben == {"README.md": _git(checkouts["ben"], "hash-object", "README.md").strip()}


def test_blob_hashes_match_what_git_stores_and_skip_missing_files(repository: Path) -> None:
    """AC-175 (in part: one machine only): The same content has the same hash on every platform."""
    (repository / "src" / "b.txt").write_bytes(b"one\r\ntwo\r\n")
    _git(repository, "config", "core.autocrlf", "true")
    expected = _git(repository, "hash-object", "--path=src/b.txt", "src/b.txt").strip()

    hashes = blob_hashes(str(repository), ["src/b.txt", "src/gone.py"])

    assert hashes == {"src/b.txt": expected}
    assert expected != _git(repository, "hash-object", "--no-filters", "src/b.txt").strip()
