"""Identity's commands on pyfly's bus: ``baton-server bootstrap`` creates the organization in its own unit, with the
new organization's settings bound before the transaction begins (so row-level security admits the inserts)."""

import uuid
from typing import Any, cast

import pytest
from pyfly.cqrs.command.bus import DefaultCommandBus
from pyfly.cqrs.command.registry import HandlerRegistry
from pyfly.cqrs.exceptions import CommandProcessingException

from baton_server.identity.application.api import BootstrapOrganization, OrganizationBootstrapped
from baton_server.identity.application.commands import BootstrapOrganizationHandler
from baton_server.identity.application.organization import OrganizationService
from baton_server.identity.application.ports import (
    AgentRepository,
    Invitation,
    InvitationRepository,
    Team,
    TeamRepository,
)
from baton_server.identity.domain.events import OrganizationFounded
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.errors import Forbidden
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.identity.fakes import Members, MemoryIdentity, Organizations
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import FixedClock
from packages.server.tests.unit.shared.transactions import MemoryTransactionManager

ISSUER = "https://id.example.org/realms/firefly"


class Rows:
    def __init__(self) -> None:
        self.added: list[Any] = []

    async def add(self, row: Any) -> None:
        self.added.append(row)


class Facts:
    def __init__(self) -> None:
        self.published: list[object] = []

    async def publish(self, event: object) -> None:
        self.published.append(event)


FACTS = Facts()


def bus() -> tuple[DefaultCommandBus, MemoryIdentity, Rows, Rows, MemoryJournal]:
    state, teams, invitations, store = MemoryIdentity(), Rows(), Rows(), MemoryJournal()
    clock = FixedClock()
    FACTS.published.clear()
    service = OrganizationService(
        Organizations(state),
        Members(state),
        cast("TeamRepository", teams),
        cast("InvitationRepository", invitations),
        cast("AgentRepository", Rows()),
        Journal(store, clock, reader=store, texts=store, text_writer=store),
        clock,
        facts=FACTS,
    )
    registry = HandlerRegistry()
    registry.register_command_handler(BootstrapOrganizationHandler(service))
    return DefaultCommandBus(registry), state, teams, invitations, store


def bootstrap(**changes: Any) -> BootstrapOrganization:
    values: dict[str, Any] = {
        "slug": "acme",
        "name": "Acme",
        "admin_issuer": ISSUER,
        "admin_subject": "sub-omar",
        "allow_additional": False,
    }
    values.update(changes)
    return BootstrapOrganization(**values)


async def test_bootstrap_creates_the_organization_its_team_and_the_admin_binding_in_one_unit(
    transactions: MemoryTransactionManager,
) -> None:
    commands, state, teams, invitations, store = bus()
    done = await commands.send(bootstrap())
    assert isinstance(done, OrganizationBootstrapped)
    organization = state.organizations[done.organization_id]
    assert organization.slug == "acme"
    [team] = teams.added
    assert isinstance(team, Team)
    assert organization.default_team_id == team.id
    [invitation] = invitations.added
    assert isinstance(invitation, Invitation)
    assert (invitation.oidc_issuer, invitation.oidc_subject, invitation.org_role) == (ISSUER, "sub-omar", OrgRole.ADMIN)
    assert transactions.outcomes() == ["commit"]
    assert FACTS.published == [OrganizationFounded(org_id=done.organization_id)]  # registry seeds its built-ins
    [settings] = transactions.settings
    assert settings is not None
    assert settings.org_id == done.organization_id
    assert settings.member_id is None
    entries = [entry for chain in store.entries_by_chain.values() for entry in chain]
    assert [entry.type for entry in entries] == ["org.created", "team.created", "member.invited"]
    assert [entry.subject_id for entry in entries[1:]] == [str(team.id), str(invitation.id)]
    assert all(ISSUER not in str(entry.payload) and "sub-omar" not in str(entry.payload) for entry in entries)


async def test_bootstrap_refuses_a_second_organization_unless_asked(transactions: MemoryTransactionManager) -> None:
    commands, state, _, _, _ = bus()
    await commands.send(bootstrap())
    with pytest.raises(CommandProcessingException) as refused:
        await commands.send(bootstrap(slug="globex", name="Globex"))
    assert isinstance(refused.value.cause, Forbidden)
    again = await commands.send(bootstrap(slug="globex", name="Globex", allow_additional=True))
    assert len(state.organizations) == 2
    assert again.organization_id != uuid.UUID(int=0)
    assert transactions.outcomes() == ["commit", "rollback", "commit"]
