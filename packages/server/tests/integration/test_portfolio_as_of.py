"""Portfolio's reads as of a past moment on PostgreSQL 17 through the running server (ADR 0036, R51): the projects list
and the resolution of a key, a project's bindings and grants, and the initiatives, each as they were at a journal
position, with the position and its commit time in the headers; a record that did not exist yet answers 404.

The example is a pricing study: after the moment read, a second project for the field survey is registered, the
study's project gets a second source and a contributor, and an initiative joins the two projects.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.identity.domain.tokens import TokenKind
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


async def outside_member(baton: Any, org: Organization, name: str) -> uuid.UUID:
    """A person of the organization in none of its teams: a grant gives her a role in a project."""
    member = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name, email) "
            "VALUES ($1, $2, 'person', 'active', 'member', $3, $4)",
            org.id,
            member,
            name,
            f"{member.hex[:8]}@{org.slug}.test",
        )
    return member


async def sent(rest: Any, method: str, url: str, body: dict[str, Any]) -> dict[str, Any]:
    answer = await rest.request(method, url, json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert answer.status_code in (200, 201), (url, answer.status_code, answer.text[:300])
    return dict(answer.json()) if answer.content else {}


async def test_projects_bindings_grants_and_initiatives_read_as_they_were(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    lea = await outside_member(baton, organization, "Lea Park")
    token = await issue(organization)
    admin = await issue(organization, kind=TokenKind.ADMIN, scopes=frozenset(Scope))
    url, study = application.url, encode("prj", organization.project_id)
    key = f"{organization.slug}/field-survey"
    async with http(token) as rest:
        moment = (await rest.get(f"{url}/v1/projects")).headers["Baton-Journal-Position"]
        field = await sent(
            rest,
            "POST",
            f"{url}/v1/projects",
            {"key": key, "name": "Field survey", "team": encode("team", organization.team_id)},
        )
        await sent(
            rest,
            "POST",
            f"{url}/v1/projects/{study}/sources",
            {"url": "urn:baton:folder:pricing-interviews", "kind": "folder"},
        )
        async with http(admin) as privileged:  # a grant is the person's change: an admin token makes it
            await sent(
                privileged,
                "PUT",
                f"{url}/v1/projects/{study}/grants/{encode('mbr', lea)}",
                {"role": "contributor", "reason": "Lea runs the interviews."},
            )
        initiative = await sent(
            rest,
            "POST",
            f"{url}/v1/initiatives",
            {
                "slug": f"pricing-{uuid.uuid4().hex[:6]}",
                "name": "Pricing review",
                "projects": [study, field["id"]],
            },
        )
        reads = {
            "projects": (f"{url}/v1/projects", {}),
            "resolve": (f"{url}/v1/projects:resolve", {"key": key}),
            "bindings": (f"{url}/v1/projects/{study}/sources", {}),
            "grants": (f"{url}/v1/projects/{study}/grants", {}),
            "initiatives": (f"{url}/v1/initiatives", {}),
        }
        now = {name: await rest.get(path, params=params) for name, (path, params) in reads.items()}
        then = {
            name: await rest.get(path, params={**params, "as_of": moment}) for name, (path, params) in reads.items()
        }
        not_yet = await rest.get(f"{url}/v1/initiatives/{initiative['id']}", params={"as_of": moment})
    assert {name: answer.status_code for name, answer in then.items()} == dict.fromkeys(reads, 200), then
    assert {name: answer.headers["Baton-Journal-Position"] for name, answer in then.items()} == dict.fromkeys(
        reads, moment
    )
    assert all(answer.headers.get("Baton-As-Of") for answer in then.values())
    keys = {
        name: [p["key"] for p in answer.json()["items"]]
        for name, answer in (("now", now["projects"]), ("then", then["projects"]))
    }
    assert key in keys["now"]
    assert key not in keys["then"]
    assert now["resolve"].json()["project"] is not None
    assert then["resolve"].json()["project"] is None
    assert len(now["bindings"].json()) == len(then["bindings"].json()) + 1
    members = {
        name: [g["member"]["id"] for g in answer.json()]
        for name, answer in (("now", now["grants"]), ("then", then["grants"]))
    }
    assert encode("mbr", lea) in members["now"]
    assert encode("mbr", lea) not in members["then"]
    assert initiative["id"] in [i["id"] for i in now["initiatives"].json()["items"]]
    assert then["initiatives"].json()["items"] == []
    assert not_yet.status_code == 404, not_yet.text
    assert "did_not_exist_as_of" in not_yet.json()


async def corpus_of_the_study(baton: Any, org: Organization) -> uuid.UUID:
    """A research corpus bound to the study's project, at its first version."""
    corpus = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO sources (org_id, id, kind, normalized_url, display_url, corpus_version) "
            "VALUES ($1, $2, 'corpus', $3, $3, 1)",
            org.id,
            corpus,
            f"corpus:{org.slug}/pricing-{corpus.hex[:6]}",
        )
        await connection.execute(
            "INSERT INTO source_bindings (org_id, id, project_id, source_id, path_prefix, prefix_range) "
            "VALUES ($1, $2, $3, $4, '', '(,)')",
            org.id,
            uuid.uuid4(),
            org.project_id,
            corpus,
        )
    return corpus


