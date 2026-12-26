"""An erasure is approved only for a deactivated member, through the whole served application on PostgreSQL 17
(R9.10, UC-22, D579, AC-451, EC-168).

Ada is Acme's only active admin and Ana an active member, both signed in to the console just now. Each asks for the
erasure of their own personal data. Ada approves her own request, then Ana's: both answer 409
``transition-not-allowed`` saying to deactivate the member first, both requests stay requested and both members stay
active. Ada then deactivates Ana, naming herself the successor, and approves Ana's request again: it is approved, the
job erases Ana, and Ada is still Acme's active admin with no ``member.erased`` entry of her own.

Once a member's erasure is approved, reactivating them answers 409 naming the request; they stay deactivated and the
job erases them (D584, EC-169).
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.test_data_requests_flow import (  # noqa: F401 - the served application's fixtures
    Acme,
    acme,
    application,
    client,
    ok,
    run_jobs,
)
from packages.server.tests.mcp.conftest import Running

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def statuses(baton: Any, org: Acme) -> dict[str, tuple[str, str]]:
    """Each person's status and organization role, as stored."""
    async with baton.transaction("baton_owner", org.org_id, journaled=False) as connection:
        rows = await connection.fetch(
            "SELECT id, status, org_role FROM baton.members WHERE org_id = $1 AND id = ANY($2::uuid[])",
            org.org_id,
            [org.ana.member_id, org.ada.member_id],
        )
    names = {org.ana.member_id: "ana", org.ada.member_id: "ada"}
    return {names[row["id"]]: (row["status"], row["org_role"]) for row in rows}


async def test_an_erasure_is_approved_only_once_its_member_is_deactivated(
    baton: Any,
    application: Running,  # noqa: F811 - the served application's fixture
    acme: Acme,  # noqa: F811 - the served application's fixture
    client: httpx.AsyncClient,  # noqa: F811 - the served application's fixture
) -> None:
    ana, ada = acme.ana, acme.ada
    asked = {
        name: ok(
            await client.post(
                "/v1/data-requests", json={"kind": "erasure", "reason": "Erase me"}, headers=who.headers()
            ),
            201,
        )
        for name, who in (("ada", ada), ("ana", ana))
    }

    for name in ("ada", "ana"):  # her own request, then Ana's
        refused = await client.post(
            f"/v1/data-requests/{asked[name]['id']}:approve", json={"approve": True}, headers=ada.headers()
        )
        assert refused.status_code == 409, refused.text
        problem = refused.json()
        assert problem["type"].endswith("/transition-not-allowed")
        assert "deactivate the member first" in problem["detail"].lower()
    for name in ("ada", "ana"):
        read = ok(await client.get(f"/v1/data-requests/{asked[name]['id']}", headers=ada.headers()), 200)
        assert read["state"] == "requested"
    assert await statuses(baton, acme) == {"ada": ("active", "admin"), "ana": ("active", "member")}

    ok(
        await client.post(
            f"/v1/members/{encode('mbr', ana.member_id)}:deactivate",
            json={"successor": encode("mbr", ada.member_id), "reason": "Ana left Acme and asked to be erased."},
            headers=ada.headers(),
        ),
        200,
    )
    approved = ok(
        await client.post(
            f"/v1/data-requests/{asked['ana']['id']}:approve", json={"approve": True}, headers=ada.headers()
        ),
        200,
    )
    assert approved["state"] == "approved"

    await run_jobs(application)

    assert await statuses(baton, acme) == {"ada": ("active", "admin"), "ana": ("erased", "member")}
    async with baton.transaction("baton_owner", acme.org_id, journaled=False) as connection:
        erased = await connection.fetch(
            "SELECT subject_id FROM baton.journal_entries WHERE org_id = $1 AND type = 'member.erased'", acme.org_id
        )
    assert [row["subject_id"] for row in erased] == [str(ana.member_id)], "no member.erased entry for Ada"


async def test_a_member_whose_erasure_is_approved_stays_deactivated_and_is_erased(
    baton: Any,
    application: Running,  # noqa: F811 - the served application's fixture
    acme: Acme,  # noqa: F811 - the served application's fixture
    client: httpx.AsyncClient,  # noqa: F811 - the served application's fixture
) -> None:
    ana, ada = acme.ana, acme.ada
    asked = ok(
        await client.post("/v1/data-requests", json={"kind": "erasure", "reason": "Erase me"}, headers=ana.headers()),
        201,
    )
    ok(
        await client.post(
            f"/v1/members/{encode('mbr', ana.member_id)}:deactivate",
            json={"successor": encode("mbr", ada.member_id), "reason": "Ana left Acme and asked to be erased."},
            headers=ada.headers(),
        ),
        200,
    )
    ok(
        await client.post(f"/v1/data-requests/{asked['id']}:approve", json={"approve": True}, headers=ada.headers()),
        200,
    )

    refused = await client.post(f"/v1/members/{encode('mbr', ana.member_id)}:reactivate", headers=ada.headers())

    assert refused.status_code == 409, refused.text
    problem = refused.json()
    assert problem["type"].endswith("/transition-not-allowed")
    assert asked["id"] in problem["detail"]
    assert await statuses(baton, acme) == {"ada": ("active", "admin"), "ana": ("deactivated", "member")}

    await run_jobs(application)

    assert await statuses(baton, acme) == {"ada": ("active", "admin"), "ana": ("erased", "member")}


async def test_a_request_left_open_for_a_member_already_erased_is_refused_not_approved(
    baton: Any,
    application: Running,  # noqa: F811 - the served application's fixture
    acme: Acme,  # noqa: F811 - the served application's fixture
    client: httpx.AsyncClient,  # noqa: F811 - the served application's fixture
) -> None:
    """A second request, asked as the job committed Ana's erasure under the first, is still open once she is erased:
    approving it answers 409 (the job would refuse it every 30 s for ever), and refusing it closes it."""
    ana, ada = acme.ana, acme.ada
    first = ok(
        await client.post("/v1/data-requests", json={"kind": "erasure", "reason": "Erase me"}, headers=ana.headers()),
        201,
    )
    ok(
        await client.post(
            f"/v1/members/{encode('mbr', ana.member_id)}:deactivate",
            json={"successor": encode("mbr", ada.member_id), "reason": "Ana left Acme and asked to be erased."},
            headers=ada.headers(),
        ),
        200,
    )
    ok(
        await client.post(f"/v1/data-requests/{first['id']}:approve", json={"approve": True}, headers=ada.headers()),
        200,
    )
    await run_jobs(application)
    assert (await statuses(baton, acme))["ana"] == ("erased", "member")
    second = uuid.uuid4()
    async with baton.transaction("baton_owner", acme.org_id, journaled=False) as connection:
        await connection.execute(
            "INSERT INTO baton.data_requests (org_id, id, kind, member_id, requested_by_member_id, due_at) "
            "VALUES ($1, $2, 'erasure', $3, $4, now() + interval '30 days')",
            acme.org_id,
            second,
            ana.member_id,
            ada.member_id,
        )

    approved = await client.post(
        f"/v1/data-requests/{encode('dsr', second)}:approve", json={"approve": True}, headers=ada.headers()
    )

    assert approved.status_code == 409, approved.text
    assert approved.json()["type"].endswith("/transition-not-allowed")
    assert "already erased" in approved.json()["detail"].lower()
    refused = ok(
        await client.post(
            f"/v1/data-requests/{encode('dsr', second)}:approve",
            json={"approve": False, "reason": "You were erased already."},
            headers=ada.headers(),
        ),
        200,
    )
    assert refused["state"] == "refused"
