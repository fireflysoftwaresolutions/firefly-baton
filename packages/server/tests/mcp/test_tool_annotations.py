"""What a client reads when it lists baton's tools from the whole server (R11.8): each tool's title and the hints a
host uses to decide whether a call needs the person's confirmation."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import connected

pytestmark = pytest.mark.asyncio(loop_scope="module")

READ_ONLY = ("baton_status", "baton_who", "baton_trace", "baton_inbox", "baton_briefing")


async def test_every_listed_tool_has_a_title_and_a_read_only_or_destructive_hint_and_the_readers_are_read_only(
    application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    """AC-142: a client lists the tools; each tool has a title and a ``readOnlyHint`` or ``destructiveHint``
    annotation, and ``status``, ``who``, ``trace``, ``inbox`` and ``briefing`` are marked read-only."""
    token = await issue(organization)
    async with connected(application.url, token, "2026-07-28", client_name="claude-code") as client:
        listed = (await client.list_tools()).tools

    untitled = [tool.name for tool in listed if not tool.title]
    unhinted = [
        tool.name
        for tool in listed
        if tool.annotations is None
        or (tool.annotations.read_only_hint is None and tool.annotations.destructive_hint is None)
    ]
    readers = {tool.name: tool.annotations for tool in listed if tool.name in READ_ONLY}
    assert len(listed) > len(READ_ONLY)
    assert (untitled, unhinted) == ([], [])
    hints = {name: (hint.read_only_hint, hint.destructive_hint) if hint else None for name, hint in readers.items()}
    assert hints == dict.fromkeys(READ_ONLY, (True, False))
