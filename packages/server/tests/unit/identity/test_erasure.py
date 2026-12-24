"""Erasing a member from identity (ADR 0016, ADR 0036): pseudonyms, the rows that go, the texts and the history
function in one unit, and the entry that records it."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import cast

import pytest

from baton_server.identity.application.erasure import MemberErasure
from baton_server.identity.application.ports import (
    IdentityLinkRepository,
    LinkedVia,
    MemberIdentity,
    MemberIdentityRepository,
    ProviderTestStore,
    SignInPolicyRepository,
    UnlinkReason,
)
from baton_server.identity.domain.availability import AwayPeriod
from baton_server.identity.domain.devices import Device, DeviceKind
from baton_server.identity.domain.organization import MemberStatus
from baton_server.identity.domain.providers import identity_key
from baton_server.identity.domain.teams import Invitation
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.errors import NotFound, TransitionNotAllowed
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.identity.fakes import (
    AwayPeriods,
    ErasableIdentities,
    ErasableLinks,
    ErasablePolicies,
    ErasableProviderTests,
    Invitations,
    RunnerSubjects,
    Watermarks,
)
from packages.server.tests.unit.identity.test_identity_access import BEA, Directory
from packages.server.tests.unit.identity.test_identity_services import ORG
from packages.server.tests.unit.shared.clock import START


class Erasing(Directory):
    def __init__(self) -> None:
        super().__init__()
        bea = self.state.members[BEA]
        bea.email, bea.oidc_issuer, bea.oidc_subject = "bea@example.org", "https://id.example", "sub-bea"
        bea.status = MemberStatus.DEACTIVATED  # the admin deactivates a member before the erasure (UC-22)
        self.journal = Journal(
            self.journal_store,
            self.clock,
            reader=self.journal_store,
            texts=self.journal_store,
            text_writer=self.journal_store,
            retention=self.journal_store,
        )
        self.erasure = MemberErasure(
            self.members, self.organizations, self.devices, Invitations(self.state), AwayPeriods(self.state),
            self.journal, self.clock,
            cast("MemberIdentityRepository", ErasableIdentities(self.state)),  # the erasure's calls only
            cast("SignInPolicyRepository", ErasablePolicies(self.state)),
            cast("ProviderTestStore", ErasableProviderTests(self.state)),
            cast("IdentityLinkRepository", ErasableLinks(self.state)),
            Watermarks(self.state), RunnerSubjects(self.state),
        )  # fmt: skip


async def test_erasure_pseudonymizes_the_member_and_their_devices_and_deletes_their_personal_rows() -> None:
    """AC-45 (in part: journal verification): Erasure keeps the journal verifiable."""
    world = Erasing()
    for created in (START, START + dt.timedelta(days=1)):
        device = Device(ORG, uuid.uuid4(), DeviceKind.LOCAL, "Bea's laptop", created, member_id=BEA)
        world.state.devices[device.id] = device
    period = AwayPeriod(ORG, uuid.uuid4(), BEA, START.date(), START.date(), START)
    world.state.away[period.id] = period
    world.state.capabilities[BEA] = ("writing",)
    invitation = Invitation(ORG, uuid.uuid4(), OrgRole.MEMBER, None, START, START, email="Bea@Example.org")
    world.state.invitations[invitation.id] = invitation
    world.state.watermarks[(BEA, "claude-ai")] = START
    world.state.runner_subjects[(uuid.uuid4(), "bea-desk")] = BEA
    world.state.link_reasons[BEA] = {uuid.uuid4()}
    await world.journal.store_text(ORG, "note", "my own words", author_member_id=BEA, limit=200)

    erased = await world.erasure.erase(ORG, BEA)

    bea = world.state.members[BEA]
    assert (bea.status, bea.display_name, bea.email, bea.oidc_subject) == (
        MemberStatus.ERASED, "former member 1", None, None,
    )  # fmt: skip
    assert sorted(d.name for d in world.state.devices.values() if d.member_id == BEA) == [
        "former device 1",
        "former device 2",
    ]
    assert world.state.away == {}
    assert world.state.capabilities[BEA] == ()
    assert world.state.invitations == {}
    assert (world.state.watermarks, world.state.runner_subjects, world.state.link_reasons) == ({}, {}, {})
    assert world.state.erased_histories == [BEA]
    assert erased.texts_erased == 1
    assert len(world.journal_store.erased) == 1
    (entry,) = [
        e for chain in world.journal_store.entries_by_chain.values() for e in chain if e.type == "member.erased"
    ]
    assert entry.payload == {"pseudonym_no": 1, "texts_erased": 1}
    assert entry.attribution.member_id is None


async def test_a_member_is_erased_once_and_an_unknown_one_not_at_all() -> None:
    world = Erasing()
    await world.erasure.erase(ORG, BEA)

    with pytest.raises(TransitionNotAllowed):
        await world.erasure.erase(ORG, BEA)
    with pytest.raises(NotFound):
        await world.erasure.erase(ORG, uuid.uuid4())

    assert world.state.pseudonym_counter == 1  # a refused erasure takes no pseudonym number


async def test_an_active_member_is_not_erased() -> None:
    """R9.10, D579: identity erases only a member who is no longer active; the admin deactivates the member first."""
    world = Erasing()
    world.state.members[BEA].status = MemberStatus.ACTIVE

    with pytest.raises(TransitionNotAllowed) as refused:
        await world.erasure.erase(ORG, BEA)

    assert (refused.value.state, refused.value.allowed) == ("active", ("deactivate",))
    assert world.state.members[BEA].status is MemberStatus.ACTIVE
    assert world.state.pseudonym_counter == 0
    assert [e.type for chain in world.journal_store.entries_by_chain.values() for e in chain] == []


async def test_erasure_unlinks_every_sign_in_identity_before_the_history_function_and_journals_each() -> None:
    """The identities lose issuer and subject, take a random subject hash (D382), and are journaled as unlinked
    (erased) before ``member.erased``; the break-glass naming and the member's provider tests go too."""
    world = Erasing()
    issuer = "https://id.example"
    kept = identity_key(issuer, "sub-bea")
    deployment = MemberIdentity(ORG, uuid.uuid4(), BEA, None, issuer, "sub-bea", kept, LinkedVia.BACKFILL)
    provider_id = uuid.uuid4()
    own = MemberIdentity(ORG, uuid.uuid4(), BEA, provider_id, "https://login.acme.test", "bea-oid", bytes(32),
                         LinkedVia.LINK)  # fmt: skip
    world.state.identities = {deployment.id: deployment, own.id: own}
    world.state.break_glass = {BEA}
    world.state.provider_tests_by = {BEA: 2}

    await world.erasure.erase(ORG, BEA)

    rows = world.state.identities.values()
    assert all((row.issuer, row.subject, row.unlinked_reason) == (None, None, UnlinkReason.ERASED) for row in rows)
    assert kept not in {row.subject_hash for row in rows}
    assert world.state.break_glass == set()
    assert world.state.provider_tests_by == {}
    entries = [entry for chain in world.journal_store.entries_by_chain.values() for entry in chain]
    unlinked = [entry.payload for entry in entries if entry.type == "member.identity_unlinked"]
    assert sorted(unlinked, key=lambda payload: payload["identity"]) == sorted(
        [
            {"identity": str(deployment.id), "provider": None, "reason": "erased"},
            {"identity": str(own.id), "provider": str(provider_id), "reason": "erased"},
        ],
        key=lambda payload: payload["identity"],
    )
    assert [entry.type for entry in entries][-1] == "member.erased"
