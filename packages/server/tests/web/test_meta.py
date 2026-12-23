"""``GET /v1/meta`` over HTTP: public, the contract's ``Meta``, the deployment's organization read in a unit bound to
it, the limits the server enforces, and the journal positions ``as_of`` can read with the organization's retention."""

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from importlib import metadata

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import encode
from baton_server.identity.application.api import IdentityApi, Organization, SignInProvider
from baton_server.journal.application.api import Journal, JournalExtent
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.transactions import current_transaction_settings
from baton_server.shared.web import meta
from baton_server.shared.web.meta import MetaController, ServiceInformation
from packages.server.tests.unit.shared.clock import START, FixedClock
from packages.server.tests.web.support import answer, web_client

ORIGIN = "http://127.0.0.1:8080"
CITY_LAB = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")


def city_lab() -> Organization:
    organization, _ = Organization.found(
        org_id=CITY_LAB, slug="city-lab", name="City Research Lab", default_team_id=uuid.uuid4(), now=START
    )
    return organization


class Directory:
    """The identity reads getMeta makes, with the organization each unit was bound to when it read."""

    def __init__(self, *organizations: Organization) -> None:
        self.organizations = {organization.id: organization for organization in organizations}
        self.bound_to: list[uuid.UUID | None] = []
        self.providers: dict[uuid.UUID, SignInProvider] = {}
        """The organizations whose provider is on."""
        self.provider_reads: list[uuid.UUID] = []

    async def organization_id_by_slug(self, slug: str) -> uuid.UUID | None:
        settings = current_transaction_settings()
        assert settings is not None, "a slug is looked up in a unit"
        assert settings.org_id is None, "a slug is looked up in a resolver unit"
        return next((org.id for org in self.organizations.values() if org.slug == slug), None)

    async def sign_in_provider(self, org_id: uuid.UUID) -> SignInProvider | None:
        settings = current_transaction_settings()
        if settings is None or settings.org_id != org_id:
            raise NotFound("organization")  # row-level security: only a unit bound to it sees its provider
        self.provider_reads.append(org_id)
        return self.providers.get(org_id)

    async def organization_ids(self) -> list[uuid.UUID]:
        return sorted(self.organizations)

    async def organization(self, org_id: uuid.UUID) -> Organization:
        settings = current_transaction_settings()
        bound = settings.org_id if settings is not None else None
        self.bound_to.append(bound)
        if bound != org_id or org_id not in self.organizations:
            raise NotFound("organization")  # row-level security shows a row only to a unit bound to it
        return self.organizations[org_id]


class Positions:
    """The journal's extent of each organization, read only in a unit bound to it."""

    def __init__(self) -> None:
        self.extents: dict[uuid.UUID, JournalExtent] = {
            CITY_LAB: JournalExtent(head=1204, oldest=37, oldest_committed_at=OLDEST)
        }

    async def extent(self, org_id: uuid.UUID) -> JournalExtent:
        settings = current_transaction_settings()
        if settings is None or settings.org_id != org_id:
            raise NotFound("organization")
        return self.extents.get(org_id, JournalExtent(0, 0, None))


OLDEST = dt.datetime(2025, 11, 21, 9, 30, tzinfo=dt.UTC)


@pytest.fixture
def directory() -> Directory:
    return Directory(city_lab())


@pytest.fixture
def positions() -> Positions:
    return Positions()


@pytest.fixture
async def client(directory: Directory, positions: Positions) -> AsyncIterator[PyFlyTestClient]:
    overrides = {IdentityApi: directory, DatabaseClock: FixedClock(), Journal: positions}
    async with web_client(MetaController, ServiceInformation, callers={}, overrides=overrides) as client:
        yield client


def test_meta_answers_without_credentials_with_the_service_its_endpoints_and_limits(client: PyFlyTestClient) -> None:
    body = answer(client.get("/v1/meta"), "getMeta", 200)
    assert body == {
        "service": "firefly-baton",
        "version": metadata.version("firefly-baton-server"),
        "api_versions": ["v1"],
        "time": "2026-12-21T10:00:00.000000Z",
        "organization": {"name": "City Research Lab", "slug": "city-lab"},
        "auth": {
            "device_authorization_endpoint": f"{ORIGIN}/v1/auth/device/code",
            "console_login": f"{ORIGIN}/auth/login",
            "identity_provider_name": None,
            "mcp_resource": f"{ORIGIN}/mcp",
            "protected_resource_metadata": f"{ORIGIN}/.well-known/oauth-protected-resource/mcp",
            "organization_providers": False,
        },
        "limits": {"patterns_per_claim": 100, "paths_per_check": 10_000, "waiters_per_resource": 50, "page_max": 500},
        "journal": {
            "head_position": 1204,
            "oldest_position": 37,
            "oldest_as_of": "2025-11-21T09:30:00.000000Z",
            "retention_months": 13,
            "legal_hold": False,
        },
    }


