"""``/v1/handoffs`` over HTTP: the eight operations send their commands and queries on pyfly's buses, every answer
validates against contracts/openapi.yaml, an idempotency key replays the first answer, the read answers its ETag,
and the refusals carry the contract's problem slugs and members."""

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import encode
from baton_server.coordination.domain.events import CarriedClaimsReleased
from baton_server.handoffs.adapters.web.controller import HandoffController
from baton_server.handoffs.application.api import HandoffsApi
from baton_server.handoffs.application.bodies import HandoffBodies
from baton_server.handoffs.application.handlers import (
    AcceptHandoffHandler,
    AcknowledgeHandoffHandler,
    CreateHandoffHandler,
    DeclineHandoffHandler,
    DismissHandoffHandler,
    GetHandoffHandler,
    ListHandoffsHandler,
    WithdrawHandoffHandler,
)
from baton_server.handoffs.application.services import HandoffService
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.principal import Scope
from baton_server.shared.web.as_of import StateReads
from packages.server.tests.unit.coordination.builders import ORG, PROJECT
from packages.server.tests.unit.coordination.fakes import MemoryPositions
from packages.server.tests.unit.handoffs.world import (
    ADMIN,
    ANA,
    BEN,
    BEN_CONSOLE,
    CAI,
    DIA,
    TEAM,
    World,
    member,
    session,
)
from packages.server.tests.web.support import answer, bearer, web_client

BEANS = (
    HandoffController,
    CreateHandoffHandler,
    AcknowledgeHandoffHandler,
    AcceptHandoffHandler,
    DeclineHandoffHandler,
    WithdrawHandoffHandler,
    DismissHandoffHandler,
    GetHandoffHandler,
    ListHandoffsHandler,
)
READER = replace(BEN_CONSOLE, scopes=frozenset({Scope.READ}))
FIELD_STUDY = uuid.uuid5(uuid.NAMESPACE_URL, "project:field-study")
CALLERS = {"ana": ANA, "ben": BEN, "ben-console": BEN_CONSOLE, "cai": CAI, "dia": DIA, "reader": READER, "admin": ADMIN}


@dataclass
class Web:
    client: PyFlyTestClient
    world: World


def handoff_bodies(world: World) -> HandoffBodies:
    return HandoffBodies(
        world.references,
        world.people,
        world.items,
        world.coordination,
        world.claims.journal,
        world.clock,
        world.projects,
    )


@pytest.fixture
async def web() -> AsyncIterator[Web]:
    world = World()
    bodies = handoff_bodies(world)
    reads = StateReads(Journal(world.claims.journal_store, world.clock, positions=MemoryPositions()))
    overrides = {HandoffService: world.service, HandoffBodies: bodies, StateReads: reads}
    async with web_client(*BEANS, callers=CALLERS, overrides=overrides) as client:
        yield Web(client, world)


async def held_claim(web: Web, *patterns: str) -> dict[str, object]:
    result = await web.world.claim(ANA, *patterns)
    return {"claim": encode("clm", result.claim.id), "fencing_token": result.claim.fencing_token}


def to_ben(**extra: object) -> dict[str, object]:
    return {
        "receiver": {"kind": "member", "member": encode("mbr", member(BEN))},
        "context": {"next_steps": "finish the refund tests", "gotchas": ""},
    } | extra


async def test_a_proposal_answers_201_with_its_carried_claims_and_a_replay_answers_the_first_one(web: Web) -> None:
    body = to_ben(claims=[await held_claim(web, "src/api/**")], project=encode("prj", PROJECT))
    headers = bearer("ana", **{"Idempotency-Key": "h-1"})
    first = web.client.post("/v1/handoffs", json=body, headers=headers)
    created = answer(first, "createHandoff", 201)
    assert created["state"] == "proposed"
    assert created["claims"][0]["carried_by"] == created["id"]
    assert created["context"]["next_steps"]["framed"].startswith("[baton: text by Ana")
    assert created["context"]["gotchas"] is None, "an empty section is not written"
    assert created["expires_at"]["seconds_remaining"] == 16 * 3600
    again = web.client.post("/v1/handoffs", json=body, headers=headers)
    assert answer(again, "createHandoff", 201) == created
    assert again.headers["idempotency-replayed"] == "true"
    assert len(web.world.handoffs.rows) == 1


