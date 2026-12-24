"""The admins' ask to merge an import's placeholder (D511): while a placeholder from an import is not merged, each
active admin has one Inbox item about it, "A placeholder from an import waits to be merged"; merging it ends the ask,
and the ask follows who is an admin. The inbox reads it from identity's own journal entries."""

import datetime as dt
import uuid
from collections.abc import Collection, Mapping

import pytest

from baton_protocol.ids import encode
from baton_server.identity.application.imports import ImportIdentities
from baton_server.identity.application.people import record
from baton_server.identity.domain.events import MemberDeactivated, MemberDeactivatedWithoutHandoff
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus
from baton_server.inbox.application.asks import StandingAsks
from baton_server.inbox.application.placeholder_asks import PlaceholderAsks
from baton_server.inbox.domain.inbox import InboxItem, InboxKind
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import TransitionNotAllowed
from baton_server.shared.kernel.events import ChainRef, DomainEvent
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Surface
from packages.server.tests.unit.identity.fakes import Devices, Members, MemoryIdentity
from packages.server.tests.unit.inbox.fakes import MemoryInbox
from packages.server.tests.unit.portfolio.fakes import journal

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")
CARL = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000c0c0")
DANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000d0d0")
T0 = dt.datetime(2026, 12, 1, 9, 0, tzinfo=dt.UTC)
WAITS = "A placeholder from an import waits to be merged"


def person(member_id: uuid.UUID, role: OrgRole) -> Member:
    return Member(
        org_id=ORG,
        id=member_id,
        kind=MemberKind.PERSON,
        status=MemberStatus.ACTIVE,
        org_role=role,
        display_name=str(member_id)[-4:],
        created_at=T0,
    )


def admin() -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=ALL_SCOPES,
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=ANA,
        org_role=OrgRole.ADMIN,
    )


