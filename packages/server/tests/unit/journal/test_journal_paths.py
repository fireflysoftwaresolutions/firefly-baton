"""The journal's path filter (journal.domain.paths, AC-48): which path a read matches by overlap, and the keys it
matches under the project's path case; and the binding that reads a project's ``path_case`` from portfolio."""

import uuid
from dataclasses import dataclass
from typing import Any

import pytest

from baton_protocol.paths import InvalidPathError
from baton_server.journal.application.bindings import ReaderScope
from baton_server.journal.domain.paths import PathKeys, filter_path, path_keys

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-bbbbbbbbbbbb")


@pytest.mark.parametrize(
    ("written", "matched"),
    [
        ("src/api/**", "src/api"),
        ("src/api/**/**", "src/api"),
        ("src/api", "src/api"),
        ("src/api/users.py", "src/api/users.py"),
    ],
)
def test_a_folder_followed_by_a_glob_reads_as_the_folder(written: str, matched: str) -> None:
    assert filter_path(written) == matched


@pytest.mark.parametrize("written", ["**", "src/**/users.py", "src/*.py", "src/api*/x.py"])
def test_any_other_glob_is_refused(written: str) -> None:
    with pytest.raises(InvalidPathError) as refused:
        filter_path(written)
    assert refused.value.reason == "glob"


def test_the_keys_follow_the_projects_path_case_and_a_read_naming_no_project_matches_both() -> None:
    assert path_keys("src/Api/Users.py", case_sensitive=True) == PathKeys("src/Api/Users.py")
    assert path_keys("src/Api/Users.py", case_sensitive=False) == PathKeys("src/api/users.py")
    assert path_keys("src/Api/Users.py", case_sensitive=None) == PathKeys("src/api/users.py", "src/Api/Users.py")
    assert path_keys("src/api/users.py", case_sensitive=None) == PathKeys("src/api/users.py")


@dataclass
class Policy:
    values: dict[str, Any]


class Portfolio:
    def __init__(self, values: dict[str, Any]) -> None:
        self.values = values
        self.asked: list[tuple[uuid.UUID, uuid.UUID | None]] = []

    async def effective_policy(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> Policy:
        self.asked.append((org_id, project_id))
        return Policy(self.values)


class Provided:
    def __init__(self, value: Any) -> None:
        self.value = value

    def get(self) -> Any:
        return self.value


@pytest.mark.parametrize(
    ("values", "sensitive"), [({"path_case": "sensitive"}, True), ({"path_case": "insensitive"}, False), ({}, False)]
)
async def test_a_projects_path_case_is_its_effective_policys(values: dict[str, Any], sensitive: bool) -> None:
    portfolio = Portfolio(values)
    scope = ReaderScope(Provided(portfolio), Provided(None))  # type: ignore[arg-type]

    assert await scope.case_sensitive(ORG, PROJECT) is sensitive
    assert portfolio.asked == [(ORG, PROJECT)]
