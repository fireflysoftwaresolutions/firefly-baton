"""A git event finds its source from its repository remote whatever the source's bindings (contracts/hooks.md "Git
hooks", R2.3): a repository split between projects by path prefixes is coordinated, and each path belongs to the
project whose prefix covers it, when the caller may see that project (R1.5, R2.4)."""

import uuid
from typing import cast

import pytest
from pyfly.container import Provider

from baton_server.execution.application.gateways import PortfolioProjects
from baton_server.portfolio.application.api import PortfolioApi
from packages.server.tests.unit.portfolio.test_portfolio_services import ANA, CARL, WEB_TEAM, Harness, principal

REMOTE = "https://github.com/acme/mono"
PATHS = ["services/pay/a.py", "web/b.ts", "README.md"]


class Fixed:
    def __init__(self, value: PortfolioApi) -> None:
        self._value = value

    def get(self) -> PortfolioApi:
        return self._value


@pytest.fixture(name="portfolio")
def portfolio_fixture() -> Harness:
    return Harness()


def gateway(harness: Harness) -> PortfolioProjects:
    return PortfolioProjects(cast("Provider[PortfolioApi]", Fixed(PortfolioApi(harness.service))))


async def monorepo(harness: Harness, *, web_visibility: str = "organization") -> tuple[uuid.UUID, uuid.UUID]:
    """Payments binds services/pay of the monorepo and web binds web; nothing binds it whole."""
    payments = await harness.register("acme/payments")
    web = await harness.register("acme/web", team=WEB_TEAM, by=CARL, visibility=web_visibility)
    await harness.service.bind_source(principal(ANA), payments, url=REMOTE, kind="git", path_prefix="services/pay")
    await harness.service.bind_source(principal(CARL), web, url=REMOTE, kind="git", path_prefix="web")
    return payments, web


async def test_a_repository_split_by_prefixes_gives_each_path_its_covering_project(portfolio: Harness) -> None:
    payments, web = await monorepo(portfolio)

    found = await gateway(portfolio).git_source(principal(ANA), REMOTE, PATHS)

    assert found is not None
    assert found.project_id is None
    assert found.path_projects == {"services/pay/a.py": payments, "web/b.ts": web}


async def test_a_path_in_a_project_the_caller_may_not_see_has_no_project(portfolio: Harness) -> None:
    payments, _ = await monorepo(portfolio, web_visibility="team")

    found = await gateway(portfolio).git_source(principal(ANA), REMOTE, PATHS)

    assert found is not None
    assert found.path_projects == {"services/pay/a.py": payments}


async def test_a_repository_bound_only_to_invisible_projects_is_not_coordinated(portfolio: Harness) -> None:
    web = await portfolio.register("acme/web", team=WEB_TEAM, by=CARL, visibility="team")
    await portfolio.service.bind_source(principal(CARL), web, url=REMOTE, kind="git", path_prefix="web")

    assert await gateway(portfolio).git_source(principal(ANA), REMOTE, PATHS) is None


async def test_a_remote_no_source_has_is_not_coordinated(portfolio: Harness) -> None:
    await monorepo(portfolio)

    assert await gateway(portfolio).git_source(principal(ANA), "https://github.com/ana/diary", PATHS) is None


async def test_a_repository_bound_whole_gives_every_path_its_one_project(portfolio: Harness) -> None:
    payments = await portfolio.register("acme/payments")
    await portfolio.service.bind_source(principal(ANA), payments, url=REMOTE, kind="git")

    found = await gateway(portfolio).git_source(principal(ANA), REMOTE, PATHS)

    assert found is not None
    assert found.project_id == payments
    assert found.path_projects == dict.fromkeys(PATHS, payments)