class People:
    """Identity's ``people_roles``: each active person's organization role."""

    def __init__(self, state: MemoryIdentity) -> None:
        self.state = state

    async def people_roles(self, org_id: uuid.UUID) -> Mapping[uuid.UUID, OrgRole]:
        return {m.id: m.org_role for m in self.state.members.values() if m.kind is MemberKind.PERSON and m.active}

    async def waiting(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> frozenset[uuid.UUID]:
        """Identity's ``members``: those not merged, deactivated or erased."""
        gone = (MemberStatus.DEACTIVATED, MemberStatus.ERASED)
        return frozenset(i for i in member_ids if i in self.state.members and self.state.members[i].status not in gone)


class Placeholders:
    def __init__(self) -> None:
        self.state = MemoryIdentity()
        self.members = Members(self.state)
        self.journal, self.memory, self.clock = journal()
        self.inbox = MemoryInbox()
        self.asks = PlaceholderAsks(StandingAsks(self.inbox, self.clock), self.inbox, People(self.state))
        self.journal.add_observer(self.asks)
        self.imports = ImportIdentities(self.members, Devices(self.state), self.journal, self.clock)
        for member_id, role in ((ANA, OrgRole.ADMIN), (BEN, OrgRole.ADMIN), (CARL, OrgRole.MEMBER)):
            self.state.members[member_id] = person(member_id, role)

    async def imported(self, identity: str = "ana@old-mac") -> Member:
        resolved = await self.imports.resolve(admin(), [identity], {})
        return self.state.members[resolved[identity].member_id]

    def asked(self, placeholder: Member) -> list[tuple[uuid.UUID, str, dt.datetime]]:
        ref = f"placeholder:{encode('mbr', placeholder.id)}"
        return sorted(
            (item.member_id, item.summary, item.created_at)
            for item in self.inbox.rows.values()
            if (item.ref_type, item.ref_id) == ("placeholder", ref) and not item.done
        )

    def admins_asked(self, placeholder: Member) -> set[uuid.UUID]:
        return {member_id for member_id, _, _ in self.asked(placeholder)}

    async def entry(self, type: str, subject_id: uuid.UUID, subject_type: str = "member", **payload: object) -> None:
        """One identity entry, recorded as identity records it (its observers see it in the same call)."""
        event = DomainEvent(type, subject_type, subject_id, dict(payload))
        await self.journal.record(ORG, ChainRef.organization(ORG), [event], admin().attribution())

    async def change_role(self, member_id: uuid.UUID, role: OrgRole) -> None:
        member = self.state.members[member_id]
        events = member.change_role(role, active_admins=await self.members.count_active_admins(ORG))
        await record(self.journal, admin(), events)


@pytest.fixture
def placeholders() -> Placeholders:
    return Placeholders()


def test_a_placeholder_ask_offers_only_open_and_refuses_a_persons_done() -> None:
    item = InboxItem.new(
        org_id=ORG,
        member_id=ANA,
        kind=InboxKind.NOTICE,
        ref_type="placeholder",
        ref_id="placeholder:mbr_01jfb0q4z6x8n2m4k6h8g0f2d4",
        summary=WAITS,
        project_id=None,
        now=T0,
    )
    assert item.actions() == ["open"]
    with pytest.raises(TransitionNotAllowed):
        item.mark_done(T0)


async def test_an_imported_placeholder_asks_every_active_admin_once(placeholders: Placeholders) -> None:
    found = await placeholders.imported()
    assert found.kind is MemberKind.PLACEHOLDER
    now = placeholders.clock.current
    assert placeholders.asked(found) == [(ANA, WAITS, now), (BEN, WAITS, now)]
    assert {item.project_id for item in placeholders.inbox.rows.values()} == {None}


async def test_merging_the_placeholder_ends_its_ask(placeholders: Placeholders) -> None:
    found = await placeholders.imported()
    assert placeholders.admins_asked(found) == {ANA, BEN}
    await record(placeholders.journal, admin(), found.merge_into(placeholders.state.members[CARL]))
    assert placeholders.asked(found) == []


async def test_the_ask_follows_who_is_an_admin(placeholders: Placeholders) -> None:
    found = await placeholders.imported()
    placeholders.clock.advance(hours=2)
    await placeholders.change_role(CARL, OrgRole.ADMIN)
    assert placeholders.admins_asked(found) == {ANA, BEN, CARL}
    assert {since for _, _, since in placeholders.asked(found)} == {found.created_at}  # still since the import
    await placeholders.change_role(BEN, OrgRole.MEMBER)
    assert placeholders.admins_asked(found) == {ANA, CARL}
    placeholders.state.members[CARL].status = MemberStatus.DEACTIVATED
    await placeholders.asks.on_member_deactivated(MemberDeactivated(ORG, CARL, ANA, uuid.uuid4()))
    assert placeholders.admins_asked(found) == {ANA}


async def test_an_admin_deactivated_again_after_a_restore_with_no_successor_is_asked_nothing(
    placeholders: Placeholders,
) -> None:
    found = await placeholders.imported()
    placeholders.state.members[BEN].status = MemberStatus.DEACTIVATED
    await placeholders.asks.on_member_deactivated_without_handoff(MemberDeactivatedWithoutHandoff(ORG, BEN))
    assert placeholders.admins_asked(found) == {ANA}


async def test_entries_about_neither_a_placeholder_nor_an_admin_ask_nothing(placeholders: Placeholders) -> None:
    unrelated = [
        DomainEvent("member.joined", "member", CARL, {"via": "invitation"}),
        DomainEvent("member.profile_changed", "member", CARL, {"changed": ["display_name"]}),
        DomainEvent("item.created", "item", uuid.uuid4(), {}),
    ]
    await placeholders.journal.record(ORG, ChainRef.organization(ORG), unrelated, admin().attribution())
    assert placeholders.inbox.rows == {}
    found = await placeholders.imported()
    assert placeholders.admins_asked(found) == {ANA, BEN}


async def test_a_replayed_import_entry_keeps_one_item_per_admin(placeholders: Placeholders) -> None:
    found = await placeholders.imported()
    chains = placeholders.memory.entries_by_chain.values()
    (joined,) = [entry for entries in chains for entry in entries if entry.type == "member.joined"]
    await placeholders.asks.observe([joined])
    await placeholders.asks.observe([joined])
    assert placeholders.admins_asked(found) == {ANA, BEN}
    assert len(placeholders.inbox.rows) == 2


async def test_an_admin_who_joins_by_an_invitation_or_a_sign_in_is_asked(placeholders: Placeholders) -> None:
    found = await placeholders.imported()
    placeholders.state.members[DANA] = person(DANA, OrgRole.ADMIN)
    await placeholders.entry("member.joined", DANA, via="invitation")
    assert placeholders.admins_asked(found) == {ANA, BEN, DANA}
    placeholders.state.members[CARL].org_role = OrgRole.ADMIN  # an admin by the organization's sign-in
    await placeholders.entry("member.joined", CARL, via="sign_in")
    assert placeholders.admins_asked(found) == {ANA, BEN, CARL, DANA}


async def test_erasing_the_placeholder_ends_its_ask_and_an_erased_admin_is_asked_no_more(
    placeholders: Placeholders,
) -> None:
    found, other = await placeholders.imported(), await placeholders.imported("raj@old-desktop")
    placeholders.state.members[BEN].status = MemberStatus.ERASED
    await placeholders.entry("member.erased", BEN, pseudonym_no=1, texts_erased=0)
    assert (placeholders.admins_asked(found), placeholders.admins_asked(other)) == ({ANA}, {ANA})
    found.status = MemberStatus.ERASED
    await placeholders.entry("member.erased", found.id, pseudonym_no=2, texts_erased=0)
    assert placeholders.asked(found) == []
    assert placeholders.admins_asked(other) == {ANA}


async def test_a_replayed_import_entry_after_the_merge_brings_no_ask_back(placeholders: Placeholders) -> None:
    found = await placeholders.imported()
    chains = placeholders.memory.entries_by_chain.values()
    (joined,) = [entry for entries in chains for entry in entries if entry.type == "member.joined"]
    await record(placeholders.journal, admin(), found.merge_into(placeholders.state.members[CARL]))
    await placeholders.asks.observe([joined])
    assert placeholders.asked(found) == []


async def test_a_reactivated_admin_is_asked_again_in_the_asks_own_words(placeholders: Placeholders) -> None:
    found = await placeholders.imported()
    placeholders.state.members[BEN].status = MemberStatus.DEACTIVATED
    await placeholders.asks.on_member_deactivated(MemberDeactivated(ORG, BEN, ANA, uuid.uuid4()))
    assert placeholders.admins_asked(found) == {ANA}
    placeholders.clock.advance(hours=1)
    placeholders.state.members[BEN].status = MemberStatus.ACTIVE
    await placeholders.entry("member.reactivated", BEN)
    assert placeholders.asked(found) == [(ANA, WAITS, found.created_at), (BEN, WAITS, found.created_at)]


async def test_a_role_change_restates_every_open_ask_with_its_own_summary(placeholders: Placeholders) -> None:
    found = await placeholders.imported()
    placeholders.clock.advance(hours=1)
    await placeholders.change_role(CARL, OrgRole.ADMIN)
    assert {summary for _, summary, _ in placeholders.asked(found)} == {WAITS}
    assert placeholders.admins_asked(found) == {ANA, BEN, CARL}


async def test_an_ask_of_another_kind_in_the_group_is_left_as_it_is(placeholders: Placeholders) -> None:
    await placeholders.imported()
    lessons = InboxItem.new(
        org_id=ORG,
        member_id=CARL,
        kind=InboxKind.NOTICE,
        ref_type="lessons",
        ref_id="lessons:prj_01jfb0q4z6x8n2m4k6h8g0f2d4",
        summary="Confirm 2 agent lessons for Payments",
        project_id=None,
        now=T0,
        group_key="placeholder-asks",
    )
    await placeholders.inbox.add(lessons)
    await placeholders.change_role(BEN, OrgRole.MEMBER)
    about = [item for item in placeholders.inbox.rows.values() if item.ref_id == lessons.ref_id]
    assert [(item.member_id, item.ref_type, item.summary, item.done) for item in about] == [
        (CARL, "lessons", "Confirm 2 agent lessons for Payments", False)
    ]


async def test_an_entry_of_a_member_type_about_another_subject_changes_nothing(placeholders: Placeholders) -> None:
    found = await placeholders.imported()
    await placeholders.entry("member.merged", found.id, subject_type="team", into=str(CARL))
    await placeholders.entry("member.erased", found.id, subject_type="team")
    assert placeholders.admins_asked(found) == {ANA, BEN}
