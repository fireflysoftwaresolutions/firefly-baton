"""Readiness turns out of service once the context starts closing (R52.2)."""

from pyfly.context import ApplicationContext, ContextClosedEvent
from pyfly.core import Config

from baton_server.shared.web.health import ShutdownReadiness


async def test_readiness_is_up_until_the_context_closes() -> None:
    """AC-510 (in part: no two replicas): Readiness fails while PostgreSQL is unreachable."""
    context = ApplicationContext(Config({"pyfly": {"data": {"enabled": False}}}))
    context.register_bean(ShutdownReadiness)
    await context.start()
    readiness = context.get_bean(ShutdownReadiness)
    assert (await readiness.health()).status == "UP"
    await context.stop()
    assert (await readiness.health()).status == "OUT_OF_SERVICE"


async def test_a_closed_event_alone_turns_it_out_of_service() -> None:
    readiness = ShutdownReadiness()
    await readiness.closing(ContextClosedEvent())
    assert (await readiness.health()).status == "OUT_OF_SERVICE"