async def test_the_read_answers_the_handoffs_version_as_its_etag_and_hides_it_from_others(web: Web) -> None:
    created = answer(web.client.post("/v1/handoffs", json=to_ben(), headers=bearer("ana")), "createHandoff", 201)
    read = web.client.get(f"/v1/handoffs/{created['id']}", headers=bearer("ben"))
    assert answer(read, "getHandoff", 200)["receiver"]["member"]["display_name"] == "Ben"
    assert read.headers["etag"] == '"1"'
    assert answer(web.client.get(f"/v1/handoffs/{created['id']}", headers=bearer("dia")), "getHandoff", 404)
    unknown = web.client.get(f"/v1/handoffs/{encode('hof', PROJECT)}", headers=bearer("ben"))
    assert answer(unknown, "getHandoff", 404)["slug"] == "not-found"


async def test_as_of_reads_a_handoff_and_the_list_as_they_stood_then(web: Web) -> None:
    web.world.history.record(2)
    created = answer(web.client.post("/v1/handoffs", json=to_ben(), headers=bearer("ana")), "createHandoff", 201)
    web.world.history.record(3)
    accepted = web.client.post(f"/v1/handoffs/{created['id']}:accept", json={}, headers=bearer("ben"))
    assert answer(accepted, "acceptHandoff", 200)["state"] == "accepted"

    past = web.client.get(f"/v1/handoffs/{created['id']}", params={"as_of": "3"}, headers=bearer("ben"))
    assert answer(past, "getHandoff", 200)["state"] == "proposed"
    assert (past.headers["baton-as-of"], past.headers["baton-journal-position"]) == ("2026-12-21T10:03:00.000000Z", "3")
    listed = answer(web.client.get("/v1/handoffs", params={"as_of": "3"}, headers=bearer("ben")), "listHandoffs")
    assert [handoff["state"] for handoff in listed["items"]] == ["proposed"]
    before = web.client.get(f"/v1/handoffs/{created['id']}", params={"as_of": "2"}, headers=bearer("ben"))
    assert answer(before, "getHandoff", 404)["did_not_exist_as_of"] == "2026-12-21T10:02:00.000000Z"
    hidden = web.client.get(f"/v1/handoffs/{created['id']}", params={"as_of": "2"}, headers=bearer("dia"))
    assert "did_not_exist_as_of" not in answer(hidden, "getHandoff", 404)


async def test_a_console_admin_reads_another_members_handoff_with_the_access_reason_header(web: Web) -> None:
    created = answer(web.client.post("/v1/handoffs", json=to_ben(), headers=bearer("ana")), "createHandoff", 201)
    refused = web.client.get(f"/v1/handoffs/{created['id']}", headers=bearer("admin"))
    assert answer(refused, "getHandoff", 422)["slug"] == "reason-required"
    reason = "Reviewing%20the%20handover%20of%20the%20field%20study"
    read = web.client.get(f"/v1/handoffs/{created['id']}", headers=bearer("admin", **{"X-Baton-Access-Reason": reason}))
    assert answer(read, "getHandoff", 200)["id"] == created["id"]
    assert [entry.reason for entry in web.world.people.history_reads] == ["Reviewing the handover of the field study"]


async def test_accepting_moves_the_claims_to_the_callers_session_and_a_team_handoff_is_taken_once(web: Web) -> None:
    web.world.live(BEN, "claude-code")
    web.world.live(CAI, "codex")
    team: dict[str, object] = {
        "receiver": {"kind": "team", "team": encode("team", TEAM)},
        "context": {"current_state": "half done"},
        "claims": [await held_claim(web, "src/api/**")],
    }
    created = answer(web.client.post("/v1/handoffs", json=team, headers=bearer("ana")), "createHandoff", 201)
    accepted = web.client.post(f"/v1/handoffs/{created['id']}:accept", json={}, headers=bearer("ben"))
    body = answer(accepted, "acceptHandoff", 200)
    assert (body["state"], body["accepting_session"]) == ("accepted", encode("ses", session(BEN)))
    assert body["decided_by"]["display_name"] == "Ben"
    assert body["claims"][0]["state"] == "transferred"
    second = web.client.post(f"/v1/handoffs/{created['id']}:accept", json={}, headers=bearer("cai"))
    problem = answer(second, "acceptHandoff", 409)
    assert problem["slug"] == "already-accepted"
    assert problem["holder"]["member"]["display_name"] == "Ben", "AC-29: the other gets who took it"


