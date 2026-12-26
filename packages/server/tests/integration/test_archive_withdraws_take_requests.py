"""Archiving a project withdraws its open take requests (R58.4, D145) through the running server on PostgreSQL 17:
Ben asks to take Ana's section of the market study; Ana archives the study with "Study delivered"; baton withdraws
Ben's request with the reason ``project_archived``, journaled by the system, and tells Ben why."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_assignments import Study, human
from packages.server.tests.integration.test_closed_work_take_requests import Served, confirmed_post
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import http
from packages.server.tests.web.support import answer

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization, issue = served.port, served.application, served.organization, served.issue

DOC_3 = human("doc3")


async def test_archiving_the_study_withdraws_bens_take_request_with_the_reason(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-320, the take request (the work context's unit test refuses the archive while work is in flight): Ben's
    take request for DOC-3 is open; Ana archives the study with "Study delivered"; Ben's request is withdrawn by
    baton with the reason project_archived, and Ben is told the project was archived."""
    ben, study = await add_member(baton, organization, "Ben"), Study(application, organization, baton)
    await study.sql(  # Ana leads the study's team, so she maintains its project and decides take requests there
        "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES (:o, :t, :m, 'lead')",
        o=organization.id,
        t=organization.team_id,
        m=organization.member_id,
    )
    await study.item(DOC_3, "Draft the DE section", member=organization.member_id)
    ana_token, ben_token = await issue(organization), await issue(organization, member=ben)
    take = f"{application.url}/v1/items/{DOC_3}:take"
    asked = answer(await confirmed_post(application, organization, ben.member_id, ben_token, take, {}), "takeItem", 200)
    request_ref = asked["request"]["id"]

    archive = f"{application.url}/v1/projects/{encode('prj', organization.project_id)}:archive"
    archived = await confirmed_post(
        application, organization, organization.member_id, ana_token, archive, {"reason": "Study delivered"}
    )

    assert answer(archived, "archiveProject", 200)["archived"]["reason"]["text"] == "Study delivered"
    async with http(ben_token) as client:
        read = answer(Served(await client.get(f"{application.url}/v1/requests/{request_ref}")), "getRequest", 200)
        inbox = answer(Served(await client.get(f"{application.url}/v1/inbox")), "listInbox", 200)
    async with baton.transaction("baton_app", organization.id) as connection:
        withdrawn = await connection.fetch(
            "SELECT trust, member_id, payload FROM baton.journal_entries "
            "WHERE org_id = $1 AND type = 'request.withdrawn' AND subject_id = $2",
            organization.id,
            str(decode(request_ref, "req")),
        )
    assert read["state"] == "withdrawn"
    [entry] = withdrawn
    assert (entry["trust"], entry["member_id"]) == ("system", None)
    assert json.loads(entry["payload"]) == {"by": None, "reason": "project_archived"}
    told = [item["summary"] for item in inbox["items"] if item["ref"] == request_ref]
    assert told == ["Your take request was withdrawn: the project was archived."]
