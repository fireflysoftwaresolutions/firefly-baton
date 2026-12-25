"""``reassignStep`` over HTTP (R52.8, D807): the run's owner, signed in to the console, gives the step her ended
session left unverified to Ben with a reason, and it stays unverified with its last checkpoint, now his. Every
answer, problems included, is checked against contracts/openapi.yaml.

The work is a market study (a question about fees on instant payouts), on the built-in playbook."""

import dataclasses
import uuid
from collections.abc import AsyncIterator, Collection
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import decode, encode
from baton_server.identity.application.confirmations import PersonConfirmationService
from baton_server.identity.domain.confirmations import ConfirmationState, Name
from baton_server.identity.domain.devices import Device
from baton_server.shared.kernel.confirmations import PersonConfirmationGate
from baton_server.shared.kernel.principal import OrgRole, Principal
from packages.server.tests.unit.execution.slices import (
    EXECUTION_BEANS,
    HOOK_BEANS,
    Slice,
    console_caller,
    device_caller,
    member,
)
from packages.server.tests.web.support import answer, bearer, web_client
from packages.server.tests.web.test_confirmations_web import MemoryConfirmations
from packages.server.tests.web.test_registry import catalog, web
from packages.server.tests.web.test_runs_playbooks import move, session_of, start, step

__all__ = ["catalog", "web"]  # the registry over HTTP, with this release's built-ins loaded

CALLERS = {
    **{name: device_caller(name) for name in ("ana", "ben")},
    "ana-console": console_caller("ana", OrgRole.MEMBER),  # a device token's write waits for a confirmation
}
REASON = "Ana is out this week; Ben has the figures"


@pytest.fixture
def world() -> Slice:
    return Slice()


@pytest.fixture
async def client(world: Slice) -> AsyncIterator[PyFlyTestClient]:
    async with web_client(*EXECUTION_BEANS, *HOOK_BEANS, callers=CALLERS, overrides=world.overrides()) as started:
        yield started


def unverified(client: PyFlyTestClient) -> tuple[dict[str, Any], dict[str, Any]]:
    """Ana's market study, whose first step her ended session left unverified; the run carried into her next
    session. The run and the step as she reads them."""
    session = session_of(client)
    run = answer(start(client, session), "startPlaybookRun", 201)
    answer(move(client, run, "frame", "start"), "transitionStep", 200)
    answer(client.post(f"/v1/sessions/{session}:end", json={"reason": "cli"}, headers=bearer("ana")), "endSession", 202)
    fresh = session_of(client, host="host-2")
    answer(client.post(f"/v1/runs/{run['id']}:carry", json={"session": fresh}, headers=bearer("ana")), "carryRun", 200)
    read = answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200)
    return read, step(read, "frame")


def reassign(client: PyFlyTestClient, run: dict[str, Any], stopped: dict[str, Any], body: dict[str, Any]) -> Any:
    path = f"/v1/runs/{run['id']}/steps/{stopped['id']}:reassign"
    return client.post(path, json=body, headers=bearer("ana-console"))


def test_an_unverified_step_goes_to_ben_with_its_last_checkpoint(client: PyFlyTestClient) -> None:
    run, stopped = unverified(client)
    ben = encode("mbr", member("ben"))
    body = {"assignee_member": ben, "reason": REASON, "base_version": stopped["version"]}
    reassigned = answer(reassign(client, run, stopped, body), "reassignStep", 200)
    assert reassigned["assignee"]["member"]["id"] == ben
    assert reassigned["state"] == "unverified"
    assert reassigned["last_checkpoint"]["id"] == stopped["last_checkpoint"]["id"]
    assert reassigned["version"] == stopped["version"] + 1


@pytest.mark.parametrize(
    ("body", "pointer"),
    [
        ({"assignee_member": encode("mbr", member("ben"))}, "/reason"),
        ({"assignee_agent": encode("mbr", member("ben")), "reason": REASON}, "/assignee_agent"),
        ({"assignee_member": encode("mbr", uuid.uuid4()), "reason": REASON}, "/assignee_member"),
        ({"assignee_team": encode("team", uuid.uuid4()), "reason": REASON}, "/assignee_team"),
        ({"assignee_agent": encode("agt", uuid.uuid4()), "reason": REASON}, "/assignee_agent"),
    ],
)
def test_a_reassignment_without_a_reason_or_with_a_wrong_holder_is_refused(
    client: PyFlyTestClient, body: dict[str, Any], pointer: str
) -> None:
    run, stopped = unverified(client)
    refused = answer(reassign(client, run, stopped, body), "reassignStep", 422)
    assert pointer in {error["pointer"] for error in refused["errors"]}


