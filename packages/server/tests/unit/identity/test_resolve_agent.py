"""The agent of a session is found by its person, its host kind and its device or connector, never by its label
(R46.9, D528): parallel sessions of one host on one device are one agent, the same host on two devices is two agents,
and a new label renames the agent instead of registering another (AC-436, EC-150)."""

import dataclasses
import uuid
from typing import cast

from baton_server.identity.application.organization import OrganizationService
from baton_server.identity.application.ports import InvitationRepository, TeamRepository
from baton_server.identity.domain.tokens import TokenKind
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.unit.identity.fakes import Agents, Members, MemoryIdentity, Organizations
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import FixedClock

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
LEA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000001ea")
LEA_MBP = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a001")
LEA_STUDIO = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a002")


def on(device: uuid.UUID | None) -> Principal:
    """Lea's device token on ``device`` (None: the console, which runs on no device)."""
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.CLAIMS}),
        trust=TrustLevel.DEVICE_HOOK,
        surface=Surface.LOCAL,
        member_id=LEA,
        device_id=device,
        token_kind=TokenKind.DEVICE.value,
        org_role=OrgRole.MEMBER,
    )


def directory() -> tuple[OrganizationService, MemoryIdentity, MemoryJournal]:
    state, store = MemoryIdentity(), MemoryJournal()
    clock = FixedClock()
    service = OrganizationService(
        Organizations(state),
        Members(state),
        cast("TeamRepository", None),  # not read here
        cast("InvitationRepository", None),  # not read here
        Agents(state),
        Journal(store, clock, reader=store, texts=store, text_writer=store),
        clock,
    )
    return service, state, store


def registered(store: MemoryJournal) -> int:
    return sum(entry.type == "agent.registered" for entries in store.entries_by_chain.values() for entry in entries)


async def test_parallel_sessions_of_one_host_on_one_device_are_one_agent() -> None:
    service, state, store = directory()

    first, created = await service.resolve_agent(on(LEA_MBP), host_kind="claude-code")
    again, created_again = await service.resolve_agent(on(LEA_MBP), host_kind="claude-code")

    assert (again.id, created, created_again) == (first.id, True, False)
    assert first.device_id == LEA_MBP
    assert (len(state.agents), registered(store)) == (1, 1)


async def test_the_same_host_on_two_devices_is_two_agents_each_on_its_device() -> None:
    service, state, _ = directory()

    laptop, _ = await service.resolve_agent(on(LEA_MBP), host_kind="claude-code")
    studio, _ = await service.resolve_agent(on(LEA_STUDIO), host_kind="claude-code")

    assert laptop.id != studio.id
    assert (laptop.device_id, studio.device_id) == (LEA_MBP, LEA_STUDIO)
    assert (laptop.label, studio.label) == ("", "")
    assert len(state.agents) == 2


async def test_a_new_label_keeps_the_agent_and_a_new_session_does_not_rename_it_back() -> None:
    service, state, _ = directory()
    agent, _ = await service.resolve_agent(on(LEA_MBP), host_kind="claude-code")
    agent.relabel("Ledger Claude")

    found, created = await service.resolve_agent(on(LEA_MBP), host_kind="claude-code", label="")

    assert (found.id, found.label, created) == (agent.id, "Ledger Claude", False)
    assert len(state.agents) == 1


async def test_a_session_label_names_a_new_agent_but_never_finds_one() -> None:
    service, state, _ = directory()
    drafting, _ = await service.resolve_agent(on(LEA_MBP), host_kind="claude-code", label="drafting agent")

    research, created = await service.resolve_agent(on(LEA_MBP), host_kind="claude-code", label="research agent")

    assert (research.id, research.label, created) == (drafting.id, "drafting agent", False)
    assert len(state.agents) == 1


async def test_the_console_and_a_device_are_two_agents_of_one_host_kind() -> None:
    service, state, _ = directory()
    console = dataclasses.replace(on(None), trust=TrustLevel.CONSOLE, surface=Surface.CONSOLE)

    direct, _ = await service.resolve_agent(console, host_kind="direct")
    again, _ = await service.resolve_agent(console, host_kind="direct")
    cli, _ = await service.resolve_agent(on(LEA_STUDIO), host_kind="direct")

    assert (again.id, direct.device_id) == (direct.id, None)
    assert cli.id != direct.id
    assert cli.device_id == LEA_STUDIO
    assert len(state.agents) == 2
