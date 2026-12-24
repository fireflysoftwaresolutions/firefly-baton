"""A person confirmation serves its one request, and tokens an agent holds never reach one (ADR 0047, R60.5, R60.6),
through the running server on PostgreSQL 17.

Lea's device CLI sets In progress to 3 on P-7's board and she approves the confirmation in her console; the CLI then
sends it with the same body for the project's board, and with In progress at 4 for P-7. Ana's Claude Code session
sets Ana's capacity with its session token; a tool at ``/mcp`` with Ana's device token gives Ben's DOC-3 to Cara; Omar
archives another project with his admin token.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from baton_server.identity.application.confirmations import PersonConfirmationService
from baton_server.identity.domain.tokens import TokenKind
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_assignments import Study, human
from packages.server.tests.integration.test_closed_work_take_requests import Served, keyed
from packages.server.tests.integration.test_confirmation_page_and_limit import console_of
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import MODERN, connected, http, problem, text_of
from packages.server.tests.web.support import answer

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization, issue, start_session = (
    served.port,
    served.application,
    served.organization,
    served.issue,
    served.start_session,
)

DOC_3 = human("doc3")
CONFIRMATION = "X-Baton-Confirmation"


async def scalar(baton: Any, org: Organization, query: str, *values: Any) -> Any:
    async with baton.transaction("baton_app", org.id) as connection:
        return await connection.fetchval(query, org.id, *values)


async def journal_ids(baton: Any, org: Organization) -> set[uuid.UUID]:
    async with baton.transaction("baton_app", org.id) as connection:
        return {
            row["id"]
            for row in await connection.fetch("SELECT id FROM baton.journal_entries WHERE org_id = $1", org.id)
        }


async def confirmations_of(baton: Any, org: Organization, member_id: uuid.UUID) -> int:
    return await scalar(
        baton, org, "SELECT count(*) FROM baton.person_confirmations WHERE org_id = $1 AND member_id = $2", member_id
    )


async def test_an_approval_serves_one_board_and_body_and_agent_mcp_and_admin_tokens_never_reach_a_confirmation(
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    """AC-342 (R60.5, R60.6): Lea approved a confirmation for setting In progress to 3 on P-7's board; sent with the
    same body for the project's board, and with In progress at 4 for P-7, each answers 403
    person-confirmation-required with a new confirmation and no limit changes. Ana's agent setting Ana's capacity with
    its session token, and a tool at /mcp giving Ben's DOC-3 to Cara with Ana's device token, answer person-required
    with no confirmation, and the /mcp call's journal entries are marked mcp_device, a reported trust. Omar's archive
    with his admin token runs at once with no confirmation."""
    study = Study(application, organization, baton)
    ana, ana_device = organization.member_id, await issue(organization)
    lea, ben, cara, omar = [await add_member(baton, organization, name) for name in ("Lea", "Ben", "Cara", "Omar")]
    await study.sql(  # Lea leads the study's team, so she maintains its project's board as well as P-7's
        "UPDATE baton.team_members SET role = 'lead' WHERE org_id = :o AND team_id = :t AND member_id = :m",
        o=organization.id,
        t=organization.team_id,
        m=lea.member_id,
    )
    await study.sql(
        "UPDATE baton.members SET org_role = 'admin' WHERE org_id = :o AND id = :m", o=organization.id, m=omar.member_id
    )
    lea_device = await issue(organization, member=lea)
    p7, _ = await study.plan(lea_device, "EU fee launch")
    plan_limits = f"{application.url}/v1/board/limits?plan_board={p7}"
    project_limits = f"{application.url}/v1/board/limits?project={encode('prj', organization.project_id)}"
    three = {"columns": [{"state": "in_progress", "limit": 3}]}
    four = {"columns": [{"state": "in_progress", "limit": 4}]}

    async with http(lea_device) as client:
        asked = answer(Served(await client.put(plan_limits, json=three, headers=keyed())), "putBoardLimits", 403)
    pcf = asked["confirmation"]["id"]
    service, lea_console = application.bean(PersonConfirmationService), console_of(organization, lea.member_id)
    await application.in_unit(organization.id, lea.member_id, lambda: service.approve(lea_console, decode(pcf, "pcf")))
    async with http(lea_device) as client:
        other_board = await client.put(project_limits, json=three, headers={**keyed(), CONFIRMATION: pcf})
        other_body = await client.put(plan_limits, json=four, headers={**keyed(), CONFIRMATION: pcf})

    refused = [answer(Served(response), "putBoardLimits", 403) for response in (other_board, other_body)]
    assert [answer["slug"] for answer in refused] == ["person-confirmation-required"] * 2
    renewed = [answer["confirmation"]["id"] for answer in refused]
    assert len({pcf, *renewed}) == 3  # each refusal names a new confirmation, never the approved one
    assert (
        await scalar(
            baton,
            organization,
            "SELECT count(*) FROM baton.journal_entries WHERE org_id = $1 AND type = $2",
            "board.limits_changed",
        )
        == 0
    )
    lea_view = await application.in_unit(
        organization.id, lea.member_id, lambda: service.view(lea_console, decode(pcf, "pcf"))
    )
    assert lea_view.state == "approved"  # still unused: neither request was its own

    agent = await issue(organization, kind=TokenKind.SESSION, session_id=await start_session(ana_device, organization))
    profile = f"{application.url}/v1/members/{encode('mbr', ana)}/work-profile"
    async with http(agent) as client:
        changed = await client.put(profile, json={"capacity": 2, "base_version": 1}, headers=keyed())
    capacity = answer(Served(changed), "setMemberWork", 403)
    assert capacity["slug"] == "person-required"
    assert "confirmation" not in capacity

    await study.item(DOC_3, "Draft the DE section", member=ben.member_id)
    before = await journal_ids(baton, organization)
    async with connected(application.url, ana_device, MODERN) as client:
        opened = await client.call_tool("baton_session", {})
        assert not opened.is_error, text_of(opened)
        handle = str((opened.structured_content or {})["session"]["id"])
        moved = await client.call_tool(
            "baton_board_move",
            {
                "session": handle,
                "item": DOC_3,
                "responsible": {"member": encode("mbr", cara.member_id)},
                "assignment_reason": "Cara has the time this week.",
            },
        )
    assert problem(moved)["slug"] == "person-required"
    assert "confirmation" not in problem(moved)
    assert await confirmations_of(baton, organization, ana) == 0  # neither the agent nor /mcp asked her for one
    async with baton.transaction("baton_app", organization.id) as connection:
        written = [
            row
            for row in await connection.fetch(
                "SELECT id, type, trust FROM baton.journal_entries WHERE org_id = $1", organization.id
            )
            if row["id"] not in before
        ]
        responsible = await connection.fetchval(
            "SELECT assignee_member_id FROM baton.work_items WHERE org_id = $1 AND human_id = $2",
            organization.id,
            DOC_3,
        )
    assert written, "the /mcp session journaled nothing"
    assert {row["trust"] for row in written} == {"mcp_device"}
    assert responsible == ben.member_id

    fee_notes = await study.project("fee-notes-2025")
    admin = await issue(organization, kind=TokenKind.ADMIN, scopes=frozenset(Scope), member=omar)
    archive = f"{application.url}/v1/projects/{encode('prj', fee_notes)}:archive"
    async with http(admin) as client:
        sent = await client.post(archive, json={"reason": "Notes filed"}, headers=keyed())
    archived = answer(Served(sent), "archiveProject", 200)
    assert archived["archived"]["reason"]["text"] == "Notes filed"
    assert await confirmations_of(baton, organization, omar.member_id) == 0
