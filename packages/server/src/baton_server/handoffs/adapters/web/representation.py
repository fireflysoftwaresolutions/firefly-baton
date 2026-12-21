"""How the handoff operations answer: the ``Handoff`` body the handlers render (``application.bodies``), 201 for a
new handoff, 204 for a dismissal; the gateway stores each answer under its idempotency key."""

from __future__ import annotations

from typing import Any

from baton_server.shared.web.commands import Answer


def handoff_answer(body: dict[str, Any]) -> Answer:
    return Answer(body)


def created_answer(body: dict[str, Any]) -> Answer:
    return Answer(body, 201)


def no_content(_: None) -> Answer:
    return Answer(None, 204)
