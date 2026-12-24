"""``baton-server admins add`` after a restore whose only active admin is a member erased after the restored moment:
the operator makes another active person an admin, journaled as ``system`` with the operator's reason, so the erasure
can deactivate that admin again; never while another admin could do it in the console."""

import argparse
import contextlib
import io
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.identity.adapters import admin_command
from baton_server.identity.application.restore import RestoreAdmins
from baton_server.identity.domain.organization import MemberKind, MemberStatus
from baton_server.journal.domain.entries import Entry
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Conflict, ValidationFailed
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.identity.fakes import active_member
from packages.server.tests.unit.identity.test_identity_access import BEA, Directory
from packages.server.tests.unit.identity.test_identity_services import ANA, ORG
from packages.server.tests.unit.shared.clock import START

REASON = "the only admin's erasure after the restore of 22 December"
CAT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000c0c0")


def only_ana_is_admin() -> Directory:
    world = Directory()
    world.state.members[ANA].org_role = OrgRole.ADMIN
    world.state.members[BEA].org_role = OrgRole.MEMBER
    return world


def role_entries(world: Directory) -> list[Entry]:
    return [
        entry
        for chain in world.journal_store.entries_by_chain.values()
        for entry in chain
        if entry.type == "member.role_changed"
    ]


async def test_another_active_person_becomes_admin_journaled_as_system_with_the_operators_reason() -> None:
    world = only_ana_is_admin()

    assert await world.member_service.add_admin_after_restore(ORG, BEA, REASON) is True

    assert world.state.members[BEA].org_role is OrgRole.ADMIN
    (entry,) = role_entries(world)
    assert (entry.subject_id, entry.payload) == (str(BEA), {"org_role": "admin"})
    assert (entry.attribution.trust, entry.attribution.member_id) == (TrustLevel.SYSTEM, None)
    (text,) = [world.journal_store.texts[stored.id] for stored in entry.texts]
    assert (text.field, text.body, text.author_member_id) == ("reason", REASON, None)


async def test_an_organization_with_two_active_admins_is_refused_as_the_console_can_do_it() -> None:
    world = only_ana_is_admin()
    world.state.members[BEA].org_role = OrgRole.ADMIN
    world.state.members[CAT] = active_member(ORG, CAT, START)

    with pytest.raises(Conflict, match="other active admin"):
        await world.member_service.add_admin_after_restore(ORG, CAT, REASON)

    assert world.state.members[CAT].org_role is OrgRole.MEMBER
    assert role_entries(world) == []


@pytest.mark.parametrize(
    "change",
    [
        {"status": MemberStatus.DEACTIVATED},
        {"status": MemberStatus.ERASED},
        {"kind": MemberKind.PLACEHOLDER},
    ],
)
async def test_only_an_active_person_can_be_made_admin(change: dict[str, object]) -> None:
    world = only_ana_is_admin()
    for name, value in change.items():
        setattr(world.state.members[BEA], name, value)

    with pytest.raises(ValidationFailed, match="active person"):
        await world.member_service.add_admin_after_restore(ORG, BEA, REASON)

    assert world.state.members[BEA].org_role is OrgRole.MEMBER
    assert role_entries(world) == []


async def test_an_admin_already_is_left_as_is() -> None:
    world = only_ana_is_admin()

    assert await world.member_service.add_admin_after_restore(ORG, ANA, REASON) is False

    assert role_entries(world) == []


async def test_a_reason_too_short_to_explain_the_change_is_refused() -> None:
    world = only_ana_is_admin()

    with pytest.raises(ValidationFailed, match="reason"):
        await world.member_service.add_admin_after_restore(ORG, BEA, "restore")

    assert world.state.members[BEA].org_role is OrgRole.MEMBER


class CannedAdmins:
    def __init__(self, answer: bool | Exception) -> None:
        self.answer = answer
        self.given: list[tuple[uuid.UUID, uuid.UUID, str]] = []

    async def add(self, org_id: uuid.UUID, member_id: uuid.UUID, reason: str) -> bool:
        self.given.append((org_id, member_id, reason))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def run(organization: str, member: str, reason: str, answer: bool | Exception) -> tuple[int, str, str, list[Any]]:
    admins = CannedAdmins(answer)

    class Beans:
        def get_bean(self, bean_type: type[Any]) -> Any:
            assert bean_type is RestoreAdmins
            return admins

    @contextlib.asynccontextmanager
    async def start() -> AsyncIterator[Beans]:
        yield Beans()

    out, err = io.StringIO(), io.StringIO()
    arguments = argparse.Namespace(organization=organization, member=member, reason=reason)
    code = admin_command.command(arguments, start=start, out=out, err=err)
    return code, out.getvalue(), err.getvalue(), admins.given


@pytest.mark.parametrize(
    ("organization", "member"), [(encode("org", ORG), encode("mbr", BEA)), (str(ORG), str(BEA))], ids=["typeid", "uuid"]
)
def test_the_command_takes_the_ids_reapply_prints_or_psqls_uuids_and_exits_0(organization: str, member: str) -> None:
    code, out, err, given = run(organization, member, REASON, True)

    assert (code, err, given) == (0, "", [(ORG, BEA, REASON)])
    assert out == f"admin added: member {encode('mbr', BEA)} of organization {encode('org', ORG)}\n"


def test_the_command_says_a_member_is_an_admin_already_and_exits_0() -> None:
    code, out, _, _ = run(encode("org", ORG), encode("mbr", BEA), REASON, False)

    assert code == 0
    assert out.startswith("already an admin: member ")


def test_the_command_exits_1_with_the_refusal() -> None:
    refusal = ValidationFailed("An admin is an active person.", errors=[("/member", "not an active person")])

    code, out, err, _ = run(encode("org", ORG), encode("mbr", BEA), REASON, refusal)

    assert (code, out) == (1, "")
    assert err == "baton-server admins add: refused: An admin is an active person.\n"


@pytest.mark.parametrize(
    ("organization", "member", "reason"),
    [
        ("acme", encode("mbr", BEA), REASON),
        (encode("org", ORG), encode("org", BEA), REASON),
        (encode("org", ORG), encode("mbr", BEA), "restore"),
    ],
    ids=["organization", "member-prefix", "reason"],
)
def test_the_command_refuses_what_it_cannot_read_and_starts_nothing(
    organization: str, member: str, reason: str
) -> None:
    code, out, err, given = run(organization, member, reason, True)

    assert (code, out, given) == (2, "", [])
    assert err.startswith("baton-server admins add: ")
