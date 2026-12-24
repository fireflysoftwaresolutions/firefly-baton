"""Milestones track their items (R58.5) through the running server on PostgreSQL 17: the project overview counts each
milestone's items done of total from the work items that name it, the project's milestone field is its next open
milestone by due date, a close is refused while an item is open unless its reason names that item, and once the
milestone is done the field moves to the next one."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_assignments import Study, human
from packages.server.tests.integration.test_closed_work_take_requests import Served, confirmed_post
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import http
from packages.server.tests.web.support import answer

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization, issue = served.port, served.application, served.organization, served.issue

DE_SECTION = human("de4")


async def test_the_overview_counts_a_milestones_items_and_closing_it_with_one_open_needs_a_reason_naming_it(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-321 (R58.5): the milestones "Interim readout", due Jan 15 with 4 items of which 3 are done, and "Final
    report", due Feb 12; Lea reads the overview: "Interim readout" is due Jan 15 with 3 of 4 done, and the project's
    milestone field is "Interim readout"; her close with no reason is refused while 1 item is open, and the milestone
    stays open; her close with a reason naming it ("the DE section moves to the final report") closes it, and the
    field becomes "Final report"."""
    study = Study(application, organization, baton)
    await study.sql(  # Lea (the organization's first person) leads the study's team, so she maintains its project
        "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES (:o, :t, :m, 'lead')",
        o=organization.id,
        t=organization.team_id,
        m=organization.member_id,
    )
    lea = await issue(organization)
    project = encode("prj", organization.project_id)
    milestones = f"{application.url}/v1/projects/{project}/milestones"
    created = {}
    for name, due in (("Interim readout", "2027-01-15"), ("Final report", "2027-02-12")):
        made = await confirmed_post(
            application, organization, organization.member_id, lea, milestones, {"name": name, "due_date": due}
        )
        created[name] = answer(made, "createMilestone", 201)["id"]
    interim = decode(created["Interim readout"], "mst")
    for tag, state in (("de1", "done"), ("de2", "done"), ("de3", "done"), ("de4", "ready")):
        item = await study.item(human(tag), f"Readout part {tag}", state=state)
        await study.sql(
            "UPDATE baton.work_items SET milestone_id = :m WHERE org_id = :o AND id = :i",
            m=interim,
            o=organization.id,
            i=item,
        )

    async def overview() -> tuple[dict[str, Any], str | None]:
        async with http(lea) as client:
            report = await client.get(f"{application.url}/v1/reports/project-overview", params={"project": project})
            read = await client.get(f"{application.url}/v1/projects/{project}")
        shown = answer(Served(report), "reportProjectOverview", 200)
        return {m["name"]: m for m in shown["milestones"]}, answer(Served(read), "getProject", 200)["milestone"]

    before, field = await overview()
    readout = before["Interim readout"]
    assert (readout["due_date"], readout["items_done"], readout["items_total"]) == ("2027-01-15", 3, 4)
    assert field == "Interim readout"

    close = f"{application.url}/v1/milestones/{created['Interim readout']}/transitions"
    unnamed = await confirmed_post(
        application, organization, organization.member_id, lea, close, {"event": "close", "base_version": 1}
    )
    refused = answer(unnamed, "transitionMilestone", 422)
    assert (refused["slug"], refused["detail"], refused["open_items"]) == (
        "reason-required",
        f"Interim readout has 1 open item, {DE_SECTION}: closing it needs a reason of 10 to 500 characters that names"
        " it.",
        [DE_SECTION],
    )
    held, field = await overview()
    assert (held["Interim readout"]["state"], field) == ("open", "Interim readout")
    reason = f"{DE_SECTION}: the DE section moves to the final report"
    named = await confirmed_post(
        application,
        organization,
        organization.member_id,
        lea,
        close,
        {"event": "close", "reason": reason, "base_version": 1},
    )
    assert answer(named, "transitionMilestone", 200)["state"] == "done"

    after, field = await overview()
    assert (list(after), field) == (["Final report"], "Final report")  # the overview lists the open milestones
