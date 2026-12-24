"""A run pinned to a playbook version that is later withdrawn, on PostgreSQL 17 through the running server (R49.2,
AC-281, D114): the run keeps its version and names the version that fixes it, in getRun and listRuns alike; read as
of a moment before the withdrawal, it names none, from ``schema_documents`` and its history.

The example is an organization's vendor review playbook: version 1 is withdrawn for a version 2 that also reviews the
vendor's security.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from baton_server.execution.application.ports import (
    CoordinationGateway,
    ItemDirectory,
    LedgerGateway,
    PlaybookRegistry,
    ProjectResolver,
)
from baton_server.execution.application.procedures import Procedures
from baton_server.execution.application.runs import RunService
from baton_server.identity.application.authentication import Authenticator
from baton_server.identity.application.device_login import ADMIN_SCOPES
from baton_server.identity.domain.tokens import TokenKind
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_execution_as_of import session_in_project
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http
from packages.server.tests.mcp.test_who_does_what import join_team
from packages.server.tests.unit.registry.test_registry_services import vendor_review

pytestmark = pytest.mark.asyncio(loop_scope="module")

REASON = "The vendor review needs a security step."
PINNED, FIX = "org:playbook/vendor-review@1", "org:playbook/vendor-review@2"


async def posted(rest: Any, url: str, body: dict[str, Any]) -> dict[str, Any]:
    answer = await rest.post(url, json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert answer.status_code in (200, 201), (url, answer.status_code, answer.text[:300])
    return dict(answer.json())


async def test_a_run_names_the_fix_of_its_withdrawn_version_only_from_the_withdrawal_on(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    await join_team(baton, organization)
    admin = await issue(organization, kind=TokenKind.ADMIN, scopes=ADMIN_SCOPES)
    token = await issue(organization)
    url, project = application.url, encode("prj", organization.project_id)
    versions = f"{url}/v1/schemas/playbook/vendor-review/versions"
    async with http(admin) as rest:
        first = await posted(rest, versions, {"document": vendor_review(), "reason": REASON})
    async with http(token) as rest:
        session = await session_in_project(application, token, organization)
        run = await posted(
            rest, f"{url}/v1/playbooks/org/vendor-review:start", {"project": project, "session": session, "version": 1}
        )
        moment = (await rest.get(f"{url}/v1/runs/{run['id']}")).headers["Baton-Journal-Position"]
    async with http(admin) as rest:
        second = await posted(
            rest,
            versions,
            {
                "document": vendor_review(description="Review a vendor and its security before signing."),
                "reason": REASON,
                "based_on": first["ref"],
            },
        )
        await posted(rest, f"{versions}/1:withdraw", {"fixed_by": second["ref"], "reason": REASON})
    async with http(token) as rest:
        reads = {
            "run": (f"{url}/v1/runs/{run['id']}", {}),
            "runs": (f"{url}/v1/runs", {"project": project}),
        }
        now = {name: await rest.get(path, params=params) for name, (path, params) in reads.items()}
        then = {
            name: await rest.get(path, params={**params, "as_of": moment}) for name, (path, params) in reads.items()
        }
    assert [answer.status_code for answer in [*now.values(), *then.values()]] == [200] * 4, then

    def listed(answer: Any) -> Any:
        return {found["id"]: found.get("playbook_withdrawn_by", "absent") for found in answer.json()["items"]}

    assert (run["playbook"], run.get("playbook_withdrawn_by", "absent")) == (PINNED, None)
    assert (now["run"].json()["playbook"], now["run"].json().get("playbook_withdrawn_by")) == (PINNED, FIX)
    assert listed(now["runs"]) == {run["id"]: FIX}
    assert then["run"].json().get("playbook_withdrawn_by", "absent") is None
    assert listed(then["runs"]) == {run["id"]: None}


def step(key: str, name: str, then: str) -> dict[str, Any]:
    """A vendor review step done by a maintainer, then ``then``."""
    return {
        **vendor_review()["steps"][0],
        "key": key,
        "name": name,
        "transitions": [{"on": "done", "to": then}],
    }


async def test_a_run_pinned_to_a_withdrawn_version_reads_that_versions_steps_after_a_restart(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """D114: a run keeps the version it was started with. Version 2 of the vendor review adds a security step; the
    run is pinned to it; version 3 adds a legal step and 2 is withdrawn for it. A fresh ``Procedures``, which caches
    nothing yet as after a restart, still reads version 2's two steps for the run."""
    await join_team(baton, organization)
    admin = await issue(organization, kind=TokenKind.ADMIN, scopes=ADMIN_SCOPES)
    token = await issue(organization)
    url, project = application.url, encode("prj", organization.project_id)
    versions = f"{url}/v1/schemas/playbook/vendor-review/versions"
    review, security, legal = (
        step("review", "Review", "security"),
        step("security", "Security review", "end"),
        step("legal", "Legal review", "end"),
    )
    async with http(admin) as rest:
        first = await posted(rest, versions, {"document": vendor_review(), "reason": REASON})
        second = await posted(
            rest,
            versions,
            {"document": vendor_review(steps=[review, security]), "reason": REASON, "based_on": first["ref"]},
        )
    async with http(token) as rest:
        session = await session_in_project(application, token, organization)
        run = await posted(
            rest, f"{url}/v1/playbooks/org/vendor-review:start", {"project": project, "session": session, "version": 2}
        )
    security_then = {**security, "transitions": [{"on": "done", "to": "legal"}]}
    async with http(admin) as rest:
        third = await posted(
            rest,
            versions,
            {
                "document": vendor_review(steps=[review, security_then, legal]),
                "reason": REASON,
                "based_on": second["ref"],
            },
        )
        await posted(rest, f"{versions}/2:withdraw", {"fixed_by": third["ref"], "reason": REASON})
    principal = await application.bean(Authenticator).authenticate_bearer(token, "req-pinned-version")
    runs = application.bean(RunService)
    pinned = await application.in_unit(
        organization.id, organization.member_id, lambda: runs.run(principal, decode(run["id"], "run"))
    )
    restarted = Procedures(
        application.bean(PlaybookRegistry),
        application.bean(LedgerGateway),
        application.bean(CoordinationGateway),
        application.bean(ItemDirectory),
        application.bean(ProjectResolver),
    )

    procedure = await application.in_unit(organization.id, organization.member_id, lambda: restarted.pinned(pinned))

    assert procedure is not None
    assert (procedure.ref, [definition.name for definition in procedure.steps]) == (
        "org:playbook/vendor-review@2",
        ["Review", "Security review"],
    )


