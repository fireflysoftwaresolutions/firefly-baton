"""``/v1/handoffs`` over HTTP: the eight operations send their commands and queries on pyfly's buses, every answer
validates against contracts/openapi.yaml, an idempotency key replays the first answer, the read answers its ETag,
and the refusals carry the contract's problem slugs and members."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, replace

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import encode
from baton_server.handoffs.adapters.web.controller import HandoffController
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
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.unit.coordination.builders import PROJECT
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
CALLERS = {"ana": ANA, "ben": BEN, "ben-console": BEN_CONSOLE, "cai": CAI, "dia": DIA, "reader": READER, "admin": ADMIN}


@dataclass
class Web:
    client: PyFlyTestClient
    world: World


@pytest.fixture
async def web() -> AsyncIterator[Web]:
    world = World()
    bodies = HandoffBodies(
        world.references, world.people, world.items, world.coordination, world.claims.journal, world.clock
    )
    overrides = {HandoffService: world.service, HandoffBodies: bodies}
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


async def test_a_claim_of_someone_else_is_refused_with_claim_no_longer_held(web: Web) -> None:
    web.world.live(BEN, "claude-code")
    bens = await web.world.claim(BEN, "docs/**")
    body = to_ben(claims=[{"claim": encode("clm", bens.claim.id), "fencing_token": bens.claim.fencing_token}])
    body["receiver"] = {"kind": "member", "member": encode("mbr", member(CAI))}
    refused = web.client.post("/v1/handoffs", json=body, headers=bearer("ana"))
    assert answer(refused, "createHandoff", 409)["slug"] == "claim-no-longer-held"
    assert web.world.claims.store.rows[bens.claim.id].carried_by_handoff_id is None, "Ben's claim is not carried"
