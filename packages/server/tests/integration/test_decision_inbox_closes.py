"""A guided decision waits in its addressee's inbox (R37.3) only while it is open: once it is taken or withdrawn,
its inbox item closes in the same unit, so the addressee's open items and next item never land on an answered
decision. Through the served application on PostgreSQL 17."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.execution.application.runs import RunService
from baton_server.execution.domain.work import Decision, RunMode
from baton_server.identity.application.authentication import Authenticator
from baton_server.identity.domain.tokens import TokenKind
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Surface
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_execution_heartbeat import started
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")

OPTIONS = (("A", "Survey the Nordics first"), ("B", "Survey the Baltics first"))


def person(org: Organization, member_id: uuid.UUID) -> Principal:
    """A person signed in to the console."""
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=ALL_SCOPES,
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=member_id,
        org_role=OrgRole.MEMBER,
        console_session_id=uuid.uuid4(),
    )


async def in_the_team(database: Any, org: Organization) -> None:
    """Ben, the organization's first member, works in the project: its team is his."""
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'member')",
            org.id,
            org.team_id,
            org.member_id,
        )


async def ask(served: Running, org: Organization, asker: Principal, addressee: uuid.UUID) -> Decision:
    runs = served.bean(RunService)
    return await served.in_unit(
        org.id,
        asker.member_id,
        lambda: runs.open_decision(
            asker,
            question="Which market do we survey first?",
            options=OPTIONS,
            recommended="A",
            mode=RunMode.GUIDED,
            run_id=None,
            project_id=org.project_id,
            addressee_member_id=addressee,
        ),
    )


async def inbox_of(database: Any, org: Organization, decision: Decision) -> list[tuple[uuid.UUID, bool]]:
    """Each inbox item of the decision: its member and whether it is still open."""
    async with database.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT member_id, done_at IS NULL AS open FROM inbox_items "
            "WHERE ref_type = 'decision' AND ref_id = $1 ORDER BY id",
            encode("dec", decision.id),
        )
    return [(row["member_id"], row["open"]) for row in rows]


async def test_a_decision_taken_by_its_addressee_closes_its_inbox_item(
    baton: Any,
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
) -> None:
    """Ben asks Lea which market the survey starts with; the question waits in Lea's inbox, open. Lea takes the
    recommended option in the console: the decision is taken and her inbox item about it is closed."""
    org = organization
    await in_the_team(baton, org)
    lea = await add_member(baton, org, "Lea")
    decision = await ask(application, org, person(org, org.member_id), lea.member_id)
    assert await inbox_of(baton, org, decision) == [(lea.member_id, True)]

    runs = application.bean(RunService)
    taken = await application.in_unit(
        org.id, lea.member_id, lambda: runs.decide(person(org, lea.member_id), decision.id, "A", base_version=1)
    )

    assert (taken.state.value, await inbox_of(baton, org, decision)) == ("taken", [(lea.member_id, False)])


async def test_a_decision_its_asking_session_withdraws_closes_its_inbox_item(
    baton: Any,
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    """Ben's session asks Lea, then withdraws the question with a reason: the decision is withdrawn and Lea's inbox
    item about it is closed."""
    org = organization
    await in_the_team(baton, org)
    lea = await add_member(baton, org, "Lea")
    session_id = await started(application, org, await issue(org), project=org.project_id)
    token = await issue(org, kind=TokenKind.SESSION, session_id=session_id)
    asker = await application.bean(Authenticator).authenticate_bearer(token, "req-decision-inbox")
    decision = await ask(application, org, asker, lea.member_id)
    assert await inbox_of(baton, org, decision) == [(lea.member_id, True)]

    runs = application.bean(RunService)
    withdrawn = await application.in_unit(
        org.id,
        org.member_id,
        lambda: runs.withdraw_decision(asker, decision.id, "The survey order was settled in the kickoff"),
    )

    assert (withdrawn.state.value, await inbox_of(baton, org, decision)) == ("withdrawn", [(lea.member_id, False)])
