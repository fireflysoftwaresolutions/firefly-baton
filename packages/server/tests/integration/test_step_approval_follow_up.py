"""What a run step that waits for its approvals does after one is given, on PostgreSQL 17 through the running server:
each approval meets one role only (D859), so the step withdraws the requests whose members can no longer give one
that counts, asks who can give a role still missing or tells the run's owner that nobody can, and refuses an answer
that would count for nothing as approveStep refuses it (D858, D861). An approval may also name the role lead, which a
lead of the project's owning team gives (D881).

The work is a study's sign-off: the organization's admin publishes a one-step playbook whose review waits for the
approvals each test names, and Ana, who leads or works in the project's team, starts and closes it.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from baton_server.execution.application.runs import RunService
from baton_server.identity.application.device_login import ADMIN_SCOPES
from baton_server.identity.domain.tokens import TokenKind
from baton_server.inbox.application.step_approvals import StepApprovalService
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Forbidden
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_execution_as_of import session_in_project
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

REASON = "A study is signed off before it goes out"
PLAYBOOK = "study-sign-off"


def sign_off(*approvals: tuple[int, str]) -> dict[str, Any]:
    """A study's one review step, which waits for ``approvals``, each a count and a role."""
    return {
        "title": "Sign off a study",
        "description": "The study is reviewed, then signed off.",
        "item_type": None,
        "inputs": [],
        "start": "review",
        "steps": [
            {
                "key": "review",
                "name": "Review and sign off",
                "performer": {"role": "contributor"},
                "optional": False,
                "instances": "one",
                "entry_criteria": [],
                "inputs": [],
                "results": [],
                "checks": [],
                "approvals": [{"count": count, "role": role} for count, role in approvals],
                "exit_criteria": [{"type": "approvals_given"}],
                "outcomes": ["approved", "changes_requested"],
                "transitions": [{"on": "approved", "to": "end"}, {"on": "changes_requested", "to": "review"}],
            }
        ],
    }


async def posted(rest: Any, url: str, body: dict[str, Any]) -> dict[str, Any]:
    answer = await rest.post(url, json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert answer.status_code in (200, 201), (url, answer.status_code, answer.text[:500])
    return dict(answer.json())


async def in_team(baton: Any, org: Organization, member_id: uuid.UUID, role: str) -> None:
    """``member_id`` has ``role`` (lead, member or viewer) in the project's owning team."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, $4) "
            "ON CONFLICT (org_id, team_id, member_id) DO UPDATE SET role = EXCLUDED.role",
            org.id,
            org.team_id,
            member_id,
            role,
        )


async def granted_maintainer(baton: Any, org: Organization, member_id: uuid.UUID) -> None:
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO project_grants (org_id, project_id, member_id, role, granted_by) "
            "VALUES ($1, $2, $3, 'maintainer', $3) ON CONFLICT DO NOTHING",
            org.id,
            org.project_id,
            member_id,
        )


def in_console(org: Organization, member_id: uuid.UUID) -> Principal:
    """The member in the console, where an approval and an answer are the person's own."""
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset(Scope) - {Scope.ADMIN},
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=member_id,
        console_session_id=uuid.uuid4(),
        org_role=OrgRole.MEMBER,
    )


@dataclass(frozen=True)
class Waiting:
    run: str
    step: str
    ana: str
    """Ana's token: she started the run."""


async def waiting_review(
    running: Running, org: Organization, tokens: Callable[..., Any], *approvals: tuple[int, str]
) -> Waiting:
    """The admin publishes the sign-off with ``approvals``; Ana starts a run of it and closes its review, which then
    waits for them."""
    admin, ana = await tokens(org, kind=TokenKind.ADMIN, scopes=ADMIN_SCOPES), await tokens(org)
    url, project = running.url, encode("prj", org.project_id)
    async with http(admin) as rest:
        await posted(
            rest, f"{url}/v1/schemas/playbook/{PLAYBOOK}/versions", {"document": sign_off(*approvals), "reason": REASON}
        )
    async with http(ana) as rest:
        session = await session_in_project(running, ana, org)
        run = await posted(rest, f"{url}/v1/playbooks/org/{PLAYBOOK}:start", {"project": project, "session": session})
        step = run["steps"][0]["id"]
        moves = f"{url}/v1/runs/{run['id']}/steps/{step}/transitions"
        await posted(rest, moves, {"event": "start"})
        closed = await posted(rest, moves, {"event": "close", "glyph": "✓", "text": "The study reads well."})
    assert closed["state"] == "running", closed
    return Waiting(run["id"], step, ana)


async def asked(running: Running, token: str, step: str) -> list[dict[str, Any]]:
    """The open approval requests of the step that the token's member received."""
    async with http(token) as rest:
        got = await rest.get(f"{running.url}/v1/requests", params={"direction": "received", "state": "open"})
    assert got.status_code == 200, got.text
    return [
        found for found in got.json()["items"] if found["kind"] == "approval" and found["subject"] == f"step:{step}"
    ]


async def notices(running: Running, token: str) -> list[str]:
    async with http(token) as rest:
        got = await rest.get(f"{running.url}/v1/inbox", params={"kind": "notice"})
    assert got.status_code == 200, got.text
    return [found["summary"] for found in got.json()["items"]]


async def step_read(running: Running, token: str, work: Waiting) -> dict[str, Any]:
    async with http(token) as rest:
        got = await rest.get(f"{running.url}/v1/runs/{work.run}")
    assert got.status_code == 200, got.text
    return dict(got.json()["steps"][0])


