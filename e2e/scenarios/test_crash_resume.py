"""A step an agent's crash interrupts is left unverified with its checkpoints, and Ana's next session resumes it
(R52.8, R52.7, EC-66).

The crash is a session that stops calling: no heartbeat, no end. Its quiet time passes by hand, on the database's
clock (``change_by_hand``, as the parked claim's end in test_parked_claims.py): its last heartbeat and its lease end
move into the past, and the server's own sweepers make it stale and expire its claim to the waiter; then its stale
time moves past the organization's stale timeout, and the sweeper ends it. The session is the scenario's own and ends,
so nothing of the shared world is left changed.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from baton_protocol import ids
from e2e.harness.api import Api
from e2e.harness.postgres import BatonDatabase
from e2e.harness.waiting import eventually
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import get_claim, kept_alive, release, start_session

ORDERS = {"namespace": "postgres://db.acme.example:5432", "name": "sales.orders"}
EXPIRY_SECONDS = 10.0  # a claim past its end is expired within 5 seconds (R4.4), and the sweeper runs each second
SWEEP_SECONDS = 10.0  # the session timers run every second (execution/application/jobs.py)


def orders_claim(api: Api, acme: Acme, session: str, *, wait: bool = False) -> dict[str, Any]:
    body = {
        "resource": {"kind": "dataset", "project": acme.project().id, "dataset": ORDERS},
        "mode": "exclusive",
        "session": session,
        "wait": wait,
    }
    return api.call("createClaim", body=body).expect(200).json()["claim"]


def session_state(api: Api, device: str, session: str) -> str:
    listed = api.call("listSessions", query={"device": device}).expect(200).json()["items"]
    return str({one["id"]: one["state"] for one in listed}[session])


def the_step(api: Api, run_id: str, step_id: str) -> dict[str, Any]:
    steps = api.call("getRun", path={"runId": run_id}).expect(200).json()["steps"]
    return next(one for one in steps if one["id"] == step_id)


@pytest.mark.criteria("AC-237")
def test_a_step_a_crash_interrupts_is_left_unverified_and_anas_next_session_resumes_it_from_its_checkpoint(
    acme: Acme, ana: Seat, ben: Seat, baton_database: BatonDatabase
) -> None:
    project, owner = acme.project(), acme.members["ana"].api
    codex = start_session(ana, host_kind="codex", project=project)
    body = {"goal": "Validate the orders data", "session": codex, "project": project.id}
    mine = {"name": "validate data", "assignee_member": acme.members["ana"].id}
    run = ana.api.call("startRun", body={**body, "steps": [mine]}).expect(201).json()
    try:
        step = run["steps"][0]
        path = {"runId": run["id"], "stepId": step["id"]}
        ana.api.call("transitionStep", path=path, body={"event": "start"}).expect(200)
        held = orders_claim(ana.api, acme, codex)
        noted = (
            ana.api.call(
                "postCheckpoint",
                path=path,
                body={"note": "Validated 3 of 5 tables; customers and refunds next", "session": codex},
            )
            .expect(201)
            .json()
        )

        bens = start_session(ben, project=project)
        with kept_alive(ben, bens):
            waiting = orders_claim(ben.api, acme, bens, wait=True)
            assert waiting["state"] == "waiting"

            # The crash: Codex stops calling. Its last heartbeat is two minutes old and its lease has run out.
            session_id = ids.decode(codex, "ses")
            baton_database.change_by_hand(
                "UPDATE baton.sessions SET last_heartbeat_at = now() - interval '2 minutes', "
                "last_activity_at = now() - interval '2 minutes', lease_end = now() - interval '1 second' "
                "WHERE id = $1 AND state <> 'ended'",
                session_id,
            )
            granted = eventually(
                lambda: (lambda now: now if now["state"] == "granted" else None)(get_claim(ben.api, waiting["id"])),
                timeout=EXPIRY_SECONDS,
                what="Ben's grant of sales.orders once the crashed session's claim expires",
            )
        expired = get_claim(owner, held["id"])
        assert (expired["state"], expired["ended_reason"]) == ("expired", "lease"), expired  # at its lease end
        device = ana.device.login.device_id
        eventually(
            lambda: True if session_state(owner, device, codex) == "stale" else None,
            timeout=SWEEP_SECONDS,
            what="the crashed session to go stale",
        )

        # Its stale time passes the organization's stale timeout, and the sweeper ends it.
        stale_end = int(owner.call("getMe").expect(200).json()["organization"]["stale_end_minutes"])
        baton_database.change_by_hand(
            "UPDATE baton.sessions SET stale_since = now() - make_interval(mins => $2) - interval '1 second' "
            "WHERE id = $1 AND state = 'stale'",
            session_id,
            stale_end,
        )
        eventually(
            lambda: True if session_state(owner, device, codex) == "ended" else None,
            timeout=SWEEP_SECONDS,
            what="the crashed session to end after the stale timeout",
        )
        stopped = the_step(owner, run["id"], step["id"])
        assert stopped["state"] == "unverified", stopped
        kept = ana.api.call("listStepCheckpoints", path=path).expect(200).json()["items"]
        assert noted["id"] in {one["id"] for one in kept}, kept  # the checkpoint of the step's progress stays
        last = max(kept, key=lambda one: (one["recorded_at"], one["id"]))

        # Ana's next session in the project: its briefing names the step, and resuming it starts from its checkpoint.
        started = (
            ana.api.call(
                "startSession",
                body={
                    "host_kind": "codex",
                    "host_session_id": f"{ana.device.name}-{uuid.uuid4()}",
                    "project": project.id,
                    "hooks": "active",
                },
            )
            .expect(201)
            .json()
        )
        fresh, text = str(started["session"]["id"]), str(started["briefing"]["text"])
        assert "Your unverified steps" in text, text
        assert f"step 1 validate data ({step['id']}), last checkpoint" in text, text
        ana.api.call("carryRun", path={"runId": run["id"]}, body={"session": fresh}).expect(200)
        resumed = (
            ana.api.call(
                "resumeStep",
                path=path,
                body={"session": fresh},
            )
            .expect(200)
            .json()
        )
        assert resumed["state"] == "running"

        release(ben.api, granted["id"], granted["fencing_token"])

        # The step was unverified with its last checkpoint, and resumed from it.
        assert stopped["last_checkpoint"] is not None, stopped
        assert stopped["last_checkpoint"]["id"] == last["id"], (stopped["last_checkpoint"], kept)
        assert resumed["last_checkpoint"]["id"] == last["id"]
    finally:  # the shared Acme keeps no open run of this scenario, whether it passed or not
        current = owner.call("getRun", path={"runId": run["id"]}).expect(200).json()
        ended = {"reason": "The scenario is over now", "base_version": current["version"]}
        owner.call("endRun", path={"runId": run["id"]}, body=ended).expect(200)
