from __future__ import annotations

import json
from typing import Any

import pytest

from tools.check_pyfly_source import REPOSITORY, declared_tag, installed_problems, locked_commit

COMMIT = "24b1cfe82a534c49ee03bd3a03396c5557f0d5eb"
SERVER = {"tool": {"uv": {"sources": {"pyfly": {"git": REPOSITORY, "tag": "v26.11.08"}}}}}


def _lock(source: dict[str, Any]) -> dict[str, Any]:
    return {
        "package": [
            {"name": "pydantic", "version": "2.14.1"},
            {"name": "pyfly", "version": "26.11.8", "source": source},
        ]
    }


class _Distribution:
    version = "26.11.8"

    def __init__(self, direct_url: str | None) -> None:
        self._direct_url = direct_url

    def read_text(self, filename: str) -> str | None:
        return self._direct_url if filename == "direct_url.json" else None


def test_the_git_tag_in_the_declaration_and_the_lock_passes() -> None:
    tag, declaration_problems = declared_tag(SERVER)
    commit, lock_problems = locked_commit(_lock({"git": f"{REPOSITORY}?tag=v26.11.08#{COMMIT}"}), tag)

    assert (tag, commit, declaration_problems, lock_problems) == ("v26.11.08", COMMIT, [], [])


@pytest.mark.parametrize(
    "source",
    [
        pytest.param({"git": REPOSITORY, "branch": "main"}, id="a branch instead of a tag"),
        pytest.param({"git": "https://github.com/someone/pyfly.git", "tag": "v26.11.08"}, id="another repository"),
        pytest.param({"index": "pypi"}, id="an index"),
    ],
)
def test_a_declaration_that_is_not_the_pinned_git_tag_fails(source: dict[str, str]) -> None:
    tag, problems = declared_tag({"tool": {"uv": {"sources": {"pyfly": source}}}})

    assert tag is None
    assert len(problems) == 1


def test_a_missing_declaration_fails() -> None:
    assert declared_tag({"project": {"name": "firefly-baton-server"}})[1]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param({"registry": "https://pypi.org/simple"}, id="pypi"),
        pytest.param({"git": f"https://github.com/someone/pyfly.git?tag=v26.11.08#{COMMIT}"}, id="a fork"),
        pytest.param({"git": f"{REPOSITORY}?tag=v26.10.01#{COMMIT}"}, id="another tag"),
        pytest.param({"git": f"{REPOSITORY}?tag=v26.11.08"}, id="no commit"),
    ],
)
def test_a_lock_that_resolves_pyfly_elsewhere_fails(source: dict[str, str]) -> None:
    commit, problems = locked_commit(_lock(source), "v26.11.08")

    assert commit is None
    assert problems


def test_a_lock_without_pyfly_fails() -> None:
    assert locked_commit({"package": [{"name": "pydantic"}]}, "v26.11.08")[1]


def _direct_url(commit: str) -> str:
    vcs_info = {"vcs": "git", "commit_id": commit, "requested_revision": "v26.11.08"}
    return json.dumps({"url": REPOSITORY, "vcs_info": vcs_info})


def test_an_installed_pyfly_from_the_locked_commit_passes() -> None:
    assert installed_problems(_Distribution(_direct_url(COMMIT)), "v26.11.08", COMMIT) == []


@pytest.mark.parametrize(
    "direct_url",
    [
        pytest.param(None, id="installed from an index"),
        pytest.param(_direct_url("0" * 40), id="another commit"),
    ],
)
def test_an_installed_pyfly_that_differs_from_the_lock_fails(direct_url: str | None) -> None:
    assert installed_problems(_Distribution(direct_url), "v26.11.08", COMMIT)


def test_a_missing_installation_fails() -> None:
    assert installed_problems(None, "v26.11.08", COMMIT)
