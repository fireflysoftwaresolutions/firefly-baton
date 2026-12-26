"""devkit-import identities as members and devices (ADR 0015, R32.3, G-2, D125) against in-memory ports."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from baton_protocol.ids import encode
from baton_server.identity.application.authentication import console_principal
from baton_server.identity.application.imports import IdentityMapping, ImportIdentities
from baton_server.identity.domain.console import ConsoleSession
from baton_server.identity.domain.organization import MemberKind, MemberStatus
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.principal import OrgRole, Principal
from packages.server.tests.unit.identity.fakes import Devices, Members, MemoryIdentity, active_member
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import START, FixedClock
from packages.server.tests.unit.shared.transactions import active_transactions

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")
ANA_LAPTOP = "ana@ana-mbp"
STRANGER = "dev@build-07"


class World:
    def __init__(self) -> None:
        self.state = MemoryIdentity()
        self.clock = FixedClock()
        self.transactions = active_transactions()
        self.store = MemoryJournal()
        journal = Journal(self.store, self.clock, reader=self.store, texts=self.store, text_writer=self.store)
        for member_id, name in ((ANA, "Ana Lima"), (BEA, "Bea Ruiz")):
            member = active_member(ORG, member_id, START)
            member.display_name = name
            self.state.members[member_id] = member
        self.imports = ImportIdentities(Members(self.state), Devices(self.state), journal, self.clock)

    def caller(self, member_id: uuid.UUID, role: OrgRole, *, signed_in: dt.timedelta) -> Principal:
        session, _, _ = ConsoleSession.open(
            org_id=ORG,
            session_id=uuid.uuid4(),
            member_id=member_id,
            baton_session_id=uuid.uuid4(),
            now=self.clock.current,
            auth_time=self.clock.current - signed_in,
        )
        self.state.members[member_id].org_role = role
        return console_principal(session, role)

    def entries(self) -> list[tuple[str, dict[str, object], TrustLevel]]:
        return [
            (entry.type, dict(entry.payload), entry.attribution.trust)
            for entries in self.store.entries_by_chain.values()
            for entry in entries
        ]


async def test_a_member_maps_their_own_identity_and_an_unmapped_one_becomes_a_placeholder() -> None:
    """AC-117 (in part: the placeholder is named "unmapped person 1", not "unmapped: <identity>"): An unknown
    identity becomes a placeholder."""
    world = World()
    ana = world.caller(ANA, OrgRole.MEMBER, signed_in=dt.timedelta(hours=3))

    resolved = await world.imports.resolve(
        ana, [ANA_LAPTOP, STRANGER], {ANA_LAPTOP: IdentityMapping(encode("mbr", ANA), "Ana's laptop")}
    )

    mapped, unmapped = resolved[ANA_LAPTOP], resolved[STRANGER]
    assert (mapped.member_id, mapped.placeholder) == (ANA, False)
    assert world.state.devices[mapped.device_id].name == "Ana's laptop"
    placeholder = world.state.members[unmapped.member_id]
    assert unmapped.placeholder is True
    assert (placeholder.kind, placeholder.display_name, placeholder.placeholder_identity) == (
        MemberKind.PLACEHOLDER,
        "unmapped person 1",
        STRANGER,
    )
    assert world.state.devices[unmapped.device_id].member_id == placeholder.id


async def test_a_second_import_finds_the_same_members_and_devices() -> None:
    """AC-116 (in part: no 0 new, 0 changed report): A second import changes nothing."""
    world = World()
    ana = world.caller(ANA, OrgRole.MEMBER, signed_in=dt.timedelta(hours=3))
    mapping = {ANA_LAPTOP: IdentityMapping("ana-lima")}
    first = await world.imports.resolve(ana, [ANA_LAPTOP, STRANGER], mapping)

    again = await world.imports.resolve(ana, [STRANGER, ANA_LAPTOP], mapping)

    assert again == first
    assert len(world.state.devices) == 2
    assert sum(member.kind is MemberKind.PLACEHOLDER for member in world.state.members.values()) == 1


async def test_the_identity_string_reaches_no_name_and_no_journal_payload() -> None:
    world = World()
    ana = world.caller(ANA, OrgRole.MEMBER, signed_in=dt.timedelta(hours=3))

    await world.imports.resolve(ana, [STRANGER, ANA_LAPTOP], {ANA_LAPTOP: IdentityMapping(encode("mbr", ANA))})

    entries = world.entries()
    assert sorted(kind for kind, _, _ in entries) == ["device.registered", "device.registered", "member.joined"]
    assert {trust for _, _, trust in entries} == {TrustLevel.IMPORTED}
    assert ("member.joined", {"via": "import"}, TrustLevel.IMPORTED) in entries
    for _, payload, _ in entries:
        assert STRANGER not in str(payload)
        assert ANA_LAPTOP not in str(payload)
    for device in world.state.devices.values():
        assert STRANGER not in device.name
        assert ANA_LAPTOP not in device.name
        assert device.install_id_hash is not None
        assert STRANGER.encode() not in device.install_id_hash


async def test_mapping_to_another_member_needs_an_admin_with_a_fresh_sign_in() -> None:
    world = World()
    to_bea = {ANA_LAPTOP: IdentityMapping(encode("mbr", BEA))}

    with pytest.raises(Forbidden):
        await world.imports.resolve(world.caller(ANA, OrgRole.MEMBER, signed_in=dt.timedelta(minutes=1)), [], to_bea)
    with pytest.raises(Forbidden):
        await world.imports.resolve(world.caller(ANA, OrgRole.ADMIN, signed_in=dt.timedelta(minutes=20)), [], to_bea)
    resolved = await world.imports.resolve(
        world.caller(ANA, OrgRole.ADMIN, signed_in=dt.timedelta(minutes=1)), [], to_bea
    )

    assert resolved[ANA_LAPTOP].member_id == BEA
    assert world.entries() != []


@pytest.mark.parametrize("reference", ["mbr_00000000000000000000000000", "nobody", "mbr_not-a-typeid"])
async def test_an_unknown_member_reference_is_not_found(reference: str) -> None:
    world = World()
    admin = world.caller(ANA, OrgRole.ADMIN, signed_in=dt.timedelta(minutes=1))

    with pytest.raises(NotFound):
        await world.imports.resolve(admin, [], {ANA_LAPTOP: IdentityMapping(reference)})


async def test_a_deactivated_member_is_no_mapping_target() -> None:
    world = World()
    admin = world.caller(ANA, OrgRole.ADMIN, signed_in=dt.timedelta(minutes=1))
    world.state.members[BEA].status = MemberStatus.DEACTIVATED

    with pytest.raises(NotFound):
        await world.imports.resolve(admin, [], {ANA_LAPTOP: IdentityMapping(encode("mbr", BEA))})


@pytest.mark.parametrize("identity", ["", "   ", "x" * 256])
async def test_an_identity_string_outside_its_bounds_is_refused(identity: str) -> None:
    world = World()
    ana = world.caller(ANA, OrgRole.MEMBER, signed_in=dt.timedelta(hours=3))

    with pytest.raises(ValidationFailed):
        await world.imports.resolve(ana, [identity], {})
    assert world.entries() == []
