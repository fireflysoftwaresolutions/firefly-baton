"""What coordination reads of the portfolio: the claims map maps a project's only source by default, never "the
first repository" of a project with several sources (AGENTS.md: never code first)."""

import uuid
from collections.abc import Sequence
from types import SimpleNamespace
from typing import cast

import pytest

from baton_server.coordination.application.directory import PortfolioProjects
from baton_server.coordination.domain.policy import Enforcement
from baton_server.portfolio.application.api import PortfolioApi, SourceBinding

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000b1")
REPORT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000c1")
ENGINE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000c2")


class Portfolio:
    def __init__(self, only: uuid.UUID | None, repositories: list[uuid.UUID]) -> None:
        self.only = only
        self.repositories = repositories

    async def single_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        return self.only

    async def git_sources(self, org_id: uuid.UUID, project_id: uuid.UUID) -> list[uuid.UUID]:
        return self.repositories


@pytest.mark.parametrize(
    ("only", "repositories", "expected"),
    [(REPORT, [], REPORT), (ENGINE, [ENGINE], ENGINE), (None, [ENGINE], None), (None, [], None)],
    ids=["one document library", "one repository", "a library and a repository", "no source"],
)
async def test_a_project_defaults_to_its_only_source_and_to_none_with_several(
    only: uuid.UUID | None, repositories: list[uuid.UUID], expected: uuid.UUID | None
) -> None:
    projects = PortfolioProjects(cast("PortfolioApi", Portfolio(only, repositories)))
    assert await projects.default_source(ORG, PROJECT) == expected


class PrefixBound:
    """A repository bound by path prefix to two projects; one enforces claims."""

    def __init__(self) -> None:
        self.policy_reads: list[uuid.UUID] = []

    async def projects_of_paths(self, org_id: uuid.UUID, source_id: uuid.UUID, paths: Sequence[str]):
        bound = {"services/pay/a.py": PROJECT, "services/pay/b.py": PROJECT, "docs/q4.md": REPORT}
        return {path: SourceBinding(bound[path], "git", archived=False) for path in paths if path in bound}

    async def effective_policy(self, org_id: uuid.UUID, project_id: uuid.UUID) -> SimpleNamespace:
        self.policy_reads.append(project_id)
        values = {"enforcement": "enforce"} if project_id == PROJECT else {}
        return SimpleNamespace(values=values, project_version=1, defaults_version=1)


async def test_each_path_takes_its_own_projects_policy_read_once_per_project() -> None:
    portfolio = PrefixBound()
    projects = PortfolioProjects(cast("PortfolioApi", portfolio))

    found = await projects.projects_of_paths(
        ORG, ENGINE, ["README.md", "services/pay/a.py", "docs/q4.md", "services/pay/b.py"]
    )

    assert {path: (project.project_id, project.policy.enforcement) for path, project in found.items()} == {
        "services/pay/a.py": (PROJECT, Enforcement.ENFORCE),
        "services/pay/b.py": (PROJECT, Enforcement.ENFORCE),
        "docs/q4.md": (REPORT, Enforcement.ADVISE),
    }
    assert sorted(portfolio.policy_reads) == sorted([PROJECT, REPORT])
