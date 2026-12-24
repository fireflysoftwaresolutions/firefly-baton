"""What Live, In use reads of a source two projects share (R7.9, D185), through the running server on PostgreSQL 17:
the folder source "Pricing" is bound to the study, the organization's project, under ``studies/`` and to the HR
survey, which only its own team sees, under ``hr/``. Dana holds ``studies/eu.docx`` and Ana waits for it; Eve holds
``hr/attrition.xlsx`` and Cara waits for it. Ben, of the study's team only, reads the page's claims and the source's
claims map, as the console's In use tab does.
"""

from __future__ import annotations

import dataclasses
import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_claim_reads_live import path_claim, session_in
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Member,
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def pricing_shared_with_hr(baton: Any, org: Organization, *hr_team: Member) -> tuple[uuid.UUID, uuid.UUID]:
    """The folder source "Pricing", bound to the study under ``studies/`` and to the HR survey under ``hr/``; the
    survey, of a team of its own whose members are ``hr_team``, is seen by that team only. Answers the source and the
    survey."""
    source, team, survey = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO sources (org_id, id, kind, normalized_url, display_url) "
            "VALUES ($1, $2, 'documents', $3, 'Pricing')",
            org.id,
            source,
            f"folder://{org.slug}/pricing",
        )
        await connection.execute("INSERT INTO teams (org_id, id, name) VALUES ($1, $2, 'People')", org.id, team)
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id, visibility) "
            "VALUES ($1, $2, $3, 'HR survey', $4, 'team')",
            org.id,
            survey,
            f"{org.slug}/hr-survey",
            team,
        )
        for member in hr_team:
            await connection.execute(
                "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'member')",
                org.id,
                team,
                member.member_id,
            )
        for project, prefix in ((org.project_id, "studies"), (survey, "hr")):
            await connection.execute(
                "INSERT INTO source_bindings (org_id, id, project_id, source_id, path_prefix, prefix_range) "
                "VALUES ($1, $2, $3, $4, $5, textrange($5 || '/', $5 || '0', '[)'))",
                org.id,
                uuid.uuid4(),
                project,
                source,
                prefix,
            )
    return source, survey


async def claim(baton: Any, org: Organization, person: Member | None, project: uuid.UUID, path: str, state: str) -> str:
    """``person`` (the organization's member when None) holds or waits for ``path`` of the source ``org`` names,
    from a live session of theirs in ``project``; answers the claim's id."""
    as_them = dataclasses.replace(
        org,
        member_id=person.member_id if person else org.member_id,
        agent_id=person.agent_id if person else org.agent_id,
        project_id=project,
    )
    session = await session_in(baton, as_them)
    return encode("clm", await path_claim(baton, as_them, session, path, state=state))


async def read(url: str, token: str, path: str, **params: Any) -> dict[str, Any]:
    async with http(token) as rest:
        answer = await rest.get(f"{url}{path}", params=params)
    assert answer.status_code == 200, f"{path}: {answer.text}"
    return dict(answer.json())


async def test_a_reader_of_the_study_sees_its_wait_counted_and_nothing_of_the_hr_surveys_claims_or_waits(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-365: Ben reads Live, In use, for the source "Pricing": he sees Ana's wait, the claim she waits for with a
    queue length of 1, and nothing of ``hr/``, neither Eve's claim nor Cara's wait, listed or counted, in the
    project's claims or the source's claims map. Ana, an admin who may see the survey, reads both."""
    ben, dana, eve, cara = [await add_member(baton, organization, name) for name in ("Ben", "Dana", "Eve", "Cara")]
    source, survey = await pricing_shared_with_hr(baton, organization, eve, cara)
    pricing = dataclasses.replace(organization, source_id=source)
    study = organization.project_id
    held = await claim(baton, pricing, dana, study, "studies/eu.docx", "granted")
    waits = await claim(baton, pricing, None, study, "studies/eu.docx", "waiting")
    hidden = {
        await claim(baton, pricing, eve, survey, "hr/attrition.xlsx", "granted"),
        await claim(baton, pricing, cara, survey, "hr/attrition.xlsx", "waiting"),
    }
    url, project = application.url, encode("prj", study)
    bens, anas = await issue(organization, member=ben), await issue(organization)

    in_use = await read(url, bens, "/v1/claims", project=project, live="true", limit=500)
    every = await read(url, bens, "/v1/claims", live="true", limit=500)
    mapped = await read(url, bens, f"/v1/projects/{project}/claims-map", source=encode("src", source))
    survey_for_ana = await read(url, anas, "/v1/claims", project=encode("prj", survey), live="true", limit=500)

    lengths = {found["id"]: (found["state"], found["queue_length"]) for found in in_use["items"]}
    assert lengths == {held: ("granted", 1), waits: ("waiting", 1)}
    assert {found["id"] for found in every["items"]} == {held, waits}
    assert "hr/" not in json.dumps(mapped)
    assert "studies/eu.docx" in json.dumps(mapped)  # the map answers the study's part of the source
    assert "attrition" not in json.dumps([in_use, every, mapped])
    seen_by_ana = {found["id"]: (found["state"], found["queue_length"]) for found in survey_for_ana["items"]}
    assert set(seen_by_ana) == hidden  # the survey's claims are there for a reader who may see them
    assert sorted(seen_by_ana.values()) == [("granted", 1), ("waiting", 1)]
