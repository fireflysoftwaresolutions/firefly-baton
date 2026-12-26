"""The schema registry and playbooks (contracts/mcp.md: ``baton_schema``, ``baton_playbooks``).

``baton_schema`` sends ``getSchemaVersion`` for a named version, else ``listSchemas``: the versions of one named
definition, or without a name the newest version of each definition of the kind (an item type's template for a
market research question, a playbook for a literature review or a data analysis, a result, check or evidence kind).
``baton_playbooks`` sends ``listPlaybooks``: the playbooks the caller may start, newest version of each, with their
item type and the capabilities their steps need (R45.2, R48.3). Registry documents are baton's or the
organization's definitions; their titles and descriptions reach the model through ``sanitize_inline()``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from pyfly.container import component

from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import Lines, name
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.integration.mcp.tools.projects import project_id
from baton_server.registry.application.commands import GetSchemaVersion, ListPlaybooks, ListSchemas
from baton_server.registry.domain.refs import Namespace, SchemaFamily, SchemaKind
from baton_server.shared.kernel.errors import ValidationFailed

DEFAULT_NAMESPACE = Namespace.BATON


def _more(lines: Lines, page: Mapping[str, Any], tool: str) -> None:
    if page.get("next_cursor"):
        lines.add(f"More: call {tool} again with cursor {name(page['next_cursor'], 200)}.")


def schemas_text(page: Mapping[str, Any], budget: int) -> str:
    versions = cast("list[Mapping[str, Any]]", page.get("items") or [])
    lines = Lines(budget).add(f"{len(versions)} definitions." if versions else "No definitions match.")
    for version in versions:
        withdrawn = ", withdrawn" if version.get("withdrawn_at") else ""
        lines.add(f"- {name(version.get('ref'), 200)}: {name(version.get('title'), 200)}{withdrawn}")
    _more(lines, page, "baton_schema")
    return lines.text()


def playbooks_text(page: Mapping[str, Any], budget: int) -> str:
    playbooks = cast("list[Mapping[str, Any]]", page.get("items") or [])
    lines = Lines(budget).add(f"{len(playbooks)} playbooks you may start." if playbooks else "No playbooks match.")
    for playbook in playbooks:
        capabilities = ", ".join(name(value, 40) for value in cast("list[Any]", playbook.get("capabilities") or []))
        lines.add(
            f"- {name(playbook.get('namespace'))}/{name(playbook.get('name'))} version {name(playbook.get('version'))}"
            f": {name(playbook.get('title'), 200)} (for {name(playbook.get('item_type'))}, "
            f"{name(playbook.get('steps'))} steps" + (f"; needs {capabilities})" if capabilities else ")")
        )
    _more(lines, page, "baton_playbooks")
    return lines.text()


@component
class RegistryTools(ToolSet):
    def __init__(self, kit: ToolKit) -> None:
        self._kit = kit

    def tools(self) -> Mapping[str, ToolFunction]:
        return {"baton_schema": self.schema, "baton_playbooks": self.playbooks}

    async def schema(self, call: ToolCall) -> ToolAnswer:
        try:
            kind = SchemaKind(str(call.get("kind")))
        except ValueError:
            raise ValidationFailed("Not a registry kind.", errors=[("/kind", "not a kind")]) from None
        namespace = Namespace(call.text("namespace") or DEFAULT_NAMESPACE.value)
        named, version = call.text("name"), call.get("version")
        if version is not None and named is None:
            raise ValidationFailed("A version belongs to a named definition.", errors=[("/name", "required")])
        if named is not None and version is not None:
            ref = SchemaFamily(namespace, kind, named).at(int(version))
            page: dict[str, Any] = {"items": [await self._kit.ask(GetSchemaVersion(call.principal, ref))]}
            page["next_cursor"] = None
        else:
            query = ListSchemas(
                call.principal,
                cursor=call.text("cursor"),
                kind=kind,
                namespace=namespace,
                name=named,
                latest=named is None,
            )
            page = dict(await self._kit.ask(query))
        return ToolAnswer(page, schemas_text(page, call.spec.text_budget), position_meta())

    async def playbooks(self, call: ToolCall) -> ToolAnswer:
        query = ListPlaybooks(
            call.principal,
            cursor=call.text("cursor"),
            item_type=call.text("item_type"),
            project_id=await project_id(self._kit, call),
        )
        page = await self._kit.ask(query)
        return ToolAnswer(page, playbooks_text(page, call.spec.text_budget), position_meta())
