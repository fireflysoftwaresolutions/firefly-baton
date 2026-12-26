"""Projects' documents and research corpora (contracts/mcp.md: ``baton_delivery_policy``, ``baton_corpus_add``).

``baton_delivery_policy`` sends ``getDeliveryPolicy`` for the project an id or a key names: how its work is delivered
(a report's review and publication, a dataset's release, a code project's versioning and test gate, R30).
``baton_corpus_add`` sends ``addCorpusEntry``: a source of a research corpus (a URI, or a document version recorded as
a result) with its title and the time it was retrieved; the corpus gets a new version and earlier versions keep
their entries (R42.4). baton never fetches the source (D87, D113).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pyfly.container import component

from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import Lines, name, quoted
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.integration.mcp.tools.projects import required_project
from baton_server.integration.mcp.tools.support import model, present
from baton_server.portfolio.adapters.web.models import CorpusEntryCreate
from baton_server.portfolio.application.commands import AddCorpusEntry, GetDeliveryPolicy
from baton_server.shared.web.commands import Answer
from baton_server.shared.web.representation import body_id

DOCUMENT_LINES = 40


def policy_text(policy: Mapping[str, Any], budget: int) -> str:
    document = policy.get("document")
    lines = Lines(budget).add(
        f"Delivery policy version {name(policy.get('version'))} (sha256 {name(policy.get('sha256'), 64)})"
        + (", imported." if policy.get("imported") else ".")
    )
    if policy.get("reason"):
        lines.add(f"Last change: {quoted(policy['reason'], 300)}")
    if isinstance(document, Mapping):
        for key, value in list(document.items())[:DOCUMENT_LINES]:
            lines.add(f"- {name(key, 60)}: {name(value, 200)}")
    return lines.text()


def corpus_text(entry: Mapping[str, Any]) -> str:
    where = entry.get("uri") or entry.get("result")
    return (
        Lines(1200)
        .add(
            f"Added {name(entry.get('title'), 300)} ({name(where, 300)}, retrieved "
            f"{name(entry.get('retrieved_at'), 40)}) to the corpus as {name(entry.get('id'))} in version "
            f"{name(entry.get('added_in_version'))}."
        )
        .text()
    )


@component
class PortfolioTools(ToolSet):
    def __init__(self, kit: ToolKit) -> None:
        self._kit = kit

    def tools(self) -> Mapping[str, ToolFunction]:
        return {"baton_delivery_policy": self.delivery_policy, "baton_corpus_add": self.add_to_corpus}

    async def delivery_policy(self, call: ToolCall) -> ToolAnswer:
        project = await required_project(self._kit, call)
        policy = await self._kit.ask(GetDeliveryPolicy(call.principal, project_id=project))
        return ToolAnswer(policy, policy_text(policy, call.spec.text_budget), position_meta())

    async def add_to_corpus(self, call: ToolCall) -> ToolAnswer:
        await self._kit.session(call)
        body = model(
            CorpusEntryCreate, present({key: call.get(key) for key in ("title", "retrieved_at", "uri", "result")})
        )
        command = AddCorpusEntry(
            call.principal,
            call.required_id("source", "src"),
            body.title,
            body.retrieved_at,
            uri=body.uri,
            result_id=body_id(body.result, "res", "/result"),
        )
        entry = await self._kit.send(call, command, lambda answer: Answer(answer, 201))
        return ToolAnswer(entry, corpus_text(entry), position_meta())
