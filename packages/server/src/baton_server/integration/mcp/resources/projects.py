"""``baton://projects/{project}/note`` and ``baton://projects/{project}/policy`` (contracts/mcp.md "Resources").

``{project}`` is a ``prj_`` id or a project key, URL-encoded (``acme%2Fmarket-study``). The note is portfolio's
``getNote`` as Markdown: each section a person or agent wrote, framed with its author, then the generated part (open
and Now items, live sessions, active claims, and branches and commits only where the project's work is code). The
policy is ``getProjectPolicy``'s effective document as JSON. Reading either needs the ``read`` scope; a project the
caller may not see, an unknown one, or a missing scope answers the MCP resource-not-found error, exactly alike.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, cast
from urllib.parse import unquote

from mcp.server.caching import CacheHint
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.mcpserver.exceptions import ResourceNotFoundError
from pyfly.container import component
from pyfly.security import SecurityContextHolder

from baton_server.integration.mcp.resources import ResourceReader
from baton_server.integration.mcp.text import Lines, name, quoted
from baton_server.integration.mcp.tools.kit import ToolKit
from baton_server.integration.mcp.tools.projects import project_of
from baton_server.portfolio.application.commands import GetNote, GetProjectPolicy
from baton_server.shared.kernel.errors import Forbidden, NotFound, Unauthorized, ValidationFailed
from baton_server.shared.web.principal import SCOPE_PERMISSION, BatonPermissionEvaluator, optional_principal

PREFIX = "baton://projects/"
NOTE = "/note"
POLICY = "/policy"
MARKDOWN = "text/markdown"
JSON = "application/json"
NOTE_CACHE_HINT = CacheHint(ttl_ms=60_000, scope="private")
POLICY_CACHE_HINT = CacheHint(ttl_ms=300_000, scope="private")
NOTE_LIMIT = 6000
SECTION_QUOTE = 1500


def note_markdown(note: Mapping[str, Any]) -> str:
    lines = Lines(NOTE_LIMIT).add("# Handoff note")
    for section in cast("list[Mapping[str, Any]]", note.get("sections") or []):
        title = section.get("title") or str(section.get("section") or "").replace("_", " ").capitalize()
        lines.add(f"## {name(title, 120)}")
        lines.add(quoted(section.get("text"), SECTION_QUOTE) if section.get("text") else "(empty)")
    generated = cast("Mapping[str, Any]", note.get("generated") or {})
    lines.add("## Now")
    lines.add(
        f"{name(generated.get('open_items', 0))} open items, {name(generated.get('now_items', 0))} in Now, "
        f"{name(generated.get('live_sessions', 0))} live sessions, {name(generated.get('active_claims', 0))} active "
        "claims."
    )
    branches = cast("list[Any]", generated.get("branches") or [])
    if branches:
        lines.add("Branches: " + ", ".join(name(branch, 120) for branch in branches))
    return lines.text()


@component
class ProjectResources(ResourceReader):
    def __init__(self, kit: ToolKit, permissions: BatonPermissionEvaluator) -> None:
        self._kit = kit
        self._permissions = permissions

    def handles(self, uri: str) -> bool:
        return uri.startswith(PREFIX) and (uri.endswith(NOTE) or uri.endswith(POLICY))

    def cache_hint(self, uri: str) -> CacheHint:
        return POLICY_CACHE_HINT if uri.endswith(POLICY) else NOTE_CACHE_HINT

    async def read(self, uri: str) -> Sequence[ReadResourceContents]:
        principal = optional_principal()
        if principal is None:
            raise Unauthorized
        named = uri.removeprefix(PREFIX)
        suffix = NOTE if named.endswith(NOTE) else POLICY
        project = unquote(named.removesuffix(suffix))
        try:
            self._permissions.has_permission(SecurityContextHolder.get_context(), None, SCOPE_PERMISSION + "read")
            project_id = await project_of(self._kit, principal, project, "/project")
            if project_id is None:
                raise NotFound("project")
            if suffix == NOTE:
                note = await self._kit.ask(GetNote(principal, project_id))
                return [ReadResourceContents(content=note_markdown(note), mime_type=MARKDOWN)]
            policy = await self._kit.ask(GetProjectPolicy(principal, project_id))
        except (NotFound, Forbidden, ValidationFailed):
            raise ResourceNotFoundError(f"Unknown resource: {uri}") from None
        return [ReadResourceContents(content=json.dumps(policy, sort_keys=True), mime_type=JSON)]
