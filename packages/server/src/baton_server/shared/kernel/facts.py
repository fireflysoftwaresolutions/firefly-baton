"""In-process facts between contexts (overview, "Context map": domain events dispatched inside the transaction).

A context publishes a fact (a frozen dataclass from its ``domain/events.py``); the handlers other contexts
subscribed run at once, in the publishing transaction, so every reaction commits or rolls back with its cause.
One ``FactBus`` is built by the composition root (``app.py``), which also subscribes the handlers.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any

type FactHandler = Callable[[Any], Awaitable[None]]


class FactBus:
    def __init__(self) -> None:
        self._handlers: defaultdict[type, list[FactHandler]] = defaultdict(list)

    def subscribe(self, fact_type: type, handler: FactHandler) -> None:
        self._handlers[fact_type].append(handler)

    async def publish(self, fact: object) -> None:
        """Run every handler of the fact's type, in subscription order; an error rolls the transaction back."""
        for handler in list(self._handlers.get(type(fact), ())):
            await handler(fact)

    def handlers(self, fact_type: type) -> int:
        return len(self._handlers.get(fact_type, ()))
