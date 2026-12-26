"""In-process facts between contexts (overview, "Context map": domain events dispatched inside the transaction).

A context publishes a fact (a frozen dataclass from its ``domain/events.py``) through ``FactPublisher``; the
listeners other contexts declared run at once, in the publishing transaction, so every reaction commits or rolls
back with its cause. In the server the port is pyfly's ``ApplicationEventPublisher`` (the composition root,
``app.py``, exposes it as a ``FactPublisher`` bean) and the listeners are ``@app_event_listener`` methods without a
phase, which pyfly runs inline. ``FactBus`` is the same contract in memory, for unit tests.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, runtime_checkable

type FactHandler = Callable[[Any], Awaitable[None]]


@runtime_checkable
class FactPublisher(Protocol):
    async def publish(self, event: object) -> None:
        """Run every listener of the fact's type now; an error rolls the transaction back."""
        ...


class FactBus(FactPublisher):
    def __init__(self) -> None:
        self._handlers: defaultdict[type, list[FactHandler]] = defaultdict(list)

    def subscribe(self, fact_type: type, handler: FactHandler) -> None:
        self._handlers[fact_type].append(handler)

    async def publish(self, event: object) -> None:
        """Run every handler of the fact's type, in subscription order; an error rolls the transaction back."""
        for handler in list(self._handlers.get(type(event), ())):
            await handler(event)

    def handlers(self, fact_type: type) -> int:
        return len(self._handlers.get(fact_type, ()))
