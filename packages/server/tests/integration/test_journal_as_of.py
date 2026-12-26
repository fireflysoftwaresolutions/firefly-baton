"""The journal's reads as of a past moment on PostgreSQL 17 through the running server (ADR 0036, R51).

The journal is the history itself, so a past moment of it is a prefix: the entries whose transaction committed at
or below the position, each chain's head as it was then, and the checkpoints issued by then. Every answer carries
the position it reflects and, as of a moment, that position's commit time.

The example is a research item created, then renamed as its question sharpened.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

READERS = frozenset({Scope.READ, Scope.WORK, Scope.JOURNAL_READ})


async def _renamed_item(rest: Any, url: str, org: Organization) -> tuple[str, int, int]:
    """A research item created, then renamed: its id, the position after the creation, and after the rename."""
    created = await rest.post(
        f"{url}/v1/items",
        json={"type": "task", "title": "Survey churn", "project": encode("prj", org.project_id)},
        headers={"Idempotency-Key": "create-churn-survey"},
    )
    assert created.status_code == 201, created.text
    item = f"{url}/v1/items/{created.json()['id']}"
    present = await rest.get(item)
    created_at = int(present.headers["Baton-Journal-Position"])
    renamed = await rest.patch(
        item,
        json={"title": "Why did retail churn fall?", "reason": "The research question got sharper."},
        headers={"If-Match": present.headers["ETag"], "Idempotency-Key": "rename-churn-survey"},
    )
    assert renamed.status_code == 200, renamed.text
    renamed_at = int((await rest.get(item)).headers["Baton-Journal-Position"])
    return created.json()["id"], created_at, renamed_at


async def test_the_journal_lists_its_entries_as_of_a_position_and_answers_that_position(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    token = await issue(organization, scopes=READERS)
    project = encode("prj", organization.project_id)
    async with http(token) as rest:
        earlier = await rest.post(
            f"{application.url}/v1/items",
            json={"type": "task", "title": "Collect retail churn data", "project": project},
            headers={"Idempotency-Key": "create-churn-data"},
        )
        assert earlier.status_code == 201, earlier.text
        _, created_at, renamed_at = await _renamed_item(rest, application.url, organization)
        entries = f"{application.url}/v1/journal/entries"
        now = await rest.get(entries, params={"project": project, "limit": 500})
        then = await rest.get(entries, params={"project": project, "limit": 500, "as_of": str(created_at)})
        first_page = await rest.get(entries, params={"project": project, "limit": 1, "as_of": str(created_at)})
        cursor = first_page.json()["next_cursor"]
        second_page = await rest.get(
            entries, params={"project": project, "limit": 1, "as_of": str(created_at), "cursor": cursor}
        )
    assert now.status_code == 200, now.text
    assert then.status_code == 200, then.text
    assert now.headers["Baton-Journal-Position"] == str(renamed_at)
    assert "Baton-As-Of" not in now.headers
    assert then.headers["Baton-Journal-Position"] == str(created_at)
    assert then.headers["Baton-As-Of"]
    types_now = [entry["type"] for entry in now.json()["items"]]
    types_then = [entry["type"] for entry in then.json()["items"]]
    assert "item.changed" in types_now
    assert "item.changed" not in types_then
    assert [entry["id"] for entry in then.json()["items"]] == [
        entry["id"] for entry in now.json()["items"] if entry["type"] != "item.changed"
    ]
    assert len(types_then) == 2
    assert first_page.json()["next_cursor"] is not None
    assert [answer.headers["Baton-Journal-Position"] for answer in (first_page, second_page)] == [str(created_at)] * 2
    assert [entry["id"] for entry in first_page.json()["items"] + second_page.json()["items"]] == [
        entry["id"] for entry in then.json()["items"][:2]
    ]


async def test_an_entry_read_before_its_position_did_not_exist_then(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    token = await issue(organization, scopes=READERS)
    project = encode("prj", organization.project_id)
    async with http(token) as rest:
        _, created_at, renamed_at = await _renamed_item(rest, application.url, organization)
        listed = await rest.get(
            f"{application.url}/v1/journal/entries", params={"project": project, "type": "item.changed"}
        )
        rename = f"{application.url}/v1/journal/entries/{listed.json()['items'][0]['id']}"
        at_rename = await rest.get(rename, params={"as_of": str(renamed_at)})
        before = await rest.get(rename, params={"as_of": str(created_at)})
    assert at_rename.status_code == 200, at_rename.text
    assert at_rename.headers["Baton-Journal-Position"] == str(renamed_at)
    assert at_rename.json()["type"] == "item.changed"
    assert before.status_code == 404, before.text
    assert "did_not_exist_as_of" in before.json()


async def test_chains_and_their_checkpoints_read_as_of_a_position(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    token = await issue(organization, scopes=READERS)
    project = encode("prj", organization.project_id)
    async with http(token) as rest:
        _, created_at, renamed_at = await _renamed_item(rest, application.url, organization)
        chains = f"{application.url}/v1/journal/chains"
        now = await rest.get(chains, params={"limit": 500})
        then = await rest.get(chains, params={"limit": 500, "as_of": str(created_at)})
        project_chain = next(chain for chain in now.json()["items"] if chain["project"] == project)
        checkpoints = await rest.get(f"{chains}/{project_chain['id']}/checkpoints", params={"as_of": str(created_at)})
    assert then.status_code == 200, then.text
    assert then.headers["Baton-Journal-Position"] == str(created_at)
    assert now.headers["Baton-Journal-Position"] == str(renamed_at)
    head_then = next(chain for chain in then.json()["items"] if chain["id"] == project_chain["id"])
    assert head_then["head_seq"] < project_chain["head_seq"]
    assert checkpoints.status_code == 200, checkpoints.text
    assert checkpoints.headers["Baton-Journal-Position"] == str(created_at)
