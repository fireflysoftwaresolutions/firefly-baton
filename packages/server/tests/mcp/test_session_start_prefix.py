"""A session in a repository bound to projects only by path prefixes finds its project from its directory, through
the running server on PostgreSQL 17 (R2.3): the hook's ``session.start`` and ``startSession`` send ``repo.path``, the
directory from the repository's root, and the binding whose prefix covers it gives the session its project. At the
root, such a repository gives none, and a path that is not a wire path is refused at ``/repo/path``.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def monorepo(baton: Any, org: Organization) -> tuple[str, dict[str, uuid.UUID]]:
    """A git repository split between two projects by path prefix, with no binding of the whole repository."""
    source, remote = uuid.uuid4(), f"github.com/{org.slug}/mono"
    projects = {"services/api": uuid.uuid4(), "services/web": uuid.uuid4()}
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO sources (org_id, id, kind, normalized_url, display_url) VALUES ($1, $2, 'git', $3, $3)",
            org.id,
            source,
            remote,
        )
        for prefix, project in projects.items():
            await connection.execute(
                "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, $4, $5)",
                org.id,
                project,
                f"{org.slug}/{prefix.rsplit('/', 1)[-1]}",
                prefix.rsplit("/", 1)[-1].capitalize(),
                org.team_id,
            )
            await connection.execute(
                "INSERT INTO source_bindings (org_id, id, project_id, source_id, path_prefix, prefix_range) "
                "VALUES ($1, $2, $3, $4, $5, textrange($5 || '/', $5 || '0', '[)'))",
                org.id,
                uuid.uuid4(),
                project,
                source,
                prefix,
            )
    return remote, projects


def hook_start(remote: str, host_session: str, path: str | None) -> dict[str, Any]:
    """The hook's ``session.start`` event, as the CLI sends it."""
    repo: dict[str, Any] = {"remote": remote, "branch": "main", "head": None}
    if path is not None:
        repo["path"] = path
    return {
        "v": 1,
        "event": "session.start",
        "host": {
            "kind": "claude-code",
            "detected_by": "payload",
            "event_name": "SessionStart",
            "session_id": host_session,
        },
        "repo": repo,
        "client": {"seq": 1, "idempotency_key": f"{host_session}:1"},
    }


def project_of(answer: Any) -> str | None:
    assert answer.status_code == 201, answer.text
    project = answer.json()["session"]["project"]
    return project["id"] if project is not None else None


async def test_a_session_in_a_folder_of_a_prefix_bound_repository_finds_the_project_that_covers_it(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    remote, projects = await monorepo(baton, organization)
    device = await issue(organization)
    sessions = f"{application.url}/v1/sessions"
    async with http(device) as rest:
        hooked = await rest.post(sessions, json=hook_start(remote, "api-1", "services/api/src"))
        started = await rest.post(
            sessions,
            json={"host_kind": "codex", "host_session_id": "web-1", "repo": {"remote": remote, "path": "services/web"}},
        )
        at_root = await rest.post(sessions, json=hook_start(remote, "root-1", None))

    assert project_of(hooked) == encode("prj", projects["services/api"])
    assert project_of(started) == encode("prj", projects["services/web"])
    assert project_of(at_root) is None


@pytest.mark.parametrize("path", ["../services/api", "/services/api", "services//api"])
async def test_a_session_start_whose_directory_is_not_a_wire_path_is_refused_at_repo_path(
    application: Running, organization: Organization, issue: Callable[..., Any], path: str
) -> None:
    device = await issue(organization)
    async with http(device) as rest:
        refused = await rest.post(
            f"{application.url}/v1/sessions", json=hook_start(f"github.com/{organization.slug}/repo", "bad-1", path)
        )
    assert (refused.status_code, refused.json()["slug"]) == (422, "invalid-path"), refused.text
    assert [error["pointer"] for error in refused.json()["errors"]] == ["/repo/path"]