def test_a_step_nobody_holds_is_reassigned_with_a_reason_of_ten_characters_too(client: PyFlyTestClient) -> None:
    """The rule asks for a reason only when the step changes hands; reassignStep always does (R52.8)."""
    run, _ = unverified(client)
    free = next(found for found in run["steps"] if found["assignee"] is None)
    body = {"assignee_member": encode("mbr", member("ben")), "reason": "too short"}
    refused = answer(reassign(client, run, free, body), "reassignStep", 422)
    assert "/reason" in {error["pointer"] for error in refused["errors"]}


def test_a_reassignment_names_exactly_one_holder(client: PyFlyTestClient) -> None:
    run, stopped = unverified(client)
    both = {"assignee_member": encode("mbr", member("ben")), "assignee_agent": encode("agt", member("ben"))}
    refused = answer(reassign(client, run, stopped, {**both, "reason": REASON}), "reassignStep", 422)
    assert refused["slug"] == "validation"
    read = answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200)
    assert step(read, "frame")["assignee"] == stopped["assignee"]


class SliceNames:
    """A confirmation summary's names as the slice's identity knows them: its members' names; every other id stays."""

    def __init__(self, world: Slice) -> None:
        self._world = world

    async def of(self, principal: Principal, ids: Collection[str]) -> dict[str, Name]:
        members = {decode(value, "mbr"): value for value in ids if value.startswith("mbr_")}
        return {
            value: Name(self._world.identity.names[found])
            for found, value in members.items()
            if found in self._world.identity.names
        }


class SliceDevices:
    def __init__(self, world: Slice) -> None:
        self._world = world

    async def get(self, org_id: uuid.UUID, device_id: uuid.UUID, *, moment: Any = None) -> Device | None:
        return self._world.identity.known_devices.get(device_id)


@pytest.fixture
async def confirming(world: Slice) -> AsyncIterator[tuple[PyFlyTestClient, MemoryConfirmations]]:
    """The slice with identity's person confirmations as the gate of a device token's writes (ADR 0047)."""
    confirmations = MemoryConfirmations(world)  # pyright: ignore[reportArgumentType] - it reads only the clock
    gate = PersonConfirmationService(
        confirmations,
        SliceNames(world),
        SliceDevices(world),  # pyright: ignore[reportArgumentType]
        world.journal,
        world.clock,
    )
    overrides = {**world.overrides(), PersonConfirmationGate: gate}
    async with web_client(*EXECUTION_BEANS, *HOOK_BEANS, callers=CALLERS, overrides=overrides) as started:
        yield started, confirmations


def test_a_device_tokens_reassignment_waits_for_the_persons_confirmation_then_runs(
    confirming: tuple[PyFlyTestClient, MemoryConfirmations], world: Slice
) -> None:
    client, confirmations = confirming
    run, stopped = unverified(client)
    ben = encode("mbr", member("ben"))
    body = {"assignee_member": ben, "reason": REASON, "base_version": stopped["version"]}
    path = f"/v1/runs/{run['id']}/steps/{stopped['id']}:reassign"

    refused = answer(client.post(path, json=body, headers=bearer("ana")), "reassignStep", 403)
    assert refused["slug"] == "person-confirmation-required"
    kept = step(answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200), "frame")
    assert (kept["assignee"], kept["version"]) == (stopped["assignee"], stopped["version"])

    pcf = str(refused["confirmation"]["id"])
    pending = confirmations.rows[decode(pcf, "pcf")]  # Ana approves it in the console (test_confirmations_web)
    confirmations.rows[pending.id] = dataclasses.replace(
        pending, state=ConfirmationState.APPROVED, decided_at=world.clock.current
    )
    confirmed = bearer("ana", **{"X-Baton-Confirmation": pcf})
    reassigned = answer(client.post(path, json=body, headers=confirmed), "reassignStep", 200)
    assert (reassigned["assignee"]["member"]["id"], reassigned["version"]) == (ben, stopped["version"] + 1)
