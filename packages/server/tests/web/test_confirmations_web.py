"""The device CLI's person confirmations over HTTP (ADR 0047, D169): the CLI bugbash's capacity change with the device
token changes nothing until the person approves it in the console, then the same request with the same key and
``X-Baton-Confirmation`` runs once; the three confirmation operations answer by their contract, only a console
session approves, and every answer validates against contracts/openapi.yaml."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import AsyncIterator, Collection, Sequence
from dataclasses import dataclass
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import decode, encode
from baton_server.identity.adapters.web.auth import AuthController
from baton_server.identity.adapters.web.directory import MemberController
from baton_server.identity.application.api import IdentityApi
from baton_server.identity.application.confirmations import PersonConfirmationService
from baton_server.identity.application.handlers import (
    ApprovePersonConfirmationHandler,
    DeclinePersonConfirmationHandler,
    GetMemberHandler,
    GetPersonConfirmationHandler,
    SetMemberWorkHandler,
)
from baton_server.identity.application.people import MemberService
from baton_server.identity.application.ports import ConsoleSessionStore
from baton_server.identity.application.work_profiles import WorkProfileService
from baton_server.identity.domain.confirmations import ConfirmationState, Name, PersonConfirmation
from baton_server.identity.domain.devices import Device, DeviceKind
from baton_server.identity.domain.tokens import TokenKind
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.confirmations import PersonConfirmationGate
from baton_server.shared.kernel.idempotency import IdempotencyGate
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.web.as_of import StateReads
from baton_server.shared.web.security import marked
from packages.server.tests.unit.identity.fakes import Devices
from packages.server.tests.unit.identity.test_identity_access import BEA
from packages.server.tests.unit.identity.test_work_profiles import Profiles
from packages.server.tests.unit.shared.clock import START
from packages.server.tests.unit.shared.transactions import memory_transactions
from packages.server.tests.web.support import MemoryIdempotency, answer, bearer, web_client
from packages.server.tests.web.test_identity_teams_web import Directory, Positions

FRESH = dt.timedelta(minutes=1)
LAPTOP = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000d1")


class MemoryConfirmations:
    """``person_confirmations``' conditional changes over a dict, with the world's clock as the database's."""

    def __init__(self, world: Profiles) -> None:
        self._world = world
        self.rows: dict[uuid.UUID, PersonConfirmation] = {}

    def _now(self) -> dt.datetime:
        return self._world.clock.current

    async def add(self, confirmation: PersonConfirmation) -> None:
        self.rows[confirmation.id] = dataclasses.replace(confirmation, created_at=self._now())

    async def get(self, org_id: uuid.UUID, confirmation_id: uuid.UUID) -> PersonConfirmation | None:
        return self.rows.get(confirmation_id)

    lock = get

    async def count_pending(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        return len(await self.pending_of(org_id, member_id))

    async def pending_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[PersonConfirmation]:
        return [
            row
            for row in self.rows.values()
            if row.member_id == member_id and row.state is ConfirmationState.PENDING and row.expires_at > self._now()
        ]

    async def decide(
        self, org_id: uuid.UUID, confirmation_id: uuid.UUID, *, approved: bool
    ) -> PersonConfirmation | None:
        row = self.rows.get(confirmation_id)
        if row is None or row.state is not ConfirmationState.PENDING or row.expires_at <= self._now():
            return None
        state = ConfirmationState.APPROVED if approved else ConfirmationState.DECLINED
        self.rows[confirmation_id] = dataclasses.replace(row, state=state, decided_at=self._now())
        return self.rows[confirmation_id]

    async def use(self, org_id: uuid.UUID, confirmation_id: uuid.UUID) -> bool:
        row = self.rows.get(confirmation_id)
        if row is None or row.state is not ConfirmationState.APPROVED or row.expires_at <= self._now():
            return False
        self.rows[confirmation_id] = dataclasses.replace(row, state=ConfirmationState.USED, used_at=self._now())
        return True


class LiveConsoleSessions:
    """Every console session of the test is live."""

    async def get(self, org_id: uuid.UUID, session_id: uuid.UUID) -> object:
        return object()


@dataclass
class Web:
    client: PyFlyTestClient
    world: Profiles
    confirmations: MemoryConfirmations


class MemberNames:
    """A confirmation summary's names as the world's members know them: member ids read as names, every other id
    stays."""

    def __init__(self, members: Any) -> None:
        self._members = members

    async def of(self, principal: Principal, ids: Collection[str]) -> dict[str, Name]:
        wanted = {decode(value, "mbr"): value for value in ids if value.startswith("mbr_")}
        found = await self._members.display_names(principal.org_id, list(wanted)) if wanted else {}
        return {wanted[member_id]: Name(name) for member_id, name in found.items() if member_id in wanted}


@pytest.fixture
async def web() -> AsyncIterator[Web]:
    with memory_transactions():
        world = Profiles()
    console = world.as_member(BEA, world.state.members[BEA].org_role, signed_in=FRESH)
    device = dataclasses.replace(
        console, console_session_id=None, token_id=uuid.uuid4(), token_kind=TokenKind.DEVICE.value, device_id=LAPTOP
    )
    world.state.devices[LAPTOP] = Device(
        org_id=console.org_id, id=LAPTOP, kind=DeviceKind.LOCAL, name="bea-laptop", created_at=START, member_id=BEA
    )
    confirmations = MemoryConfirmations(world)
    service = PersonConfirmationService(
        confirmations, MemberNames(world.members), Devices(world.state), world.journal, world.clock
    )
    callers = {
        "bea-console": console,
        "bea-device": device,
        "bea-other-device": dataclasses.replace(device, token_id=uuid.uuid4(), device_id=uuid.uuid4()),
    }
    beans = (
        AuthController,
        MemberController,
        GetMemberHandler,
        SetMemberWorkHandler,
        GetPersonConfirmationHandler,
        ApprovePersonConfirmationHandler,
        DeclinePersonConfirmationHandler,
    )
    overrides: dict[type, Any] = {
        MemberService: world.member_service,
        WorkProfileService: world.profiles,
        PersonConfirmationService: service,
        PersonConfirmationGate: service,
        ConsoleSessionStore: LiveConsoleSessions(),
        IdentityApi: Directory(world),
        IdempotencyGate: MemoryIdempotency(),
        StateReads: StateReads(Journal(world.journal_store, world.clock, positions=Positions())),
    }
    async with web_client(*beans, callers=callers, overrides=overrides) as client:
        yield Web(client, world, confirmations)


WORK_PROFILE = f"/v1/members/{encode('mbr', BEA)}/work-profile"
CAPACITY = {"capacity": 8, "base_version": 1}


def set_capacity(web: Web, caller: str, *, key: str = "cap-1", confirmation: str | None = None, **body: Any) -> Any:
    headers: dict[str, str] = {"Idempotency-Key": key}
    if confirmation is not None:
        headers["X-Baton-Confirmation"] = confirmation
    return web.client.put(WORK_PROFILE, headers=bearer(caller, **headers), json=body or CAPACITY)


def confirmation_of(response: Any) -> str:
    problem = answer(response, "setMemberWork", 403)
    assert problem["slug"] == "person-confirmation-required"
    return str(problem["confirmation"]["id"])


def test_the_capacity_change_with_the_device_token_waits_for_the_person_then_runs_once(web: Web) -> None:
    refused = set_capacity(web, "bea-device")
    pcf = confirmation_of(refused)
    problem = refused.json()
    assert problem["confirmation"]["console_path"] == f"/confirm/{pcf}"
    assert web.world.state.members[BEA].capacity == 5  # nothing changed

    pending = answer(web.client.get(f"/v1/auth/confirmations/{pcf}", headers=bearer("bea-device")),
                     "getPersonConfirmation", 200)  # fmt: skip
    assert (pending["state"], pending["operation"], pending["device"]["name"]) == (
        "pending",
        "setMemberWork",
        "bea-laptop",
    )
    assert pending["summary"] == "Set the capacity and capabilities of «Bea». Sets base_version to 1; capacity to 8."
    assert pending["used_at"] is None
    assert pending["other_pending"] == 0

    from_device = web.client.post(
        f"/v1/auth/confirmations/{pcf}:approve", headers=bearer("bea-device", **{"Idempotency-Key": "a-0"})
    )
    assert answer(from_device, "approvePersonConfirmation", 403)["slug"] == "forbidden"  # an agent cannot approve
    approved = web.client.post(
        f"/v1/auth/confirmations/{pcf}:approve", headers=bearer("bea-console", **{"Idempotency-Key": "a-1"})
    )
    assert answer(approved, "approvePersonConfirmation", 200)["state"] == "approved"

    done = set_capacity(web, "bea-device", confirmation=pcf)  # the same key: the refusal stored nothing under it
    assert answer(done, "setMemberWork", 200)["capacity"] == 8
    used = answer(web.client.get(f"/v1/auth/confirmations/{pcf}", headers=bearer("bea-console")),
                  "getPersonConfirmation", 200)  # fmt: skip
    assert used["state"] == "used"
    assert used["used_at"] is not None
    assert [t for t in web.world.journaled() if t.startswith("person_confirmation.")] == [
        "person_confirmation.requested",
        "person_confirmation.approved",
        "person_confirmation.used",
    ]


def test_an_approval_never_serves_another_body_another_device_or_a_second_request(web: Web) -> None:
    pcf = confirmation_of(set_capacity(web, "bea-device"))
    web.client.post(
        f"/v1/auth/confirmations/{pcf}:approve", headers=bearer("bea-console", **{"Idempotency-Key": "a-1"})
    )

    other_body = set_capacity(web, "bea-device", key="cap-2", confirmation=pcf, capacity=40, base_version=1)
    assert confirmation_of(other_body) != pcf
    other_device = set_capacity(web, "bea-other-device", key="cap-3", confirmation=pcf)
    assert confirmation_of(other_device) != pcf
    assert web.world.state.members[BEA].capacity == 5
    answer(set_capacity(web, "bea-device", confirmation=pcf), "setMemberWork", 200)
    again = set_capacity(web, "bea-device", key="cap-4", confirmation=pcf, capacity=9, base_version=2)
    assert confirmation_of(again) != pcf  # used once


def test_an_approval_lapses_after_five_minutes_by_the_servers_clock(web: Web) -> None:
    pcf = confirmation_of(set_capacity(web, "bea-device"))
    web.client.post(
        f"/v1/auth/confirmations/{pcf}:approve", headers=bearer("bea-console", **{"Idempotency-Key": "a-1"})
    )
    web.world.clock.advance(minutes=5)

    lapsed = set_capacity(web, "bea-device", confirmation=pcf)

    assert confirmation_of(lapsed) != pcf
    seen = answer(
        web.client.get(f"/v1/auth/confirmations/{pcf}", headers=bearer("bea-console")), "getPersonConfirmation", 200
    )
    assert seen["state"] == "expired"


def test_the_asking_device_declines_and_any_other_device_reads_nothing(web: Web) -> None:
    pcf = confirmation_of(set_capacity(web, "bea-device"))
    confirmation_of(set_capacity(web, "bea-device", key="cap-2", capacity=7, base_version=1))

    elsewhere = web.client.get(f"/v1/auth/confirmations/{pcf}", headers=bearer("bea-other-device"))
    assert answer(elsewhere, "getPersonConfirmation", 404)["slug"] == "not-found"
    seen = answer(
        web.client.get(f"/v1/auth/confirmations/{pcf}", headers=bearer("bea-console")), "getPersonConfirmation", 200
    )
    assert seen["other_pending"] == 1
    declined = web.client.post(
        f"/v1/auth/confirmations/{pcf}:decline", headers=bearer("bea-device", **{"Idempotency-Key": "d-1"})
    )
    assert answer(declined, "declinePersonConfirmation", 200)["state"] == "declined"
    twice = web.client.post(
        f"/v1/auth/confirmations/{pcf}:approve", headers=bearer("bea-console", **{"Idempotency-Key": "a-2"})
    )
    assert answer(twice, "approvePersonConfirmation", 409)["slug"] == "transition-not-allowed"


def test_the_sixth_pending_confirmation_is_rate_limited(web: Web) -> None:
    for index in range(5):
        confirmation_of(set_capacity(web, "bea-device", key=f"cap-{index}", capacity=index + 1, base_version=1))

    sixth = set_capacity(web, "bea-device", key="cap-6", capacity=6, base_version=1)

    assert answer(sixth, "setMemberWork", 429)["slug"] == "rate-limited"


def test_a_console_session_sets_capacity_without_a_confirmation(web: Web) -> None:
    assert answer(set_capacity(web, "bea-console"), "setMemberWork", 200)["capacity"] == 8
    assert web.confirmations.rows == {}
    assert not marked(
        web.world.as_member(BEA, web.world.state.members[BEA].org_role, signed_in=FRESH), "PUT", WORK_PROFILE
    ).confirmation_required
