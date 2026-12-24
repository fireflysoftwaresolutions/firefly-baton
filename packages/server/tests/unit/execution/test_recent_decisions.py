"""The decisions a session's briefing lists (R29.5): execution answers the project's decisions taken since the moment
the briefing asks from, newest first, and none taken before it."""

import datetime as dt

from baton_protocol.ids import encode
from baton_server.execution.domain.work import RunMode
from packages.server.tests.unit.execution.world import ANA, PROJECT, World, console_principal


async def take(world: World, question: str, at: dt.datetime) -> str:
    """A decision of Payments taken at ``at``: auto mode takes its recommendation at once."""
    world.clock.current = at
    decision = await world.runs.open_decision(
        console_principal(ANA),
        question=question,
        options=[("A", "Round half up"), ("B", "Round half even")],
        recommended="A",
        mode=RunMode.AUTO,
        run_id=None,
        project_id=PROJECT.project_id,
        addressee_member_id=ANA,
    )
    return encode("dec", decision.id)


async def test_the_decisions_taken_in_the_seven_days_before_a_session_starts_are_listed_and_older_ones_not() -> None:
    """AC-500: Payments' decision D-3 changed on Dec 18 and D-4 on Dec 10; when Ana's session starts in Payments on
    Dec 24 at 09:00, the briefing lists D-3 and not D-4. The briefing asks from seven days before the start
    (test_briefing_decisions.py); this is what execution answers it."""
    world = World()
    d4 = await take(world, "Which fee table for Germany?", dt.datetime(2026, 12, 10, 15, 0, tzinfo=dt.UTC))
    d3 = await take(world, "Which rounding for refunds?", dt.datetime(2026, 12, 18, 11, 0, tzinfo=dt.UTC))
    world.clock.current = start = dt.datetime(2026, 12, 24, 9, 0, tzinfo=dt.UTC)

    found, total = await world.api.recent_decisions(
        console_principal(ANA), PROJECT.project_id, start - dt.timedelta(days=7), 10
    )

    assert ([decision["id"] for decision in found], total) == ([d3], 1)
    assert d4 not in str(found)
    on_the_edge, _ = await world.api.recent_decisions(
        console_principal(ANA), PROJECT.project_id, dt.datetime(2026, 12, 18, 11, 0, tzinfo=dt.UTC), 10
    )
    assert [decision["id"] for decision in on_the_edge] == [d3]  # taken at the very moment asked from