def test_the_journal_block_carries_the_organizations_retention_and_legal_hold(
    client: PyFlyTestClient, directory: Directory
) -> None:
    organization = directory.organizations[CITY_LAB]
    organization.retention_months, organization.legal_hold = 24, True
    journal = answer(client.get("/v1/meta"), "getMeta", 200)["journal"]
    assert (journal["retention_months"], journal["legal_hold"]) == (24, True)


def test_an_organization_without_a_journal_position_yet_answers_no_journal_block(
    client: PyFlyTestClient, positions: Positions
) -> None:
    positions.extents.clear()
    assert "journal" not in answer(client.get("/v1/meta"), "getMeta", 200)


def test_the_organization_is_read_in_a_unit_bound_to_it(client: PyFlyTestClient, directory: Directory) -> None:
    answer(client.get("/v1/meta"), "getMeta", 200)
    assert directory.bound_to == [CITY_LAB]


def test_before_the_bootstrap_the_organization_is_null(client: PyFlyTestClient, directory: Directory) -> None:
    directory.organizations.clear()
    assert answer(client.get("/v1/meta"), "getMeta", 200)["organization"] is None
    assert directory.bound_to == []


def test_a_deployment_of_several_organizations_names_none_of_them(
    client: PyFlyTestClient, directory: Directory
) -> None:
    second, _ = Organization.found(
        org_id=uuid.uuid4(), slug="harbor-studio", name="Harbor Studio", default_team_id=uuid.uuid4(), now=START
    )
    directory.organizations[second.id] = second
    body = answer(client.get("/v1/meta"), "getMeta", 200)
    assert body["organization"] is None
    assert "journal" not in body


ENTRA = SignInProvider(uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e01"), "entra_id", "City Lab Microsoft")


async def test_organization_providers_says_whether_any_provider_is_on(directory: Directory) -> None:
    directory.providers[CITY_LAB] = ENTRA
    overrides = {IdentityApi: directory, DatabaseClock: FixedClock(), Journal: Positions()}
    async with web_client(MetaController, ServiceInformation, callers={}, overrides=overrides) as client:
        body = answer(client.get("/v1/meta"), "getMeta", 200)
    assert body["auth"]["organization_providers"] is True
    assert "organization_provider" not in body["auth"]
    assert directory.provider_reads == [CITY_LAB]


def test_the_named_organization_s_provider_is_named_while_on(client: PyFlyTestClient, directory: Directory) -> None:
    directory.providers[CITY_LAB] = ENTRA
    body = answer(client.get("/v1/meta?organization=city-lab"), "getMeta", 200)
    assert body["auth"]["organization_provider"] == {
        "id": encode("idp", ENTRA.id),
        "kind": "entra_id",
        "name": "City Lab Microsoft",
    }


def test_an_organization_whose_provider_is_off_and_an_unknown_one_both_answer_null(client: PyFlyTestClient) -> None:
    assert answer(client.get("/v1/meta?organization=city-lab"), "getMeta", 200)["auth"]["organization_provider"] is None
    unknown = answer(client.get("/v1/meta?organization=no-such-lab"), "getMeta", 200)
    assert unknown["auth"]["organization_provider"] is None


def test_a_malformed_organization_is_refused(client: PyFlyTestClient) -> None:
    answer(client.get("/v1/meta?organization=City_Lab"), "getMeta", 400)


async def test_whether_a_provider_is_on_is_kept_thirty_seconds(
    directory: Directory, monkeypatch: pytest.MonkeyPatch
) -> None:
    moments = [1000.0, 1029.0, 1031.0]
    monkeypatch.setattr(meta, "monotonic", lambda: moments.pop(0) if len(moments) > 1 else moments[0])
    overrides = {IdentityApi: directory, DatabaseClock: FixedClock(), Journal: Positions()}
    async with web_client(MetaController, ServiceInformation, callers={}, overrides=overrides) as client:
        first = answer(client.get("/v1/meta"), "getMeta", 200)["auth"]["organization_providers"]
        directory.providers[CITY_LAB] = ENTRA
        kept = answer(client.get("/v1/meta"), "getMeta", 200)["auth"]["organization_providers"]
        later = answer(client.get("/v1/meta"), "getMeta", 200)["auth"]["organization_providers"]
    assert (first, kept, later) == (False, False, True)
    assert directory.provider_reads == [CITY_LAB, CITY_LAB]
