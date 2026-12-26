"""A read as of a past moment never brings back the data an erasure removed (R51.4, ADR 0016, ADR 0036), through the
whole served application on PostgreSQL 17: Cara Diaz held ``docs/**`` and released it; her approved erasure ran
after that; a read of the claims as of the moment she held it names her pseudonym, never her name."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.privacy.application.work import DataRequestWork, Outcome
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_handoff_carry_refusals import call, coding_session, hold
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

NAME = "Cara Diaz"


async def erase(baton: Any, served: Running, org: Organization, member_id: uuid.UUID) -> Outcome:
    """Deactivate the member and run her approved erasure, as the data request worker runs it."""
    request = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.members SET status = 'deactivated' WHERE org_id = $1 AND id = $2", org.id, member_id
        )
        await connection.execute(
            "INSERT INTO baton.data_requests (org_id, id, kind, member_id, requested_by_member_id, state, "
            "approved_by_member_id, due_at) VALUES ($1, $2, 'erasure', $3, $3, 'approved', $4, now())",
            org.id,
            request,
            member_id,
            org.member_id,
        )
    work = served.bean(DataRequestWork)
    return await served.in_unit(org.id, None, lambda: work.process(org.id, request))


async def test_the_claims_as_of_a_day_cara_held_docs_name_her_pseudonym_after_her_erasure(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-233: Cara holds ``docs/**`` at a moment and releases it; her personal data is erased after that. Ida reads
    the claims as of that moment: the claim is there, granted, and its holder is "former member 1"; no part of the
    answer holds "Cara"."""
    cara = await add_member(baton, organization, NAME)
    ida = await issue(organization)
    token = await issue(organization, member=cara)
    session = await coding_session(application, token, organization)
    held = await hold(application, token, session, organization, "docs/**")
    url, project = application.url, encode("prj", organization.project_id)
    async with http(ida) as rest:
        live = await rest.get(f"{url}/v1/claims", params={"project": project, "live": "true", "limit": 200})
    assert live.status_code == 200, live.text
    moment = live.headers["Baton-Journal-Position"]
    assert NAME in live.text, "while she is a member, her claim names her"
    released = await call(
        application,
        token,
        "baton_release",
        {"claim": held["id"], "fencing_token": held["fencing_token"]},
    )
    assert not released.is_error

    assert await erase(baton, application, organization, cara.member_id) is Outcome.ERASED

    async with http(ida) as rest:
        then = await rest.get(f"{url}/v1/claims", params={"project": project, "as_of": moment, "limit": 200})
    assert then.status_code == 200, then.text
    [claim] = [one for one in then.json()["items"] if one["id"] == held["id"]]
    assert claim["state"] == "granted", "the claim was held at that moment"
    assert claim["holder"]["member"]["display_name"] == "former member 1"
    assert "Cara" not in then.text
