"""A member deactivated again after a restore with no successor publishes ``MemberDeactivatedWithoutHandoff`` instead of
``MemberDeactivated`` (ADR 0037): every listener that acts on a deactivation acts on both, at the same phase, or a
former member keeps their step approval requests, live streams and standing asks. Only the handoff of the member's
work needs the successor: with none, it stays with them until an admin hands it over."""

import importlib
import inspect
import pkgutil
import typing
import uuid
from collections.abc import Iterator

import baton_server
from baton_server.identity.domain.events import MemberDeactivated, MemberDeactivatedWithoutHandoff
from baton_server.inbox.application.api import InboxApi

HANDS_OVER = {"baton_server.handoffs.application.api.HandoffsApi"}
"""Listeners whose work is the handoff to the successor, which a deactivation without one does not make."""
SKIPPED = ("baton_server.main", "baton_server.migrations")


def listeners() -> Iterator[tuple[str, type, type, object]]:
    """Each event listener method of the server's classes: its class's name, the class, the event type, the phase."""
    for module_info in pkgutil.walk_packages(baton_server.__path__, "baton_server."):
        if module_info.name.startswith(SKIPPED):
            continue
        module = importlib.import_module(module_info.name)
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if cls.__module__ != module.__name__:
                continue
            for _, method in inspect.getmembers(cls, inspect.isfunction):
                if not getattr(method, "__pyfly_app_event_listener__", False):
                    continue
                hints = typing.get_type_hints(method)
                event = next((hint for name, hint in hints.items() if name != "return"), None)
                if isinstance(event, type):
                    yield (
                        f"{cls.__module__}.{cls.__qualname__}",
                        cls,
                        event,
                        getattr(method, "__pyfly_event_phase__", None),
                    )


def test_every_listener_of_a_deactivation_also_listens_to_one_without_a_successor_at_the_same_phase() -> None:
    found = list(listeners())
    with_successor = {(name, phase) for name, _, event, phase in found if event is MemberDeactivated}
    without = {(name, phase) for name, _, event, phase in found if event is MemberDeactivatedWithoutHandoff}

    assert {name for name, _ in with_successor} >= {
        "baton_server.inbox.application.api.InboxApi",
        "baton_server.inbox.application.placeholder_asks.PlaceholderAsks",
        "baton_server.integration.live.components.LiveFanOut",
        "baton_server.knowledge.application.asks.LessonAsks",
        *HANDS_OVER,
    }, "the scan found the listeners it must check"
    assert {item for item in with_successor if item[0] not in HANDS_OVER} <= without


class Steps:
    def __init__(self) -> None:
        self.left: list[tuple[object, object]] = []

    async def member_left(self, org_id: object, member_id: object) -> int:
        self.left.append((org_id, member_id))
        return 1


async def test_the_inbox_withdraws_a_former_members_step_approvals_with_a_successor_or_without() -> None:
    org, member = uuid.uuid4(), uuid.uuid4()
    steps = Steps()
    inbox = InboxApi(None, steps, None, None)  # pyright: ignore[reportArgumentType] - only the steps are used

    await inbox.on_member_deactivated(MemberDeactivated(org, member, uuid.uuid4(), uuid.uuid4()))
    await inbox.on_member_deactivated_without_handoff(MemberDeactivatedWithoutHandoff(org, member))

    assert steps.left == [(org, member), (org, member)]
