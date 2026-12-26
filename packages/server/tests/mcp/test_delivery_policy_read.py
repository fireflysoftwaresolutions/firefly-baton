"""An agent reads a code project's delivery policy through MCP (R30.2): ``baton_delivery_policy`` answers the
versioning scheme, the tag format and the test gate's commands, in its structured answer and in the text a host
shows the model."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import connected, http, text_of

pytestmark = pytest.mark.asyncio(loop_scope="module")

GATE = ["uv run --frozen pytest -q", "pnpm --dir console test"]
CALVER = {"versioning": "calver", "tag_format": "vYY.MM.PATCH", "changelog": "keep-a-changelog", "test_gate": GATE}


async def test_an_agent_reads_the_calver_scheme_the_tag_format_and_both_test_gate_commands(
    application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    """AC-136: Payments' delivery policy uses CalVer and a test gate of 2 commands; an agent asks for it through MCP
    by the project's key and receives the scheme, the tag format and the 2 commands."""
    token = await issue(organization)
    project = encode("prj", organization.project_id)
    async with http(token) as rest:
        put = await rest.put(
            f"{application.url}/v1/projects/{project}/delivery-policy",
            json={"document": CALVER, "reason": "CalVer from January"},
        )
    assert put.status_code in (200, 201), put.text

    async with connected(application.url, token, "2026-07-28", client_name="codex-mcp-client") as client:
        read = await client.call_tool("baton_delivery_policy", {"project": f"{organization.slug}/repo"})

    assert not read.is_error, text_of(read)
    document = (read.structured_content or {})["document"]
    assert (document["versioning"], document["tag_format"], document["test_gate"]) == ("calver", "vYY.MM.PATCH", GATE)
    text = text_of(read)
    assert "- versioning: calver" in text
    assert "- tag_format: vYY.MM.PATCH" in text
    assert all(command in text for command in GATE)
