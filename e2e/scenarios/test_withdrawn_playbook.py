"""A run on a withdrawn playbook version keeps running on it; new starts go to the version that fixes it (R49.2,
R48.4, D114).

AC-281: two runs follow version 2 of "vendor due diligence"; version 3 is published and version 2 withdrawn for it.
The running run's steps close, start and reopen as version 2 defines them, and the run says it follows version 2,
withdrawn and fixed by version 3. Ana's start naming version 2 is refused with 422 naming version 3; Ben's start
naming no version is pinned to version 3.

The criterion's playbook is a project playbook Lea publishes from the console; a project playbook needs a console
sign-in under 15 minutes old, so here the organization's admin publishes it as an organization playbook, which
withdraws and pins the same way (withdrawSchemaVersion, D114). Each run of the scenario names its own playbook, so a
rerun on the shared Acme starts from version 1, and every run it starts is ended afterwards.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from e2e.harness import processes
from e2e.harness.api import Api
from e2e.harness.server import BatonServer, ServerSettings
from e2e.harness.world import Acme, Project, Seat
from e2e.scenarios.steps import start_session

REASON = "Vendor due diligence now checks the vendor's security before references"
KEYS = ("scope", "questionnaire", "financials", "legal", "references", "approve")
# Version 2 calls step 5 "Check references"; version 3 renames it, so a reopened step shows which version made it.
V2_STEP5, V3_STEP5 = "Check references", "Check references and security"


def due_diligence(step5: str) -> dict[str, Any]:
    """Six steps in a row; step 6 approves the vendor or rejects it back to step 5."""
    names = ["Scope the review", "Send the questionnaire", "Read the financials", "Read the contracts", step5]
    steps: list[dict[str, Any]] = []
    for index, key in enumerate(KEYS[:-1]):
        steps.append(
            {
                "key": key,
                "name": names[index],
                "performer": {"role": "contributor"},
                "optional": False,
                "instances": "one",
                "entry_criteria": [],
                "inputs": [],
                "results": [],
                "checks": [],
                "approvals": [],
                "exit_criteria": [],
                "outcomes": ["done"],
                "transitions": [{"on": "done", "to": KEYS[index + 1]}],
            }
        )
    steps.append(
        {
            "key": "approve",
            "name": "Approve the vendor",
            "performer": {"role": "contributor"},
            "optional": False,
            "instances": "one",
            "entry_criteria": [],
            "inputs": [],
            "results": [],
            "checks": [],
            "approvals": [],
            "exit_criteria": [],
            "outcomes": ["approved", "rejected"],
            "transitions": [{"on": "approved", "to": "end"}, {"on": "rejected", "to": "references"}],
        }
    )
    return {
        "title": "Vendor due diligence",
        "description": "Review a vendor before signing.",
        "item_type": None,
        "inputs": [],
        "start": "scope",
        "steps": steps,
    }


@pytest.fixture
def runs(acme: Acme) -> Iterator[list[str]]:
    """The runs a scenario starts; each one still running is ended afterwards, so the shared Acme keeps none."""
    started: list[str] = []
    yield started
    console = acme.members["lea"].api  # a maintainer of the project ends anyone's run
    for run_id in started:
        if console.call("getRun", path={"runId": run_id}).expect(200).json()["state"] == "running":
            console.call("endRun", path={"runId": run_id}, body={"reason": "The scenario is over now"}).expect(200)


def start(seat: Seat, project: Project, name: str, member_id: str, **version: int) -> Any:
    return seat.api.call(
        "startPlaybookRun",
        path={"namespace": "org", "name": name},
        body={
            "project": project.id,
            "session": start_session(seat, project=project),
            "assignments": {key: {"member": member_id} for key in KEYS},
            **version,
        },
    )


def step(console: Api, run_id: str, key: str) -> dict[str, Any]:
    found = list(console.call("getRun", path={"runId": run_id}).expect(200).json()["steps"])
    return next(one for one in found if one["definition_key"] == key)


def move(console: Api, run_id: str, key: str, event: str, **fields: Any) -> dict[str, Any]:
    path = {"runId": run_id, "stepId": step(console, run_id, key)["id"]}
    return dict(console.call("transitionStep", path=path, body={"event": event, **fields}).expect(200).json())


def closed(console: Api, run_id: str, key: str, outcome: str = "done") -> dict[str, Any]:
    return move(console, run_id, key, "close", glyph="✓", text=f"{key} is finished", outcome=outcome)


@pytest.fixture
def second_replica(baton_settings: ServerSettings, artifacts: Path) -> Iterator[BatonServer]:
    """Another server process on the same database, started for this scenario: it has read no playbook version yet."""
    settings = replace(baton_settings, port=processes.free_port())
    with BatonServer(settings, log=artifacts / "replica-withdrawn-playbook.log") as replica:
        yield replica


def on_replica(console: Api, replica: BatonServer) -> Api:
    """The same console sign-in, sent to another replica: the browser's cookies hold for every port of the host."""
    return Api(replica.url, console.token, console.csrf, console.forwarded_for, console.client, console.contract)


