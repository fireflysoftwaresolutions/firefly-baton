"""A conflict answer names the holder's agent in words (R6.1, R46.5): by its label, else by its product name, such as
"Claude Code" (D963), never by its host code, as the hook's answer names it."""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection
from typing import Any

from baton_server.coordination.application.views import ClaimViews
from baton_server.shared.kernel.attribution import Attribution
from packages.server.tests.unit.coordination.fakes import MemoryItems
from packages.server.tests.unit.coordination.test_claim_service import World, principal
from packages.server.tests.unit.coordination.test_handoff_claims import named_spec
from packages.server.tests.web.support import Book, FakeReferences

ANA, BEN = principal("ana"), principal("ben")


class AgentBook(Book):
    """Every session's holder runs one agent on ana-mbp."""

    def __init__(self, references: FakeReferences, host_kind: str, label: str) -> None:
        super().__init__(references)
        self._agent = {"id": None, "host_kind": host_kind, "label": label}

    def attribution(self, attribution: Attribution, at: dt.datetime) -> dict[str, Any]:
        body = super().attribution(attribution, at)
        if attribution.session_id is None:
            return body
        device = {"id": None, "name": "ana-mbp", "kind": "local", "platform": None}
        return {**body, "agent": self._agent, "device": device}


class AgentReferences(FakeReferences):
    def __init__(self, host_kind: str, label: str = "") -> None:
        super().__init__()
        self.host_kind, self.label = host_kind, label
        assert ANA.member_id is not None
        self.person(ANA.member_id, "Ana María López")

    async def book(
        self,
        org_id: object,
        *,
        attributions: Collection[Attribution] = (),
        members: Collection[object] = (),
        agents: Collection[object] = (),
    ) -> Book:
        self.reads += 1
        return AgentBook(self, self.host_kind, self.label)


async def refusal(references: FakeReferences) -> str:
    world = World()
    await world.service.request(ANA, named_spec("environment:staging"))
    denied = await world.service.request(BEN, named_spec("environment:staging"))
    views = ClaimViews(references, world.store, MemoryItems(), world.clock, projects=world.store)
    return (await views.outcome(BEN, denied)).text


async def test_the_refusal_names_an_unlabelled_agent_by_its_product_name() -> None:
    """AC-8 (in part: the agent's name; the scenario proves the rest): the holder's agent reads "Claude Code"."""
    text = await refusal(AgentReferences("claude-code"))

    assert "is held by Ana María López (Claude Code on ana-mbp) since " in text, text


async def test_the_refusal_names_a_labelled_agent_by_its_label() -> None:
    text = await refusal(AgentReferences("codex", label="Fees researcher"))

    assert "is held by Ana María López (Fees researcher on ana-mbp) since " in text, text
