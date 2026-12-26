"""Teams, capacity and away periods over HTTP (ADR 0045): the controllers, buses and command gateway against the
in-memory identity; every answer validates against contracts/openapi.yaml."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import AsyncIterator, Collection
from dataclasses import dataclass

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.identity.adapters.web.directory import MemberController, TeamController
from baton_server.identity.application.api import IdentityApi
from baton_server.identity.application.handlers import (
    AddAwayPeriodHandler,
    AddTeamMemberHandler,
    GetMemberHandler,
    GetTeamHandler,
    ListAwayPeriodsHandler,
    RemoveTeamMemberHandler,
    SetMemberWorkHandler,
    UpdateTeamHandler,
)
from baton_server.identity.application.people import MemberService
from baton_server.identity.application.references import References
from baton_server.identity.application.teams import TeamService
from baton_server.identity.application.work_profiles import WorkProfileService
from baton_server.identity.domain.events import TeamMemberLowered
from baton_server.identity.domain.tokens import TokenKind
from baton_server.journal.application.api import AsOf, Journal, JournalExtent
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.idempotency import IdempotencyGate
from baton_server.shared.kernel.principal import Surface
from baton_server.shared.persistence.positions import AsOfRefused
from baton_server.shared.web.as_of import StateReads
from packages.server.tests.unit.identity.test_identity_access import BEA
from packages.server.tests.unit.identity.test_identity_services import ANA
from packages.server.tests.unit.identity.test_work_profiles import CARL, DORA, TODAY, Profiles
from packages.server.tests.unit.shared.clock import START
from packages.server.tests.unit.shared.transactions import memory_transactions
from packages.server.tests.web.support import MemoryIdempotency, answer, bearer, web_client

FRESH = dt.timedelta(minutes=1)


class Directory:
    """``IdentityApi.references`` over the world's members."""

    def __init__(self, world: Profiles) -> None:
        self._world = world

    async def references(self, org_id: uuid.UUID, *, members: Collection[uuid.UUID] = (), **_: object) -> References:
        return References(members={m: self._world.state.members[m] for m in members if m in self._world.state.members})