async def approved(running: Running, org: Organization, member_id: uuid.UUID, work: Waiting) -> None:
    """``member_id`` approves the review through approveStep, from the console."""
    runs = running.bean(RunService)
    await running.in_unit(
        org.id,
        member_id,
        lambda: runs.approve_step(
            in_console(org, member_id),
            decode(work.run, "run"),
            decode(work.step, "stp"),
            evidence=(),
            reason="Signed off",
            covers_version=None,
            session_id=None,
        ),
    )


async def answered(running: Running, org: Organization, member_id: uuid.UUID, request: dict[str, Any]) -> None:
    """``member_id`` approves the review by answering their request in the console inbox."""
    steps = running.bean(StepApprovalService)
    await running.in_unit(
        org.id,
        member_id,
        lambda: steps.answer(
            in_console(org, member_id), decode(request["id"], "req"), text=None, approve=True, evidence=[]
        ),
    )


async def test_an_approval_that_leaves_the_step_waiting_withdraws_the_request_that_can_no_longer_count(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """Ana started the study and leads the team; Ben maintains the project by a grant. The review needs the
    requester's and a maintainer's approval: Ana's, through approveStep, meets the requester, so her open request is
    withdrawn, as she can give nothing more, while Ben's stays open, and an answer to hers is refused as approveStep
    refuses it, naming what is missing."""
    await in_team(baton, organization, organization.member_id, "lead")
    ben = await add_member(baton, organization, "Ben")
    await granted_maintainer(baton, organization, ben.member_id)
    bens = await issue(organization, member=ben)
    work = await waiting_review(application, organization, issue, (1, "requester"), (1, "maintainer"))
    (anas,) = await asked(application, work.ana, work.step)
    (bens_request,) = await asked(application, bens, work.step)

    await approved(application, organization, organization.member_id, work)
    assert await asked(application, work.ana, work.step) == []
    assert [found["id"] for found in await asked(application, bens, work.step)] == [bens_request["id"]]
    with pytest.raises(Forbidden) as refused:
        await answered(application, organization, organization.member_id, anas)
    assert refused.value.extensions["missing"] == ["1 approval by maintainer"]


async def test_when_nobody_else_can_give_the_missing_role_the_owner_hears_which_role(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """Ana leads the team and is the project's only maintainer: once her approval meets the requester, no member can
    give the maintainer's, so the step says so and she hears it, naming the role."""
    await in_team(baton, organization, organization.member_id, "lead")
    work = await waiting_review(application, organization, issue, (1, "requester"), (1, "maintainer"))
    assert await notices(application, work.ana) == []

    await approved(application, organization, organization.member_id, work)
    assert await notices(application, work.ana) == [
        "No member can approve step 1. Review and sign off as maintainer now."
    ]
    needs = (await step_read(application, work.ana, work))["needs"]
    assert {"type": "approval", "detail": "1 approval by maintainer: no member can give it now"} in needs


async def test_when_the_owner_is_the_only_lead_her_approval_as_requester_leaves_lead_to_nobody(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """The review needs the requester's and a lead's approval, and Ana, who started the run, is the team's only lead:
    her approval meets the requester, so her own counts toward lead no more. Her open request is withdrawn and she
    hears that no member can approve as lead now."""
    await in_team(baton, organization, organization.member_id, "lead")
    work = await waiting_review(application, organization, issue, (1, "requester"), (1, "lead"))
    assert len(await asked(application, work.ana, work.step)) == 1

    await approved(application, organization, organization.member_id, work)
    assert await asked(application, work.ana, work.step) == []
    assert await notices(application, work.ana) == ["No member can approve step 1. Review and sign off as lead now."]


async def test_a_second_approval_by_the_requester_is_refused_in_the_inbox_as_through_approve_step(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """The review needs two approvals by the requester, a role only Ana, who started the run, holds: her first
    counts, then her open request is withdrawn, and a second approval is refused alike from the inbox and through
    approveStep, naming what is missing."""
    await in_team(baton, organization, organization.member_id, "member")
    work = await waiting_review(application, organization, issue, (2, "requester"))
    (anas,) = await asked(application, work.ana, work.step)

    await approved(application, organization, organization.member_id, work)
    assert await asked(application, work.ana, work.step) == []
    with pytest.raises(Forbidden) as from_inbox:
        await answered(application, organization, organization.member_id, anas)
    with pytest.raises(Forbidden) as again:
        await approved(application, organization, organization.member_id, work)
    assert from_inbox.value.extensions["missing"] == again.value.extensions["missing"] == ["1 approval by requester"]


async def test_an_approval_by_lead_is_given_by_a_lead_of_the_projects_team_never_by_a_granted_maintainer(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """A playbook may ask for a lead's approval: lead is in the role enum of contracts/schemas/meta/common.schema.json.
    Ana leads the project's team; Ben is a member of it and maintains the project by a grant: only Ana is asked,
    Ben's approval is refused, naming what is missing, and Ana's closes the review."""
    await in_team(baton, organization, organization.member_id, "lead")
    ben = await add_member(baton, organization, "Ben")
    await in_team(baton, organization, ben.member_id, "member")
    await granted_maintainer(baton, organization, ben.member_id)
    bens = await issue(organization, member=ben)
    work = await waiting_review(application, organization, issue, (1, "lead"))
    assert (len(await asked(application, work.ana, work.step)), await asked(application, bens, work.step)) == (1, [])

    with pytest.raises(Forbidden) as refused:
        await approved(application, organization, ben.member_id, work)
    assert refused.value.extensions["missing"] == ["1 approval by lead"]
    await approved(application, organization, organization.member_id, work)
    closed = await step_read(application, work.ana, work)
    assert (closed["state"], closed["outcome"]) == ("done", "approved")