async def test_policies_delivery_policies_corpus_entries_and_aliases_read_as_they_were(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    token = await issue(organization)
    admin = await issue(organization, kind=TokenKind.ADMIN, scopes=frozenset(Scope))
    url, study = application.url, encode("prj", organization.project_id)
    corpus = encode("src", await corpus_of_the_study(baton, organization))
    async with http(token) as rest:
        library = await sent(
            rest,
            "POST",
            f"{url}/v1/projects/{study}/sources",
            {"url": "https://library.example.org/pricing", "kind": "documents"},
        )
        moment = (await rest.get(f"{url}/v1/policy-defaults")).headers["Baton-Journal-Position"]
        async with http(admin) as privileged:  # a policy is the person's change: an admin token makes it
            policy = (await privileged.get(f"{url}/v1/projects/{study}/policy")).json()
            await sent(
                privileged,
                "PUT",
                f"{url}/v1/projects/{study}/policy",
                {
                    "document": {**policy["document"], "wait_minutes": 45},
                    "base_version": policy["version"],
                    "reason": "Interviews run long.",
                },
            )
            defaults = (await privileged.get(f"{url}/v1/policy-defaults")).json()
            await sent(
                privileged,
                "PUT",
                f"{url}/v1/policy-defaults",
                {
                    "document": {**defaults["document"], "lock_hours": 6},
                    "base_version": defaults["version"],
                    "reason": "Shorter locks.",
                },
            )
            await sent(
                privileged,
                "PUT",
                f"{url}/v1/projects/{study}/delivery-policy",
                {"document": {"review": "two readers sign off"}, "reason": "The study is reviewed before release."},
            )
        await sent(
            rest,
            "POST",
            f"{url}/v1/sources/{corpus}/corpus-entries",
            {
                "uri": "https://example.org/eu-pricing-2026",
                "title": "EU pricing 2026",
                "retrieved_at": "2026-12-01T09:00:00Z",
            },
        )
        await sent(
            rest,
            "POST",
            f"{url}/v1/sources/{library['source']['id']}/document-aliases",
            {"uri": "https://library.example.org/pricing/Q4/Report.docx", "provider_id": "sharepoint:b!x!01A"},
        )
        reads = {
            "policy": f"{url}/v1/projects/{study}/policy",
            "versions": f"{url}/v1/projects/{study}/policy/versions",
            "defaults": f"{url}/v1/policy-defaults",
            "corpus": f"{url}/v1/sources/{corpus}/corpus-entries",
            "aliases": f"{url}/v1/sources/{library['source']['id']}/document-aliases",
        }
        now = {name: await rest.get(path) for name, path in reads.items()}
        then = {name: await rest.get(path, params={"as_of": moment}) for name, path in reads.items()}
        delivery = await rest.get(f"{url}/v1/projects/{study}/delivery-policy", params={"as_of": moment})
    assert {name: answer.status_code for name, answer in then.items()} == dict.fromkeys(reads, 200), then
    assert {name: answer.headers["Baton-Journal-Position"] for name, answer in then.items()} == dict.fromkeys(
        reads, moment
    )
    effective = {
        name: answer.json()["effective"]["wait_minutes"]
        for name, answer in (("now", now["policy"]), ("then", then["policy"]))
    }
    assert effective == {"now": 45, "then": 30}
    assert then["policy"].headers["ETag"] == f'"{then["policy"].json()["version"]}"'
    assert len(now["versions"].json()["items"]) == len(then["versions"].json()["items"]) + 1
    locks = {
        name: answer.json()["document"]["lock_hours"]
        for name, answer in (("now", now["defaults"]), ("then", then["defaults"]))
    }
    assert locks == {"now": 6, "then": 8}
    assert [len(now["corpus"].json()["items"]), len(then["corpus"].json()["items"])] == [1, 0]
    assert [len(now["aliases"].json()["items"]), len(then["aliases"].json()["items"])] == [1, 0]
    assert delivery.status_code == 404, delivery.text
    assert "did_not_exist_as_of" in delivery.json()


async def test_a_revised_delivery_policy_keeps_version_1_readable_and_refuses_a_body_that_is_not_json(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    """AC-153: the study's delivery policy is at version 1; Lea revises it with the reason "CalVer from January", then
    sends a body that is not valid JSON. The policy is at version 2, version 1 still reads as it was, and the invalid
    body is refused with 422 and changes nothing."""
    reader = await issue(organization)
    lea = await issue(organization, kind=TokenKind.ADMIN, scopes=frozenset(Scope))
    url = f"{application.url}/v1/projects/{encode('prj', organization.project_id)}/delivery-policy"
    async with http(lea) as privileged:
        first = await sent(
            privileged, "PUT", url, {"document": {"versioning": "semver"}, "reason": "Brought by the import."}
        )
        moment = (await privileged.get(url)).headers["Baton-Journal-Position"]
        revised = await privileged.put(
            url,
            json={"document": {"versioning": "calver"}, "reason": "CalVer from January"},
            headers={"Idempotency-Key": uuid.uuid4().hex, "If-Match": '"1"'},
        )
        broken = await privileged.put(
            url,
            content=b'{"document": {"versioning": "calver"}, "reason": "CalVer from Jan',
            headers={"Idempotency-Key": uuid.uuid4().hex, "If-Match": '"2"', "Content-Type": "application/json"},
        )
    async with http(reader) as rest:
        now = await rest.get(url)
        then = await rest.get(url, params={"as_of": moment})

    assert first["version"] == 1
    assert revised.status_code == 200, revised.text
    assert broken.status_code == 422, broken.text
    assert (now.json()["version"], now.json()["document"]) == (2, {"versioning": "calver"})
    assert then.status_code == 200, then.text
    assert (then.json()["version"], then.json()["document"]) == (1, {"versioning": "semver"})
