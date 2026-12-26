"""Test repositories keep git's global configuration on the simulated machine, and run config-defined hooks."""

from __future__ import annotations

import secrets
import shlex
import sys
from pathlib import Path

import pytest

from e2e.harness.cli import ClientMachine
from e2e.harness.gitrepo import GitRepository


@pytest.fixture
def repository(tmp_path: Path) -> GitRepository:
    machine = ClientMachine(tmp_path / "machine", "http://127.0.0.1:9", device_token=f"btn_dev_{secrets.token_hex(8)}")
    return GitRepository.create(tmp_path / "payments", machine, files={"src/api/users.py": "x = 0\n"})


def guard(repository: GitRepository, *, message: str) -> None:
    """A config-defined pre-commit hook (git 2.54+) that refuses every commit, as baton's does under a foreign claim."""
    program = f"import sys; sys.stderr.write({message!r}); sys.exit(1)"
    repository.git("config", "hook.e2e-guard.command", f"{shlex.quote(sys.executable)} -c {shlex.quote(program)}")
    repository.git("config", "hook.e2e-guard.event", "pre-commit")


def test_global_configuration_lands_on_the_machine_not_the_developer(repository: GitRepository) -> None:
    developer = Path.home() / ".gitconfig"
    before = developer.read_text(encoding="utf-8") if developer.exists() else None
    repository.git("config", "--global", "e2e.marker", "set-by-the-suite")
    after = developer.read_text(encoding="utf-8") if developer.exists() else None
    assert "set-by-the-suite" in repository.machine.git_config.read_text(encoding="utf-8")
    assert before == after


def test_a_failing_config_hook_stops_the_commit_with_its_message(repository: GitRepository) -> None:
    guard(repository, message="baton: src/api/users.py is held by Ana")
    head = repository.head()
    repository.write("src/api/users.py", "x = 1\n")
    repository.stage("src/api/users.py")
    result = repository.commit("fix: refund rounding")
    assert (result.returncode != 0, "held by Ana" in result.stderr_text, repository.head()) == (True, True, head)


def test_no_verify_skips_the_hook_as_git_allows(repository: GitRepository) -> None:
    guard(repository, message="refused")
    repository.write("src/api/users.py", "x = 2\n")
    repository.stage("src/api/users.py")
    first = repository.head()
    assert repository.commit("fix: bypass", no_verify=True).returncode == 0
    assert repository.parents() == [first]


def test_the_repository_has_the_projects_remote_and_its_authors_identity(repository: GitRepository) -> None:
    remote = repository.git("remote", "get-url", "origin").stdout_text.strip()
    author = repository.git("log", "-1", "--format=%an <%ae>").stdout_text.strip()
    assert (remote, author) == ("https://github.com/acme/payments.git", "Ana <ana@example.org>")


def test_reads_the_config_defined_hooks(repository: GitRepository) -> None:
    guard(repository, message="refused")
    assert repository.hook_configuration()["hook.e2e-guard.event"] == "pre-commit"
