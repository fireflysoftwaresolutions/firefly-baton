"""The briefing lists the decisions of the last 7 days (R29.5): it asks for the decisions taken since seven days
before the session starts, and shows those it gets back."""

import datetime as dt
import uuid
from typing import Any

import pytest

from packages.server.tests.unit.knowledge.fakes import Listing
from packages.server.tests.unit.knowledge.test_knowledge_services import BEN, BEN_SESSION, Harness, principal


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    return built


async def test_the_briefing_asks_for_the_decisions_of_the_last_seven_days_and_lists_them(harness: Harness) -> None:
    """AC-500: The briefing lists the decisions of the last 7 days; execution's answer is test_recent_decisions.py."""
    asked: list[dt.datetime] = []
    taken = {"D-3": harness.clock.current - dt.timedelta(days=6), "D-4": harness.clock.current - dt.timedelta(days=14)}

    async def recent_decisions(principal: Any, project_id: uuid.UUID, since: dt.datetime, limit: int) -> Listing:
        asked.append(since)
        found = [{"id": key, "question": "Which rounding?"} for key, at in taken.items() if at >= since]
        return Listing(found, len(found))

    harness.sources.recent_decisions = recent_decisions
    briefing = await harness.briefing.compose(principal(BEN, session=BEN_SESSION), BEN_SESSION)
    assert asked == [harness.clock.current - dt.timedelta(days=7)]
    assert "D-3" in str(briefing)
    assert "D-4" not in str(briefing)
