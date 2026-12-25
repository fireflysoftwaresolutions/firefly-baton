"""Another member's past session read as of a moment it was live, through the whole served application on PostgreSQL
17 (R51.6, R16.11, D51, D81): today's rights decide what a past moment shows, so a session that ended more than 24
hours before the read stays hidden from a lead even as of a moment it was running, and an auditor reads it with a
reason that the journal records.

Ana's session S-4 is started at a moment the test reads the journal position of; it then ends, three days before the
read on the database's clock. Ida (auditor) and Lea (the team's lead) read through console sessions, as the console
does.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from baton_protocol.ids import encode
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.test_session_history_window import (  # noqa: F401 - its fixtures
    Payments,
    client,
    history_reads,
    ok,
    payments,
)
from packages.server.tests.integration.units import in_unit
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")

LIVE = (
    "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, project_id, host_kind, liveness, trust, lease_end, "
    "state, started_at) SELECT :org, :session, :member, a.id, p.id, 'claude-code', 'heartbeat', 'device_hook', "
    "now() + interval '1 hour', 'active', now() FROM baton.agents a, baton.projects p "
    "WHERE a.org_id = :org AND a.member_id = :member AND p.org_id = :org"
)
ENDED_THREE_DAYS_AGO = (
    "UPDATE baton.sessions SET state = 'ended', ended_at = now() - interval '3 days', end_reason = 'host_end', "
    "lease_end = now() - interval '3 days' WHERE org_id = :org AND id = :session"
)
WITHHELD = (
    "Other members' sessions that ended more than 24 hours ago are left out: only an admin or an auditor reads them, "
    "with an access reason."
)
"""``SessionPage.withheld``: the fixed sentence, naming no member, session or count."""


async def sessions_as_of(rest: httpx.AsyncClient, project: str, moment: int, headers: dict[str, str]) -> Any:
    answer = await rest.get("/v1/sessions", params={"project": project, "as_of": str(moment)}, headers=headers)
    return ok(answer, 200)


async def test_a_lead_reading_as_of_a_moment_ana_worked_is_told_why_her_session_is_left_out_and_an_auditor_reads_it(
    application: Running,  # noqa: F811 - the fixture imported above
    baton: Any,
    payments: Payments,  # noqa: F811
    client: httpx.AsyncClient,  # noqa: F811
) -> None:
    """AC-234: Ana's session S-4 ran at a moment and ended three days ago. Lea reads Payments' sessions as of that
    moment: S-4 is left out, and the page says why without naming it. Ida reads them as of the same moment with the
    reason "refund incident review": S-4 is listed, nothing is left out, and the journal records her read with that
    reason."""
    s4 = uuid.uuid4()
    values = {"org": payments.org_id, "session": s4, "member": payments.ana}

    async def run(statement: str) -> None:
        async with unit_session() as session:
            await session.execute(text(statement), values)

    await in_unit(TransactionSettings(payments.org_id, None, "s4-runs"), lambda: run(LIVE))
    async with baton.transaction("baton_app", payments.org_id) as connection:
        moment = int(await connection.fetchval("SELECT max(position) FROM baton.journal_transactions"))
        project = encode("prj", await connection.fetchval("SELECT id FROM baton.projects"))
    await in_unit(TransactionSettings(payments.org_id, None, "s4-ends"), lambda: run(ENDED_THREE_DAYS_AGO))
    reads_before = len(await history_reads(baton, payments.org_id))

    lea = await sessions_as_of(client, project, moment, payments.lea.headers())
    assert encode("ses", s4) not in [one["id"] for one in lea["items"]], "S-4 ended three days ago: Lea may not see it"
    assert lea.get("withheld") == WITHHELD
    assert len(await history_reads(baton, payments.org_id)) == reads_before, "Lea's read records nothing"

    reason = {"X-Baton-Access-Reason": "refund incident review"}
    ida = await sessions_as_of(client, project, moment, payments.ida.headers(**reason))
    assert encode("ses", s4) in [one["id"] for one in ida["items"]], "Ida reads S-4 with her reason"
    assert ida.get("withheld") is None, "Ida's page leaves nothing out"
    recorded = await history_reads(baton, payments.org_id)
    assert [(entry["member_id"], entry["reason"]) for entry in recorded[reads_before:]] == [
        (payments.ida.member_id, "refund incident review")
    ]
