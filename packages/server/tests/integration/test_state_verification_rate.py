"""``verifyState``'s rate limit on PostgreSQL 17 (ADR 0035, "Threats": repeated full folds): the same verification
(the same families and project) runs at most once a minute in an organization, and a repeat inside that minute
answers 429 ``rate-limited`` with the seconds left; another family or a project of it is not refused, so a walk past
its budget can be narrowed at once. A walk counts from its start, so a repeat of one that ran past its budget is
refused too. The verifier's monotonic clock is a fixed one here: the test moves it instead of waiting."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_protocol.problems import ProblemType
from baton_server.journal.application.commands import VerifyState
from baton_server.journal.application.handlers import VerifyStateHandler
from baton_server.journal.application.state_verification import OverBudget, StateVerifier
from baton_server.shared.kernel.errors import RateLimited
from packages.server.tests.integration.test_state_verification import (
    REPOSITORIES,
    auditor,
    head,
    settings,
    verifier,
    worked,
)
from packages.server.tests.integration.units import in_unit, slice_of


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, pool_size=6) as started:
        yield started


class Monotonic:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def limited(org: Any) -> tuple[StateVerifier, Monotonic]:
    one = verifier(org)
    clock = Monotonic()
    one.monotonic = clock
    return one, clock


async def run(org: Any, one: StateVerifier, **filters: Any) -> Any:
    command = VerifyState(auditor(org), **filters)
    return await in_unit(settings(org), lambda: VerifyStateHandler(one).do_handle(command), journal=False)


async def test_a_repeat_inside_the_minute_answers_429_with_the_seconds_left_and_records_nothing(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    await worked(baton, organization)
    one, clock = limited(organization)
    first = await run(organization, one, families=("claims",))
    clock.now += 15
    before = await head(baton, organization)

    with pytest.raises(RateLimited) as refused:
        await run(organization, one, families=("claims",))

    assert first["agree"] is True
    assert refused.value.slug is ProblemType.RATE_LIMITED
    assert refused.value.retry_after_seconds == 45
    assert await head(baton, organization) == before  # the refused one journaled nothing


async def test_another_family_or_a_project_is_not_a_repeat_and_the_same_one_runs_after_the_minute(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    await worked(baton, organization)
    one, clock = limited(organization)
    await run(organization, one, families=("claims",))

    narrowed = await run(organization, one, families=("claims",), project_id=organization.project_id)
    other = await run(organization, one, families=("runs",))
    clock.now += 60
    again = await run(organization, one, families=("claims",))

    assert [narrowed["agree"], other["agree"], again["agree"]] == [True, True, True]


async def test_a_walk_past_its_budget_counts_so_its_repeat_is_refused_but_a_narrower_one_runs(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    await worked(baton, organization)
    one, clock = limited(organization)
    one.budget_seconds = -1.0  # every walk is past its budget at its first page
    with pytest.raises(OverBudget):
        await run(organization, one)
    clock.now += 1

    with pytest.raises(RateLimited) as refused:
        await run(organization, one)
    one.budget_seconds = 20.0
    narrowed = await run(organization, one, families=("claims",))

    assert refused.value.retry_after_seconds == 59
    assert narrowed["agree"] is True