@pytest.mark.criteria("AC-281")
def test_a_run_on_a_withdrawn_version_keeps_it_and_new_starts_go_to_the_fixed_version(
    acme: Acme, ana: Seat, ben: Seat, runs: list[str], second_replica: BatonServer
) -> None:
    """Starting the runs reads version 2 on the suite's server, which may keep it; every read and move after the
    withdrawal goes to a replica that never read it, so each must find the withdrawn version in the database."""
    omar, console = acme.admin.api, acme.members["ana"].api
    name = f"vendor-due-diligence-{uuid.uuid4().hex[:8]}"
    versions = {"kind": "playbook", "name": name}
    first = omar.call(
        "publishSchemaVersion", path=versions, body={"document": due_diligence(V2_STEP5), "reason": REASON}
    )
    second = (
        omar.call(
            "publishSchemaVersion",
            path=versions,
            body={"document": due_diligence(V2_STEP5), "reason": REASON, "based_on": first.expect(201).json()["ref"]},
        )
        .expect(201)
        .json()
    )
    project, ana_id, ben_id = acme.project(), acme.members["ana"].id, acme.members["ben"].id
    running = [start(ana, project, name, ana_id, version=2).expect(201).json() for _ in range(2)]
    runs.extend(run["id"] for run in running)
    run = running[0]["id"]

    third = (
        omar.call(
            "publishSchemaVersion",
            path=versions,
            body={"document": due_diligence(V3_STEP5), "reason": REASON, "based_on": second["ref"]},
        )
        .expect(201)
        .json()
    )
    omar.call(
        "withdrawSchemaVersion",
        path={**versions, "version": "2"},
        body={"fixed_by": third["ref"], "reason": REASON},
    ).expect(200)
    console = on_replica(console, second_replica)

    for key in KEYS[:3]:
        move(console, run, key, "start")
        closed(console, run, key)
    move(console, run, "legal", "start")
    closed(console, run, "legal")
    assert move(console, run, "references", "start")["state"] == "running"
    closed(console, run, "references")
    move(console, run, "approve", "start")
    closed(console, run, "approve", outcome="rejected")

    reopened = step(console, run, "references")
    assert (reopened["state"], reopened["name"]) == ("pending", V2_STEP5), reopened
    assert step(console, run, "approve")["state"] != "running"
    read = console.call("getRun", path={"runId": run}).expect(200).json()
    assert (read["state"], read["playbook"]) == ("running", second["ref"])
    assert read["playbook_withdrawn_by"] == third["ref"]
    other = console.call("getRun", path={"runId": running[1]["id"]}).expect(200).json()
    assert (other["playbook"], other["playbook_withdrawn_by"]) == (second["ref"], third["ref"])

    refused = start(ana, project, name, ana_id, version=2)
    assert (refused.status, refused.problem) == (422, "schema-withdrawn"), refused.body
    assert refused.json()["fixed_by"] == third["ref"]
    assert f"use {third['ref']}" in refused.json()["detail"], refused.body

    bens = start(ben, project, name, ben_id).expect(201).json()
    runs.append(bens["id"])
    assert bens["playbook"] == third["ref"] == f"org:playbook/{name}@3"
    assert step(console, bens["id"], "references")["name"] == V3_STEP5