async def test_a_named_session_that_is_not_eligible_answers_one_409_and_nothing_changes(web: Web) -> None:
    created = answer(
        web.client.post("/v1/handoffs", json=to_ben(claims=[await held_claim(web, "src/**")]), headers=bearer("ana")),
        "createHandoff",
        201,
    )
    refused = web.client.post(
        f"/v1/handoffs/{created['id']}:accept",
        json={"session": encode("ses", session(ANA))},
        headers=bearer("ben-console"),
    )
    assert answer(refused, "acceptHandoff", 409)["slug"] == "session-not-eligible"
    assert answer(web.client.get(f"/v1/handoffs/{created['id']}", headers=bearer("ana")), "getHandoff")["state"] == (
        "proposed"
    )


async def test_a_receiver_parks_on_purpose_but_not_beside_a_named_session(web: Web) -> None:
    created = answer(
        web.client.post("/v1/handoffs", json=to_ben(claims=[await held_claim(web, "src/**")]), headers=bearer("ana")),
        "createHandoff",
        201,
    )
    path = f"/v1/handoffs/{created['id']}:accept"
    both = web.client.post(path, json={"park": True, "session": encode("ses", session(ANA))}, headers=bearer("ben"))
    assert answer(both, "acceptHandoff", 422)["slug"] == "validation"
    parked = answer(web.client.post(path, json={"park": True}, headers=bearer("ben")), "acceptHandoff", 200)
    assert parked["state"] == "accepted"
    assert parked["accepting_session"] is None


async def test_a_decline_needs_a_reason_of_ten_characters_and_returns_the_claims(web: Web) -> None:
    created = answer(
        web.client.post("/v1/handoffs", json=to_ben(claims=[await held_claim(web, "src/a.py")]), headers=bearer("ana")),
        "createHandoff",
        201,
    )
    short = web.client.post(f"/v1/handoffs/{created['id']}:decline", json={"reason": "too busy"}, headers=bearer("ben"))
    assert answer(short, "declineHandoff", 422)["slug"] == "validation"
    declined = web.client.post(
        f"/v1/handoffs/{created['id']}:decline", json={"reason": "no time this week"}, headers=bearer("ben")
    )
    body = answer(declined, "declineHandoff", 200)
    assert (body["state"], body["decline_reason"]["text"]) == ("declined", "no time this week")
    assert body["claims"][0]["ended_reason"] == "returned"


async def test_only_the_sender_withdraws_and_a_withdrawn_handoff_cannot_be_dismissed(web: Web) -> None:
    created = answer(web.client.post("/v1/handoffs", json=to_ben(), headers=bearer("ana")), "createHandoff", 201)
    refused = web.client.post(f"/v1/handoffs/{created['id']}:withdraw", headers=bearer("ben"))
    assert answer(refused, "withdrawHandoff", 403)["slug"] == "forbidden"
    withdrawn = answer(
        web.client.post(f"/v1/handoffs/{created['id']}:withdraw", headers=bearer("ana")), "withdrawHandoff", 200
    )
    assert withdrawn["state"] == "withdrawn"
    late = web.client.post(f"/v1/handoffs/{created['id']}:accept", json={}, headers=bearer("ben"))
    problem = answer(late, "acceptHandoff", 409)
    assert (problem["slug"], problem["allowed_transitions"]) == ("transition-not-allowed", [])


async def test_the_receiver_acknowledges_then_accepts_then_dismisses_with_no_body(web: Web) -> None:
    created = answer(web.client.post("/v1/handoffs", json=to_ben(), headers=bearer("ana")), "createHandoff", 201)
    early = web.client.post(f"/v1/handoffs/{created['id']}:dismiss", headers=bearer("ben"))
    assert answer(early, "dismissHandoff", 409)["allowed_transitions"] == [
        "accept",
        "acknowledge",
        "decline",
        "expire",
        "withdraw",
    ]
    seen = answer(
        web.client.post(f"/v1/handoffs/{created['id']}:acknowledge", headers=bearer("ben")), "acknowledgeHandoff", 200
    )
    assert (seen["state"], seen["version"]) == ("acknowledged", 2)
    assert seen["acknowledged_at"] is not None
    web.client.post(f"/v1/handoffs/{created['id']}:accept", json={}, headers=bearer("ben-console"))
    dismissed = web.client.post(f"/v1/handoffs/{created['id']}:dismiss", headers=bearer("ben-console"))
    assert answer(dismissed, "dismissHandoff", 204) is None
    assert web.world.handoffs.rows[next(iter(web.world.handoffs.rows))].dismissed_at is not None


