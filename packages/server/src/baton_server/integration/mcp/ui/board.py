"""``ui://baton/board``: the MCP App live board (contracts/mcp-app.md, MCP Apps 2026-01-26).

The Frontend engineer's build writes the board as one self-contained HTML file (script, styles and fonts inlined);
the server reads it once, at the first read, from ``baton.mcp.board-html`` (unset: ``/app/mcp-app/index.html`` in
the image, else the development build in ``console/``) and sends it as it is, with the resource's ``_meta`` from
the contract (an empty content security policy: the board reaches baton only through the host's tool calls).
Without the file the resource still answers: a short page saying the board is not installed, so a host that
renders apps loses only the interactivity, as a host without apps does (R38.12).
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import cached_property
from typing import Any

from mcp.server.apps import APP_MIME_TYPE
from mcp.server.caching import CacheHint
from mcp.server.lowlevel.helper_types import ReadResourceContents
from pyfly.container import component
from pyfly.logging import get_logger

from baton_server.integration.mcp.catalog import Catalog
from baton_server.integration.mcp.resources import ResourceReader
from baton_server.integration.mcp.settings import McpProperties

log = get_logger(__name__)

BOARD_URI = "ui://baton/board"
# The app changes only with a release; it is private like every other read, as the contract names no scope.
CACHE_HINT = CacheHint(ttl_ms=3_600_000, scope="private")

NOT_INSTALLED = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>baton live board</title>
<style>
:root { color-scheme: light dark; font-family: system-ui, sans-serif; line-height: 1.5; }
body { margin: 0; padding: 1.5rem; background: canvas; color: canvastext; }
main { max-inline-size: 60ch; }
h1 { font-size: 1.25rem; margin-block: 0 0.5rem; }
p { margin: 0; }
</style>
</head>
<body>
<main>
<h1>The live board is not installed</h1>
<p>This baton server has no board app yet. Ask baton_status: it gives the same board as text.</p>
</main>
</body>
</html>
"""


@component
class BoardResource(ResourceReader):
    def __init__(self, catalog: Catalog, properties: McpProperties) -> None:
        self._properties = properties
        listed = next((resource for resource in catalog.resources if str(resource.uri) == BOARD_URI), None)
        if listed is None:
            raise ValueError(f"contracts/mcp-tools.json lists no {BOARD_URI}")
        self._meta: dict[str, Any] | None = dict(listed.meta) if listed.meta else None

    def handles(self, uri: str) -> bool:
        return uri == BOARD_URI

    def cache_hint(self, uri: str) -> CacheHint:
        return CACHE_HINT

    @cached_property
    def html(self) -> str:
        path = self._properties.board_file()
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            log.warning("mcp_board_not_installed", path=str(path))
            return NOT_INSTALLED

    async def read(self, uri: str) -> Sequence[ReadResourceContents]:
        return [ReadResourceContents(content=self.html, mime_type=APP_MIME_TYPE, meta=self._meta)]
