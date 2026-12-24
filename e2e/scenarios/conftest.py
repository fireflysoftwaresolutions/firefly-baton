"""Each scenario of the shared demo world reads only its own part of the journal (e2e/harness/journal.py,
``ScenarioStart``): two scenarios once took an earlier scenario's entry for their own, by order."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from e2e.scenarios.steps import SCENARIO_START, scenario_start


@pytest.fixture(autouse=True)
def own_journal(request: pytest.FixtureRequest) -> Iterator[None]:
    if "acme" not in request.fixturenames:  # a scenario without the shared world reads no shared journal
        yield
        return
    acme = request.getfixturevalue("acme")
    token = SCENARIO_START.set(scenario_start(acme.admin.api))
    try:
        yield
    finally:
        SCENARIO_START.reset(token)