async def test_a_new_version_leaves_a_running_run_on_its_own_and_the_next_run_follows_it(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-216 (R49.2): run U-7 follows the vendor review's version 1; Omar publishes version 2, which adds a security
    step, and Ana then starts U-8 naming no version. U-7 keeps its one step and shows version 1, and U-8 follows
    version 2 with both steps."""
    await join_team(baton, organization)
    admin = await issue(organization, kind=TokenKind.ADMIN, scopes=ADMIN_SCOPES)
    token = await issue(organization)
    url, project = application.url, encode("prj", organization.project_id)
    versions = f"{url}/v1/schemas/playbook/vendor-review/versions"
    start = f"{url}/v1/playbooks/org/vendor-review:start"
    async with http(admin) as rest:
        first = await posted(rest, versions, {"document": vendor_review(), "reason": REASON})
    async with http(token) as rest:
        session = await session_in_project(application, token, organization)
        u7 = await posted(rest, start, {"project": project, "session": session})
    review, security = step("review", "Review", "security"), step("security", "Security review", "end")
    async with http(admin) as rest:
        await posted(
            rest,
            versions,
            {"document": vendor_review(steps=[review, security]), "reason": REASON, "based_on": first["ref"]},
        )
    async with http(token) as rest:
        later = await session_in_project(application, token, organization)  # a session holds one live run
        u8 = await posted(rest, start, {"project": project, "session": later})
        u7_now = (await rest.get(f"{url}/v1/runs/{u7['id']}")).json()

    def shown(run: dict[str, Any]) -> tuple[str, list[str]]:
        return run["playbook"], [found["definition_key"] for found in run["steps"]]

    one_step = [found["definition_key"] for found in u7["steps"]]
    assert shown(u7_now) == shown(u7) == ("org:playbook/vendor-review@1", one_step)
    assert shown(u8) == ("org:playbook/vendor-review@2", ["review", "security"])
