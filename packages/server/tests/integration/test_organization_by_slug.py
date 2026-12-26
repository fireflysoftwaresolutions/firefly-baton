"""An organization named by its slug, read before any organization is known.

``/auth/login?organization=<slug>`` and a retried choice of an organization read the organization a slug names in
a read-only resolver unit (``baton_app``, ``baton.org_id`` empty), where the tenant policy of ``organizations`` hides
every row. ``OrganizationRepository.get_by_slug`` resolves the id through ``baton_organization_by_slug`` and binds
the unit to that organization before it reads the row; a unit already bound to another organization stays bound to
it and reads nothing.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.identity.adapters.persistence.identity import SqlOrganizations
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.units import in_unit, slice_of


@pytest.fixture
async def organizations(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlOrganizations, pool_size=2) as context:
        yield context


async def test_a_slug_names_its_organization_in_a_resolver_unit_and_never_moves_a_bound_unit(
    organizations: Any, organization: Any, other_organization: Any
) -> None:
    repository = SqlOrganizations()

    named = await in_unit(
        TransactionSettings.resolver("login"), lambda: repository.get_by_slug(organization.slug), read_only=True
    )
    unknown = await in_unit(
        TransactionSettings.resolver("login"), lambda: repository.get_by_slug("no-such-organization"), read_only=True
    )

    async def from_another_organization() -> tuple[Any, Any, Any]:
        found = await repository.get_by_slug(organization.slug)
        return found, await repository.get(other_organization.id), await repository.get(organization.id)

    elsewhere, still_own, never_other = await in_unit(
        TransactionSettings.system(other_organization.id, "login"), from_another_organization, read_only=True
    )

    assert named is not None
    assert (named.id, named.slug, named.name) == (organization.id, organization.slug, "Test organization")
    assert unknown is None
    assert elsewhere is None
    assert still_own is not None
    assert still_own.id == other_organization.id
    assert never_other is None
