"""The hand-built handoff repository under ``fixtures/handoff`` reproduces each format devkit writes, with the odd
cases a real repository holds (a changelog heading inside fenced code, a reason over two lines, devkit's own lock
expiry entries, a hand-written entry, raw plans, agents' lessons, a held audit day, an edited audit record). Its
people, projects and text are invented. Tests copy it into a folder whose path holds a dot, as the real
``~/Development/.handoff`` does, before they change or commit anything."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "handoff"


@pytest.fixture
def handoff(tmp_path: Path) -> Path:
    """A copy of the fixture repository at ``<tmp>/.handoff``."""
    target = tmp_path / ".handoff"
    shutil.copytree(FIXTURE, target)
    return target


def git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout


@pytest.fixture
def run_git() -> Callable[..., str]:
    return git


@pytest.fixture
def committed(handoff: Path) -> Path:
    """The copy as a git repository with one commit."""
    git(handoff, "init", "-q", "-b", "main")
    git(handoff, "add", "-A")
    git(handoff, "commit", "-q", "-m", "handoff")
    return handoff