async def test_the_list_filters_by_direction_and_state_and_refuses_unknown_values(web: Web) -> None:
    answer(web.client.post("/v1/handoffs", json=to_ben(), headers=bearer("ana")), "createHandoff", 201)
    received = answer(web.client.get("/v1/handoffs?direction=received", headers=bearer("ben")), "listHandoffs")
    assert [item["state"] for item in received["items"]] == ["proposed"]
    assert received["next_cursor"] is None
    assert answer(web.client.get("/v1/handoffs?direction=sent", headers=bearer("ben")), "listHandoffs")["items"] == []
    accepted = answer(web.client.get("/v1/handoffs?state=accepted", headers=bearer("ben")), "listHandoffs")
    assert accepted["items"] == []
    pending = answer(web.client.get("/v1/handoffs?pending=true", headers=bearer("ana")), "listHandoffs")
    assert len(pending["items"]) == 1
    bad = web.client.get("/v1/handoffs?direction=sideways", headers=bearer("ben"))
    assert answer(bad, "listHandoffs", 422)["errors"][0]["pointer"] == "/query/direction"


async def test_a_reader_without_the_handoffs_scope_may_list_but_not_propose(web: Web) -> None:
    assert answer(web.client.get("/v1/handoffs", headers=bearer("reader")), "listHandoffs", 200)["items"] == []
    refused = web.client.post("/v1/handoffs", json=to_ben(), headers=bearer("reader"))
    assert answer(refused, "createHandoff", 403)["slug"] == "insufficient-scope"
    assert web.world.handoffs.rows == {}


async def test_a_claim_of_someone_else_is_unknown_to_the_sender(web: Web) -> None:
    """404 as for an id that names no claim (D699): no 409 tells Ana that Ben's claim exists."""
    web.world.live(BEN, "claude-code")
    bens = await web.world.claim(BEN, "docs/**")
    body = to_ben(claims=[{"claim": encode("clm", bens.claim.id), "fencing_token": bens.claim.fencing_token}])
    body["receiver"] = {"kind": "member", "member": encode("mbr", member(CAI))}
    refused = web.client.post("/v1/handoffs", json=body, headers=bearer("ana"))
    assert answer(refused, "createHandoff", 404)["slug"] == "not-found"
    assert web.world.claims.store.rows[bens.claim.id].carried_by_handoff_id is None, "Ben's claim is not carried"


def to_cai(held: dict[str, object], **extra: object) -> dict[str, object]:
    return to_ben(claims=[held], **extra) | {"receiver": {"kind": "member", "member": encode("mbr", member(CAI))}}


def refusal(problem: dict[str, object]) -> dict[str, object]:
    """A problem without its ``instance``, the one member each request answers anew."""
    return {key: value for key, value in problem.items() if key != "instance"}


async def unknown_claim_problem(web: Web) -> dict[str, object]:
    """The answer for an id that names no claim, which a claim the sender does not reach must not differ from."""
    nothing = {"claim": encode("clm", uuid.uuid5(uuid.NAMESPACE_URL, "claim:none")), "fencing_token": 1}
    unknown = web.client.post("/v1/handoffs", json=to_cai(nothing), headers=bearer("ana"))
    return refusal(answer(unknown, "createHandoff", 404))


async def test_a_wrong_token_on_someone_elses_claim_answers_404_and_never_the_claims_state(web: Web) -> None:
    """Reach is checked before the token (D699): a 409 with ``claim_state`` would tell Ana that Ben's claim exists."""
    web.world.live(BEN, "claude-code")
    bens = await web.world.claim(BEN, "docs/**")
    wrong = {"claim": encode("clm", bens.claim.id), "fencing_token": (bens.claim.fencing_token or 0) + 1}
    refused = web.client.post("/v1/handoffs", json=to_cai(wrong), headers=bearer("ana"))
    assert refusal(answer(refused, "createHandoff", 404)) == await unknown_claim_problem(web)
    assert web.world.handoffs.rows == {}, "nothing is proposed"
    assert web.world.claims.store.rows[bens.claim.id].carried_by_handoff_id is None


async def test_someone_elses_claim_under_another_project_answers_404_and_never_the_project_mismatch(web: Web) -> None:
    """Reach is checked before the project (D699): a 422 at ``/claims/0`` would tell Ana that Ben's claim exists and
    lies in another project than the one she names."""
    web.world.live(BEN, "claude-code")
    bens = await web.world.claim(BEN, "docs/**")
    web.world.projects.visible.add(FIELD_STUDY)
    held = {"claim": encode("clm", bens.claim.id), "fencing_token": bens.claim.fencing_token}
    refused = web.client.post(
        "/v1/handoffs", json=to_cai(held, project=encode("prj", FIELD_STUDY)), headers=bearer("ana")
    )
    assert refusal(answer(refused, "createHandoff", 404)) == await unknown_claim_problem(web)
    assert web.world.handoffs.rows == {}, "nothing is proposed"
    assert web.world.claims.store.rows[bens.claim.id].carried_by_handoff_id is None


