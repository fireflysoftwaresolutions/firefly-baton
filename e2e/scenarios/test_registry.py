"""Every client reads the registry, and a published version never changes (R48.3, ADR 0033, D411).

Omar publishes the organization's result kind ``market-brief`` from the console; Ben's agent reads it through
``/mcp``; a second publication that names version 1 is refused and changes nothing.
"""

from __future__ import annotations

from typing import Any

import pytest

from e2e.harness.mcp_client import connect
from e2e.harness.world import Acme, Seat

NAME = "market-brief"
REASON = "Acme's market briefs record their region and sources"


def brief(**changes: Any) -> dict[str, Any]:
    document: dict[str, Any] = {
        "title": "Market brief",
        "description": "A short brief on one market.",
        "key": "market_brief",
        "natural_key": None,
        "document_like": True,
        "details_schema": {
            "type": "object",
            "properties": {"region": {"type": "string", "maxLength": 80}},
            "required": ["region"],
            "additionalProperties": False,
        },
    }
    document.update(changes)
    return document


def versions(acme: Acme) -> list[int]:
    listed = acme.admin.api.call("listSchemaVersions", path={"kind": "result-kind", "name": NAME}).expect(200)
    return [one["version"] for one in listed.json()["items"]]


@pytest.mark.criteria("AC-224")
async def test_bens_agent_reads_version_1_through_mcp_and_a_publication_naming_it_again_is_refused(
    acme: Acme, ben: Seat
) -> None:
    omar = acme.admin.api
    path = {"kind": "result-kind", "name": NAME}
    omar.call("publishSchemaVersion", path=path, body={"document": brief(), "reason": REASON}).expect(201)
    first = omar.call("getSchemaVersion", path={**path, "version": "1"}).expect(200).json()

    async with connect(f"{acme.server_url}/mcp", version="2025-11-25", token=ben.device.login.token) as agent:
        read = await agent.call("baton_schema", {"namespace": "org", "kind": "result-kind", "name": NAME, "version": 1})
    assert not read.is_error, read.text
    (shown,) = (read.structured or {})["items"]
    assert (shown["ref"], shown["digest"]) == ("org:result-kind/market-brief@1", first["digest"])

    again = omar.call(
        "publishSchemaVersion",
        path=path,
        body={"document": brief(version=1, title="Market brief, renamed"), "reason": REASON},
    )
    assert (again.status, again.problem) == (409, "stale-version"), again.body
    assert again.json()["current"]["ref"] == "org:result-kind/market-brief@1"
    unchanged = omar.call("getSchemaVersion", path={**path, "version": "1"}).expect(200).json()
    assert (unchanged["digest"], unchanged["title"]) == (first["digest"], "Market brief")
    assert versions(acme) == [1], "no version 2 exists"
