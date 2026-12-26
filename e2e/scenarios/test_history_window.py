"""AC-188 (R16.11, D51, D575): an auditor gives a reason to read another member's older session, and a team lead who
is neither admin nor auditor sees only the last 24 hours of it, end to end in an Acme of its own with the criterion's
people (``organizations.py``): Ida Novak the auditor, Cara Lind who leads the Market research team, and Ana Ruiz.

Ana's two sessions run on her laptop through the real server and end there. The 24-hour window is the database's
clock, and a scenario cannot wait 30 hours, so the end of S-4 (and its start, an hour before) is moved back by hand
afterwards (``change_by_hand``); S-9 is moved back 2 hours. Nothing else is written behind the server's back.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Iterator

import pytest

from baton_protocol.ids import decode
from e2e.harness.api import Answer, Api
from e2e.harness.console import device_login
from e2e.harness.keycloak import ConsoleRealm, Keycloak
from e2e.harness.postgres import BatonDatabase
from e2e.harness.server import ServerSettings
from e2e.harness.world import Acme
from e2e.scenarios.organizations import SmallOrganization, small_organization

AGED = (
    "UPDATE baton.sessions SET started_at = now() - $2::interval - interval '1 hour', "
    "ended_at = now() - $2::interval WHERE id = $1::uuid"
)


@pytest.fixture
def market_research(
    acme: Acme, baton_settings: ServerSettings, keycloak_server: Keycloak, console_realm: ConsoleRealm
) -> Iterator[SmallOrganization]:
    world = small_organization(
        baton_settings,
        keycloak_server,
        console_realm.name,
        {
            "omar": ("Omar Haddad", "admin"),
            "ida": ("Ida Novak", "auditor"),
            "cara": ("Cara Lind", "member"),
            "ana": ("Ana Ruiz", "member"),
        },
        first_admin="omar",
    )
    omar = world.api("omar")
    team = omar.call("createTeam", body={"name": "Market research"}).expect(201).json()["id"]
    for key, role in (("cara", "lead"), ("ana", "member")):
        path = {"teamId": team, "memberId": world.member_ids[key]}
        omar.call("addTeamMember", path=path, body={"role": role}).expect(200)
    project = world.api("cara").call(
        "createProject", body={"key": "acme/market-study-eu", "name": "EU market study", "team": team}
    )
    world.member_ids["project"] = str(project.expect(201).json()["id"])
    yield world
    for console in world.consoles.values():
        console.client.close()


def ended_session(device: Api, project: str) -> str:
    body = {"host_kind": "claude-code", "host_session_id": f"ana-mbp-{uuid.uuid4()}", "hooks": "active"}
    session = device.call("startSession", body={**body, "project": project}).expect(201).json()["session"]["id"]
    device.call("endSession", path={"sessionId": session}, body={"reason": "host_end"}).expect(202)
    return str(session)


def opened(api: Api, session: str, reason: str | None = None) -> Answer:
    headers = {"X-Baton-Access-Reason": reason} if reason is not None else None
    return api.call("getSession", path={"sessionId": session}, headers=headers)


@pytest.mark.criteria("AC-188")
def test_an_auditor_gives_a_reason_to_read_an_older_session_and_a_lead_is_told_why_not(
    market_research: SmallOrganization, baton_database: BatonDatabase
) -> None:
    world = market_research
    laptop = Api(world.server_url, token=device_login(world.consoles["ana"], name="ana-mbp", platform="macos").token)
    s4, s9 = ended_session(laptop, world.member_ids["project"]), ended_session(laptop, world.member_ids["project"])
    for session, ago in ((s4, dt.timedelta(hours=30)), (s9, dt.timedelta(hours=2))):
        baton_database.change_by_hand(AGED, str(decode(session, "ses")), ago)
    ida, cara = world.api("ida"), world.api("cara")

    short = opened(ida, s4, "too short")
    assert (short.status, short.problem) == (422, "reason-required")  # 9 characters: a reason needs 10
    assert world.journal("ida", "access.member_history_read") == []

    read = opened(ida, s4, "refund incident review").expect(200)
    (entry,) = world.journal("ida", "access.member_history_read")  # appended before the answer: no wait
    assert read.json()["id"] == s4
    shown = json.dumps(entry, ensure_ascii=False)
    assert world.member_ids["ana"] in shown or str(decode(world.member_ids["ana"], "mbr")) in shown
    assert entry["payload"]["operation"] == "getSession"
    assert entry["payload"]["reader_role"] == "auditor"
    assert entry["attribution"]["member"]["display_name"] == "Ida Novak"
    assert "refund incident review" in shown

    assert opened(cara, s9).expect(200).json()["id"] == s9
    hidden = opened(cara, s4, "refund incident review")
    assert (hidden.status, hidden.problem) == (404, "not-found")  # the console says why (console/e2e/trace.spec.ts)
    unexplained = opened(cara, s4)  # without a reason either: a lead reads no older session of another member
    assert (unexplained.status, unexplained.problem) == (404, "not-found")
    assert len(world.journal("ida", "access.member_history_read")) == 1  # Cara's attempt records no read