async def test_a_party_who_lost_the_project_gets_no_hint_that_the_handoff_existed(web: Web) -> None:
    """ADR 0036 rule 5: the did_not_exist_as_of hint reaches only a reader who may see the handoff now."""
    web.world.history.record(2)
    body = to_ben(project=encode("prj", PROJECT))
    created = answer(web.client.post("/v1/handoffs", json=body, headers=bearer("ana")), "createHandoff", 201)
    web.world.projects.visible.discard(PROJECT)  # Ben no longer sees the project
    now = answer(web.client.get(f"/v1/handoffs/{created['id']}", headers=bearer("ben")), "getHandoff", 404)
    assert "did_not_exist_as_of" not in now
    before = web.client.get(f"/v1/handoffs/{created['id']}", params={"as_of": "2"}, headers=bearer("ben"))
    assert "did_not_exist_as_of" not in answer(before, "getHandoff", 404)


async def test_a_past_read_shows_the_handoffs_claims_as_they_stood_then(web: Web) -> None:
    held = await held_claim(web, "src/api/**")
    body = to_ben(claims=[held], project=encode("prj", PROJECT))
    created = answer(web.client.post("/v1/handoffs", json=body, headers=bearer("ana")), "createHandoff", 201)
    web.world.record(3)
    web.world.clock.advance(hours=2)
    accepted = web.client.post(f"/v1/handoffs/{created['id']}:accept", json={}, headers=bearer("ben"))
    answer(accepted, "acceptHandoff", 200)
    web.world.record(4)
    now = answer(web.client.get(f"/v1/handoffs/{created['id']}", headers=bearer("ana")), "getHandoff")
    past = web.client.get(f"/v1/handoffs/{created['id']}", params={"as_of": "3"}, headers=bearer("ana"))
    then = answer(past, "getHandoff")
    assert [claim["state"] for claim in now["claims"]] == ["transferred"]
    assert [(claim["state"], claim["carried_by"]) for claim in then["claims"]] == [("granted", created["id"])]
    moment = dt.datetime.fromisoformat(past.headers["baton-as-of"])
    expires = dt.datetime.fromisoformat(created["expires_at"]["at"])
    assert then["expires_at"]["seconds_remaining"] == int((expires - moment).total_seconds())


ANA_MBP = uuid.uuid5(uuid.NAMESPACE_URL, "device:ana-mbp")


async def test_a_handoff_keeps_naming_the_claims_a_revoked_device_released_in_state_released(web: Web) -> None:
    """ADR 0052 (D323, D356; AC-391): Ana hands Ben the two claims of her laptop's session, and her laptop is reported
    lost. The revocation releases them and they leave what the handoff carries, so an accept moves none, but getHandoff
    still names both, in state released with the revocation's reason: the receiver's Inbox row counts them among all
    the handoff carried ("All 2 claims released")."""
    web.world.claims.facts.subscribe(
        CarriedClaimsReleased, HandoffsApi(web.world.service, handoff_bodies(web.world)).on_carried_claims_released
    )
    held = [await web.world.claim(ANA, pattern) for pattern in ("report.md", "sales/2026-q4/**")]
    claims = [{"claim": encode("clm", one.claim.id), "fencing_token": one.claim.fencing_token} for one in held]
    body = to_ben(claims=claims, project=encode("prj", PROJECT))
    created = answer(web.client.post("/v1/handoffs", json=body, headers=bearer("ana")), "createHandoff", 201)

    await web.world.claims.service.end_session(
        ORG, session(ANA), reason="device_lost", attribution=ADMIN.attribution(), device_id=ANA_MBP
    )
    read = answer(web.client.get(f"/v1/handoffs/{created['id']}", headers=bearer("ben")), "getHandoff", 200)

    assert sorted((claim["id"], claim["state"], claim["ended_reason"]) for claim in read["claims"]) == sorted(
        (encode("clm", one.claim.id), "released", "device_lost") for one in held
    )
    assert (read["state"], read["version"]) == ("proposed", created["version"] + 1)
