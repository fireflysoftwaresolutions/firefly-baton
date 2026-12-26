"""Identity's commands and queries on pyfly's CQRS buses, shared by REST, MCP and the server's own commands.

Each handler is a ``@service`` bean found by component scanning; it opens its unit with ``@transactional`` and is
retried from the start on a transient database failure (``retry_transient`` outside the unit).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from pyfly.container import service
from pyfly.cqrs import Command, CommandHandler, command_handler
from pyfly.data import transactional

from baton_server.identity.application.organization import OrganizationService
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.retryable import retry_transient


@dataclass(frozen=True, slots=True)
class OrganizationBootstrapped:
    organization_id: uuid.UUID
    slug: str
    admin_issuer: str


@dataclass(frozen=True)
class BootstrapOrganization(Command[OrganizationBootstrapped]):
    """``baton-server bootstrap``: the deployment's organization, its default team and the admin binding."""

    slug: str
    name: str
    admin_issuer: str
    admin_subject: str
    allow_additional: bool = False


@command_handler
@service
class BootstrapOrganizationHandler(CommandHandler[BootstrapOrganization, OrganizationBootstrapped]):
    def __init__(self, organizations: OrganizationService) -> None:
        super().__init__()
        self._organizations = organizations

    async def do_handle(self, command: BootstrapOrganization) -> OrganizationBootstrapped:
        org_id = uuid7()
        with bind_transaction_settings(TransactionSettings.system(org_id, "bootstrap")):
            return await self._found(command, org_id)

    @retry_transient
    @transactional
    async def _found(self, command: BootstrapOrganization, org_id: uuid.UUID) -> OrganizationBootstrapped:
        organization, invitation = await self._organizations.bootstrap(
            org_id=org_id,
            slug=command.slug,
            name=command.name,
            admin_issuer=command.admin_issuer,
            admin_subject=command.admin_subject,
            allow_additional=command.allow_additional,
        )
        return OrganizationBootstrapped(
            organization.id, organization.slug, invitation.oidc_issuer or command.admin_issuer
        )