class Positions:
    """The journal's positions: the head is 9; positions 1 to 9 committed one minute apart from START."""

    HEAD = 9

    async def commit_position(self) -> int:
        raise AssertionError("a read commits no position")

    async def head(self, org_id: uuid.UUID) -> int:
        return self.HEAD

    async def extent(self, org_id: uuid.UUID) -> JournalExtent:
        return JournalExtent(self.HEAD, 1, START + dt.timedelta(minutes=1))

    async def resolve(self, org_id: uuid.UUID, as_of: int | dt.datetime) -> AsOf:
        if isinstance(as_of, int):
            if as_of > self.HEAD:
                raise AsOfRefused("past the head", slug=ProblemType.AS_OF_IN_FUTURE)
            return AsOf(as_of, START + dt.timedelta(minutes=as_of), self.HEAD)
        minutes = int((as_of - START).total_seconds() // 60)
        return AsOf(minutes, START + dt.timedelta(minutes=minutes), self.HEAD)


@dataclass
class Web:
    client: PyFlyTestClient
    world: Profiles


@pytest.fixture
async def web() -> AsyncIterator[Web]:
    with memory_transactions():
        world = Profiles()
    lead = world.as_member(ANA, world.state.members[ANA].org_role, signed_in=FRESH)
    agent = dataclasses.replace(
        world.as_member(BEA, world.state.members[BEA].org_role, signed_in=FRESH),
        console_session_id=None,
        token_kind=TokenKind.SESSION.value,
        trust=TrustLevel.DEVICE_HOOK,
        surface=Surface.LOCAL,
    )
    callers = {
        "ana": lead,
        "bea": world.as_member(BEA, world.state.members[BEA].org_role, signed_in=FRESH),
        "bea-agent": agent,
        "carl": world.as_member(CARL, world.state.members[CARL].org_role, signed_in=FRESH),
        "dora": world.as_member(DORA, world.state.members[DORA].org_role, signed_in=FRESH),
    }
    beans = (
        TeamController,
        MemberController,
        GetTeamHandler,
        UpdateTeamHandler,
        RemoveTeamMemberHandler,
        AddTeamMemberHandler,
        GetMemberHandler,
        SetMemberWorkHandler,
        ListAwayPeriodsHandler,
        AddAwayPeriodHandler,
    )
    overrides = {
        TeamService: world.team_service,
        MemberService: world.member_service,
        WorkProfileService: world.profiles,
        IdentityApi: Directory(world),
        IdempotencyGate: MemoryIdempotency(),
        StateReads: StateReads(Journal(world.journal_store, world.clock, positions=Positions())),
    }
    async with web_client(*beans, callers=callers, overrides=overrides) as client:
        yield Web(client, world)


def _team(web: Web) -> str:
    return encode("team", web.world.team.id)


def test_a_removal_without_a_reason_answers_422_and_with_one_204(web: Web) -> None:
    path = f"/v1/teams/{_team(web)}/members/{encode('mbr', BEA)}"

    refused = web.client.delete(path, headers=bearer("ana", **{"Idempotency-Key": "r-1"}))
    answer(refused, "removeTeamMember", 422)
    # httpx's delete() sends no body: the request goes through the wrapped client's request()
    raw = web.client._client.request(
        "DELETE",
        path,
        headers=bearer("ana", **{"Idempotency-Key": "r-2"}),
        json={"reason": "moved to the data team", "work_to": encode("mbr", ANA)},
    )
    removed = PyFlyTestClient._wrap(raw)

    assert answer(removed, "removeTeamMember", 204) is None
    assert (web.world.team.id, BEA) not in web.world.state.memberships


def test_a_member_made_a_viewer_names_who_takes_the_work_and_why(web: Web) -> None:
    path = f"/v1/teams/{_team(web)}/members/{encode('mbr', BEA)}"
    lowered: list[TeamMemberLowered] = []

    async def capture(fact: TeamMemberLowered) -> None:
        lowered.append(fact)

    web.world.facts.subscribe(TeamMemberLowered, capture)

    body = {"role": "viewer", "reason": "follows the study from the data team", "work_to": encode("mbr", CARL)}
    response = web.client.put(path, headers=bearer("ana", **{"Idempotency-Key": "v-1"}), json=body)

    assert answer(response, "addTeamMember", 200)["role"] == "viewer"
    (fact,) = lowered
    assert (fact.member_id, fact.work_to, fact.reason_given) == (BEA, CARL, True)
    refused = web.client.put(
        path, headers=bearer("ana", **{"Idempotency-Key": "v-2"}), json={"role": "viewer", "work_to": "mbr_x"}
    )
    answer(refused, "addTeamMember", 422)


def test_a_lead_renames_the_team_with_the_read_scope(web: Web) -> None:
    response = web.client.patch(
        f"/v1/teams/{_team(web)}",
        headers=bearer("ana", **{"Idempotency-Key": "t-1", "If-Match": '"1"'}),
        json={"name": "Desk research"},
    )

    assert answer(response, "updateTeam", 200)["name"] == "Desk research"


def test_a_person_sets_their_work_profile_and_their_agent_cannot(web: Web) -> None:
    path = f"/v1/members/{encode('mbr', BEA)}/work-profile"

    mine = web.client.put(
        path,
        headers=bearer("bea", **{"Idempotency-Key": "w-1"}),
        json={"capacity": 8, "capabilities": ["writing"], "base_version": 1},
    )
    refused = web.client.put(
        path, headers=bearer("bea-agent", **{"Idempotency-Key": "w-2"}), json={"capacity": 20, "base_version": 2}
    )

    body = answer(mine, "setMemberWork", 200)
    assert (body["capacity"], body["capabilities"]) == (8, ["writing"])
    problem = answer(refused, "setMemberWork", 403)
    assert problem["type"].endswith("person-required")
    assert web.world.state.members[BEA].capacity == 8


def test_away_dates_reach_who_shares_a_project_and_the_note_only_the_person_and_their_lead(web: Web) -> None:
    path = f"/v1/members/{encode('mbr', BEA)}/away-periods"
    created = web.client.post(
        path,
        headers=bearer("bea", **{"Idempotency-Key": "a-1"}),
        json={"starts_on": TODAY.isoformat(), "ends_on": (TODAY + dt.timedelta(days=2)).isoformat(), "note": "leave"},
    )
    added = answer(created, "addAwayPeriod", 201)

    as_lead = answer(web.client.get(path, headers=bearer("ana")), "listAwayPeriods", 200)
    as_sharer = answer(web.client.get(path, headers=bearer("carl")), "listAwayPeriods", 200)
    hidden = web.client.get(path, headers=bearer("dora"))
    member = answer(web.client.get(f"/v1/members/{encode('mbr', BEA)}", headers=bearer("carl")), "getMember", 200)

    assert added["note"]["text"] == "leave"
    assert [p["note"]["text"] for p in as_lead["items"]] == ["leave"]
    assert [p["note"] for p in as_sharer["items"]] == [None]
    answer(hidden, "listAwayPeriods", 404)
    assert member["availability"] == {
        "away": True,
        "until": (TODAY + dt.timedelta(days=2)).isoformat(),
        "next": None,
    }
    assert "capabilities" not in member


def test_a_current_read_answers_the_head_it_saw_and_reads_the_present(web: Web) -> None:
    response = web.client.get(f"/v1/teams/{_team(web)}", headers=bearer("ana"))

    answer(response, "getTeam", 200)
    assert response.headers["baton-journal-position"] == "9"
    assert "baton-as-of" not in response.headers
    assert web.world.state.moments == []


def test_a_read_as_of_a_position_or_a_time_reads_that_moment_and_says_so(web: Web) -> None:
    by_position = web.client.get(f"/v1/members/{encode('mbr', BEA)}?as_of=4", headers=bearer("ana"))
    by_time = web.client.get(f"/v1/teams/{_team(web)}?as_of=2026-12-21T10:06:30Z", headers=bearer("ana"))

    answer(by_position, "getMember", 200)
    answer(by_time, "getTeam", 200)
    assert (by_position.headers["baton-journal-position"], by_position.headers["baton-as-of"]) == (
        "4",
        "2026-12-21T10:04:00.000000Z",
    )
    assert by_time.headers["baton-journal-position"] == "6"
    assert {moment.position for moment in web.world.state.moments} == {4, 6}


def test_as_of_that_is_neither_a_position_nor_a_time_or_past_the_head_answers_422(web: Web) -> None:
    malformed = web.client.get(f"/v1/teams/{_team(web)}?as_of=yesterday", headers=bearer("ana"))
    future = web.client.get(f"/v1/teams/{_team(web)}?as_of=10", headers=bearer("ana"))

    answer(malformed, "getTeam", 422)
    assert answer(future, "getTeam", 422)["type"].endswith("as-of-in-future")
    assert web.world.state.moments == []
