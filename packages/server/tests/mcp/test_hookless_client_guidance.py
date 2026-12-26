"""What an agent with no baton skill learns from baton itself (R11.5, R11.9): a reference MCP client that loaded no
skill lists the tools and opens a session in a project, against the running server on PostgreSQL 17. The tool list
and the session's first lines are all it has to go on.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import VERSIONS, connected, text_of

pytestmark = pytest.mark.asyncio(loop_scope="module")

# The briefing's line for hosts without hooks, as the criterion quotes it.
UNCHECKED = (
    "Changes are not checked automatically in this host: before you change shared work (a document, a sheet, a dataset "
    "or a file), claim the parts you will change with baton_claim; for files and folders, call baton_check first."
)


@pytest.mark.parametrize("version", VERSIONS)
async def test_an_agent_without_the_skill_reads_in_the_tools_and_its_briefing_to_check_before_it_edits(
    version: str, application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    """AC-268: the ``check`` tool's description says to call it before editing in a host without hooks, and the
    session opened in the project starts its text with the line that says to claim first and check files first."""
    token = await issue(organization)
    async with connected(application.url, token, version, client_name="reference-mcp-client") as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        opened = await client.call_tool("baton_session", {"project": encode("prj", organization.project_id)})

    assert "Call it before editing in hosts without baton hooks" in (tools["baton_check"].description or "")
    assert not opened.is_error, text_of(opened)
    handle = (opened.structured_content or {})["session"]["id"]
    assert (opened.structured_content or {})["session"]["project"]["id"] == encode("prj", organization.project_id)
    assert text_of(opened).split("\n")[:2] == [
        f"baton session: {handle}. Pass it as session to every later baton call.",
        UNCHECKED,
    ]
