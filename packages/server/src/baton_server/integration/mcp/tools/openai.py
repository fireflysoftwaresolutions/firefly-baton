"""OpenAI's ``search`` and ``fetch`` shapes, for ChatGPT deep research and Claude Research (contracts/mcp.md, R46.3).

``search`` takes ``query`` and answers ``results`` of ``id``, ``title`` and ``url``: the records the caller may read
that match (the work context's ``search``). ``fetch`` takes one of those ids and answers ``id``, ``title``, ``text``,
``url`` and ``metadata``, reading the record through its own query (``getResult``, ``getItem``, ``getPlan``,
``getDecision``). Both serve the work as it is now. Every text a person or agent wrote is framed in ``text``; titles
pass through ``sanitize_inline()``. ``url`` opens the record in the console of this deployment.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, cast

from pyfly.container import component

from baton_protocol.ids import InvalidTypeIdError, decode
from baton_server.configuration import BatonProperties
from baton_server.execution.application.commands import GetDecision
from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import Lines, name, quoted
from baton_server.integration.mcp.tools.inbox import decision_text
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.integration.mcp.tools.ledger import result_text
from baton_server.ledger.application.commands import GetResult
from baton_server.shared.kernel.errors import NotFound
from baton_server.work.application.commands import GetItem, GetPlan, Search

ITEM = re.compile(r"^[A-Z]{1,3}-[0-9a-z]{11,13}$")
PLAN = re.compile(r"^P-[0-9a-z]{11,13}$")
SEARCH_LIMIT = 20


class ConsoleLinks:
    """Where a record opens in the console (docs/design/console.md, "Navigation")."""

    def __init__(self, public_url: str) -> None:
        self._origin = public_url.rstrip("/")

    def of(self, ref: str) -> str:
        if PLAN.match(ref):
            return f"{self._origin}/plans/{ref}"
        if ITEM.match(ref):
            return f"{self._origin}/items/{ref}"
        if ref.startswith("dec_"):
            return f"{self._origin}/inbox"
        return f"{self._origin}/history?from={ref}"  # History opens the result's trace (the console's ?from=)


def item_body_text(item: Mapping[str, Any], budget: int) -> str:
    lines = Lines(budget).add(
        f"{name(item.get('type'))} {name(item.get('id'))}: {name(item.get('title'), 200)} "
        f"({name(item.get('state'))}, {name(item.get('bucket'))}, {name(item.get('priority'))})."
    )
    description = cast("Mapping[str, Any]", item.get("description") or {})
    for section, text in description.items():
        if text:
            lines.add(f"{name(section)}: {quoted(text, 1500)}")
    for criterion in cast("list[Mapping[str, Any]]", item.get("criteria") or []):
        mark = "x" if criterion.get("checked") else " "
        lines.add(f"[{mark}] {quoted(criterion.get('text'), 300)}")
    return lines.text()


def plan_body_text(plan: Mapping[str, Any], budget: int) -> str:
    lines = Lines(budget).add(
        f"Plan {name(plan.get('id'))}: {name(plan.get('title'), 200)} ({name(plan.get('kind'))}, "
        f"{name(plan.get('state'))}, version {name(plan.get('version'))})."
    )
    if plan.get("body"):
        lines.add(quoted(plan["body"], max(100, budget - 300)))
    return lines.text()


@component
class OpenAiTools(ToolSet):
    def __init__(self, kit: ToolKit, properties: BatonProperties) -> None:
        self._kit = kit
        self._links = ConsoleLinks(properties.public_url)

    def tools(self) -> Mapping[str, ToolFunction]:
        return {"search": self.search, "fetch": self.fetch}

    async def search(self, call: ToolCall) -> ToolAnswer:
        page = await self._kit.ask(
            Search(call.principal, str(call.get("query")), kinds=None, project_id=None, limit=SEARCH_LIMIT, cursor=None)
        )
        hits = cast("list[Mapping[str, Any]]", page.get("items") or [])
        results = [
            {
                "id": str(hit["ref"]),
                "title": name(hit.get("title") or hit["ref"], 200),
                "url": self._links.of(str(hit["ref"])),
            }
            for hit in hits
        ]
        lines = Lines(call.spec.text_budget).add(f"{len(results)} records match." if results else "Nothing matches.")
        lines.extend(f"- {name(result['id'])}: {result['title']}" for result in results)
        lines.add("Call fetch with an id to read the record.")
        return ToolAnswer({"results": results}, lines.text(), position_meta())

    async def fetch(self, call: ToolCall) -> ToolAnswer:
        ref = str(call.get("id"))
        budget = call.spec.text_budget
        record: Mapping[str, Any]
        if ref.startswith("res_"):
            record = await self._kit.ask(GetResult(call.principal, self._decoded(ref, "res")))
            title, text = f"{name(record.get('kind'))} {name(record.get('natural_key'), 200)}", result_text(record)
        elif ref.startswith("dec_"):
            record = await self._kit.ask(GetDecision(call.principal, self._decoded(ref, "dec")))
            title, text = f"Decision {name(ref)}", decision_text(record)
        elif PLAN.match(ref):
            record = await self._kit.ask(GetPlan(call.principal, ref, None))
            title, text = name(record.get("title"), 200), plan_body_text(record, budget)
        elif ITEM.match(ref):
            record = await self._kit.ask(GetItem(call.principal, ref))
            title, text = name(record.get("title"), 200), item_body_text(record, budget)
        else:
            raise NotFound("record")
        metadata = {key: record[key] for key in ("state", "kind", "type", "version", "project") if key in record}
        body = {"id": ref, "title": title, "text": text, "url": self._links.of(ref), "metadata": metadata}
        return ToolAnswer(body, text, position_meta())

    @staticmethod
    def _decoded(ref: str, prefix: str) -> Any:
        try:
            return decode(ref, prefix)
        except InvalidTypeIdError:
            raise NotFound("record") from None
