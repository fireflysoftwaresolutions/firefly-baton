"""The answers of the sign-in settings validate against contracts/openapi.yaml, and none carries a client secret
(ADR 0049, D292): a provider off, on with staged settings and removed; a provider test waiting, failed and passed; the
sign-in policy; a member's identities; the verified domains with their TXT record and the page's notices; the group
mappings; the identity links, as an admin and as their member read them."""

from __future__ import annotations

import datetime as dt
import inspect
import json
import uuid
from types import SimpleNamespace
from typing import Any, cast

import pytest

from baton_protocol.canonical import format_time
from baton_server.identity.adapters.dns.names import VendoredDomainNames
from baton_server.identity.adapters.web.links import link_body, links_created_body, mappings_body, my_link_body
from baton_server.identity.adapters.web.sign_in import (
    domain_body,
    identity_body,
    policy_body,
    provider_body,
    provider_test_body,
)
from baton_server.identity.application.domains import DomainView, VerifiedDomainService
from baton_server.identity.application.group_mappings import GOOGLE_NOTE, MappingsView
from baton_server.identity.application.identity_links import LinksCreated, LinkView, MyLinkView
from baton_server.identity.application.outbound import ProviderStep
from baton_server.identity.application.ports import (
    DomainStatus,
    IdentityLink,
    LinkedVia,
    LinkState,
    MemberIdentity,
    OrganizationRepository,
    ProviderTest,
    ProviderTestState,
    SignInPolicy,
    StoredGroupMapping,
    StoredProvider,
    VerifiedDomain,
)
from baton_server.identity.application.provider_tests import steps_until
from baton_server.identity.application.sign_in_handlers import GetSignInSettingsHandler
from baton_server.identity.application.sign_in_messages import GetSignInSettings
from baton_server.identity.application.sign_in_settings import (
    ProviderView,
    SignInNotice,
    SignInSettingsService,
    sign_in_notices,
)
from baton_server.identity.domain.organization import Organization
from baton_server.identity.domain.providers import ProviderSettings
from baton_server.identity.domain.sign_in_policy import (
    Connection,
    IdentityProvider,
    ProviderStatus,
    SealedSecret,
    SecretField,
    SettingsUnderTest,
)
from baton_server.identity.domain.teams import Team, TeamRole
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.identity.fakes import active_member
from packages.server.tests.web.support import schema_named, validate

NOW = dt.datetime(2026, 12, 22, 10, 0, tzinfo=dt.UTC)
ORG, PROVIDER, ADMIN = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
PLAINTEXT = "never-in-an-answer-4f2c"
TENANT = "0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f"
MEMBER_REF = {"id": "mbr_01jfb0q4z6x8n2m4k6h8g0f2d4", "display_name": "Omar"}


def sealed(field: SecretField = SecretField.CLIENT_SECRET, ends_on: dt.date | None = None) -> SealedSecret:
    return SealedSecret(
        ciphertext=PLAINTEXT.encode(),
        nonce=bytes(12),
        key_id="k1",
        last4="4f2c",
        ends_on=ends_on,
        set_at=NOW,
        field=field,
    )


def entra(client_id: str = "app-1") -> ProviderSettings:
    return ProviderSettings.entra(tenant_id=TENANT, client_id=client_id)


def view(provider: IdentityProvider, *, test: ProviderTest | None = None) -> ProviderView:
    stored = StoredProvider(provider, ADMIN, NOW, 1, settings=entra())
    return ProviderView(stored, test, "https://baton.example/auth/callback", NOW)


def provider(status: ProviderStatus, **changes: object) -> IdentityProvider:
    made = IdentityProvider(
        org_id=ORG,
        id=PROVIDER,
        name="Acme Entra ID",
        status=status,
        live=Connection(entra(), sealed(ends_on=NOW.date())),
    )
    for name, value in changes.items():
        setattr(made, name, value)
    return made


def provider_test(state: ProviderTestState, **changes: object) -> ProviderTest:
    values: dict[str, object] = {
        "org_id": ORG,
        "id": uuid.uuid4(),
        "provider_id": PROVIDER,
        "of": SettingsUnderTest.LIVE,
        "provider_version": 1,
        "started_by_member_id": ADMIN,
        "state": state,
        "started_at": NOW,
    }
    values.update(changes)
    return ProviderTest(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "item",
    [
        provider(ProviderStatus.OFF),
        provider(
            ProviderStatus.ON,
            staged=Connection(entra("app-2"), sealed(SecretField.STAGED_CLIENT_SECRET)),
            staged_at=NOW,
            staged_version=3,
            turned_on_at=NOW,
            version=3,
        ),
        provider(ProviderStatus.REMOVED, live=None, removed_at=NOW, version=4),
    ],
    ids=["off", "on-with-staged", "removed"],
)
def test_a_provider_answer_is_the_contracts_and_names_no_secret(item: IdentityProvider) -> None:
    body = provider_body(
        view(
            item, test=provider_test(ProviderTestState.PASSED, ended_at=NOW, steps=tuple(steps_until(None, None, None)))
        )
    )

    validate(body, schema_named("IdentityProvider"))
    assert PLAINTEXT not in json.dumps(body)
    if item.live is not None:
        assert body["settings"]["client_secret"] == {
            "last4": "4f2c",
            "set_at": "2026-12-22T10:00:00.000000Z",
            "ending": True,
            "ends_on": "2026-12-22",
        }


@pytest.mark.parametrize(
    ("item", "url"),
    [
        (provider_test(ProviderTestState.WAITING_FOR_SIGN_IN), "https://login.microsoftonline.com/authorize?state=s"),
        (
            provider_test(
                ProviderTestState.FAILED,
                ended_at=NOW,
                steps=tuple(steps_until(ProviderStep.TOKEN, "Entra ID refused the client secret.", "invalid_client")),
            ),
            None,
        ),
        (
            provider_test(
                ProviderTestState.PASSED,
                ended_at=NOW,
                steps=tuple(steps_until(None, None, None)),
                arrived={
                    "issuer": f"https://login.microsoftonline.com/{TENANT}/v2.0",
                    "subject": str(uuid.uuid4()),
                    "email": "omar@acme.example",
                    "email_verified": True,
                    "name": "Omar",
                    "groups": [],
                    "groups_overage": True,
                    "hosted_domain": None,
                    "second_factor": None,
                },
                would={"link_to": None, "join": "link_required", "teams": []},
            ),
            None,
        ),
    ],
    ids=["waiting", "failed", "passed"],
)
def test_a_provider_test_answer_is_the_contracts(item: ProviderTest, url: str | None) -> None:
    validate(provider_test_body(item, MEMBER_REF, url), schema_named("IdentityProviderTest"))


def test_a_policy_and_an_identity_answer_are_the_contracts() -> None:
    policy = SignInPolicy(
        required=True, suspend_after_days=7, version=2, required_since=NOW, break_glass_admins=(ADMIN,)
    )
    validate(policy_body(policy, [MEMBER_REF]), schema_named("SignInPolicy"))
    identity = MemberIdentity(
        org_id=ORG,
        id=uuid.uuid4(),
        member_id=ADMIN,
        provider_id=None,
        issuer="https://id.example/realms/operator",
        subject="omar",
        subject_hash=bytes(32),
        linked_via=LinkedVia.BACKFILL,
        linked_at=NOW,
    )
    validate(identity_body(identity, {}, "Operator sign-in"), schema_named("MemberIdentity"))


# -- domains, mappings and links -------------------------------------------------------------------------------------


def domain_view(status: DomainStatus, **changes: object) -> DomainView:
    values: dict[str, object] = {
        "org_id": ORG,
        "id": uuid.uuid4(),
        "domain": "acme.example",
        "challenge": "4Yq8m2Rk7Tz1Lw9Hc3Vb6Nd0Pf5Xs8Ja2Ge7Uo4Ki1q",
        "status": status,
        "created_at": NOW,
    }
    values.update(changes)
    domain = VerifiedDomain(**values)  # type: ignore[arg-type]
    name, value = VendoredDomainNames().record(domain.domain, domain.challenge)
    return DomainView(domain, name, value)


@pytest.mark.parametrize(
    "view",
    [
        domain_view(DomainStatus.PENDING),
        domain_view(DomainStatus.FAILING, verified_at=NOW, failing_since=NOW, last_checked_at=NOW, join=True),
    ],
    ids=["pending", "failing"],
)
def test_a_domain_answer_is_the_contracts_with_its_txt_record(view: DomainView) -> None:
    body = domain_body(view)

    validate(body, schema_named("VerifiedDomain"))
    assert body["record"] == {
        "type": "TXT",
        "name": "_baton-challenge.acme.example",
        "value": "baton-domain-verification=4Yq8m2Rk7Tz1Lw9Hc3Vb6Nd0Pf5Xs8Ja2Ge7Uo4Ki1q",
    }


def test_the_settings_notices_are_the_contracts_newest_first() -> None:
    ending = view(provider(ProviderStatus.ON, turned_on_at=NOW))
    failing = domain_view(DomainStatus.FAILING, verified_at=NOW, failing_since=NOW - dt.timedelta(days=1))

    notices = sign_in_notices(ending, [failing], organization="Acme")

    # The secret's notice began 30 days before its end date (today), the domain's yesterday.
    assert [notice.kind for notice in notices] == ["domain_failing", "secret_ending"]
    for notice in notices:
        validate({"kind": notice.kind, "text": notice.text, "at": format_time(notice.at)}, schema_named("SignInNotice"))


def test_the_page_says_the_secrets_end_in_the_words_of_r61_2() -> None:
    """From 30 days before its end date the page says R61.2's words, naming the organization and the provider as the
    Sign-in page does; after the date it says that sign-in through it has stopped."""
    stored = StoredProvider(provider(ProviderStatus.ON, turned_on_at=NOW), ADMIN, NOW, 1, settings=entra())
    before = ProviderView(stored, None, "https://baton.example/auth/callback", NOW - dt.timedelta(days=10))
    after = ProviderView(stored, None, "https://baton.example/auth/callback", NOW + dt.timedelta(days=2))

    ending = sign_in_notices(before, [], organization="Acme")
    ended = sign_in_notices(after, [], organization="Acme")

    assert [(notice.kind, notice.text) for notice in ending + ended] == [
        ("secret_ending", "Acme's Entra ID secret ends Dec 22, 2026. Sign-in through Entra ID stops then."),
        (
            "secret_ended",
            "Acme's Entra ID secret ended Dec 22, 2026. Sign-in through Entra ID stops until an admin enters a new "
            "one.",
        ),
    ]


def test_on_the_secrets_end_date_the_page_says_it_ends_today_as_the_inbox_does() -> None:
    (notice,) = sign_in_notices(view(provider(ProviderStatus.ON, turned_on_at=NOW)), [], organization="Acme")

    assert (notice.kind, notice.text) == (
        "secret_ending",
        "Acme's Entra ID secret ends today. Sign-in through Entra ID stops tomorrow until an admin enters a new one.",
    )


class PageReads:
    """The services the Sign-in page's query reads, as they stand for one Entra ID provider whose secret ends today."""

    async def policy(self, principal: Any, *, moment: Any = None) -> None:
        return None

    async def current(self, principal: Any) -> ProviderView:
        return view(provider(ProviderStatus.ON, turned_on_at=NOW))

    async def journal_notices(self, principal: Any) -> list[SignInNotice]:
        return []

    async def first(self, org_id: uuid.UUID, *, moment: Any = None) -> list[DomainView]:
        return []


class Acme:
    async def get(self, org_id: uuid.UUID, *, moment: Any = None) -> Organization:
        acme, _ = Organization.found(org_id=ORG, slug="acme", name="Acme", default_team_id=uuid.uuid4(), now=NOW)
        return acme


async def test_the_sign_in_page_names_the_organization_in_the_secrets_notice() -> None:
    reads = PageReads()
    handler = GetSignInSettingsHandler(
        cast("SignInSettingsService", reads),
        cast("VerifiedDomainService", reads),
        cast("OrganizationRepository", Acme()),
    )

    # The handler's own body: its read-only transaction is pyfly's, and what it composes is under test.
    body = inspect.unwrap(GetSignInSettingsHandler.do_handle)
    page = await body(handler, GetSignInSettings(cast("Principal", SimpleNamespace(org_id=ORG))))

    assert [notice.text for notice in page.notices] == [
        "Acme's Entra ID secret ends today. Sign-in through Entra ID stops tomorrow until an admin enters a new one."
    ]


def test_a_group_mappings_answer_is_the_contracts() -> None:
    team = Team(org_id=ORG, id=uuid.uuid4(), name="Research", created_at=NOW)
    mapping = StoredGroupMapping(uuid.uuid4(), PROVIDER, "1f2e3d4c", team.id, TeamRole.LEAD, "Research leads")

    validate(mappings_body(MappingsView([(mapping, team)], True, None, 3)), schema_named("GroupMappings"))
    validate(mappings_body(MappingsView([], False, GOOGLE_NOTE, 1)), schema_named("GroupMappings"))


def link_view(state: LinkState, *, named: bool = True) -> LinkView:
    member = active_member(ORG, ADMIN, NOW)
    link = IdentityLink(
        org_id=ORG,
        id=uuid.uuid4(),
        member_id=ADMIN,
        provider_id=PROVIDER,
        created_by_member_id=ADMIN,
        reason_text_id=uuid.uuid4(),
        expires_at=NOW + dt.timedelta(days=7),
        state=state,
        created_at=NOW,
        used_at=NOW if state is LinkState.USED else None,
        identity_id=uuid.uuid4() if state is LinkState.USED else None,
    )
    return LinkView(link, "https://baton.example/link/lnk_x", NOW, {ADMIN: member} if named else {})


def test_the_link_answers_are_the_contracts() -> None:
    validate(link_body(link_view(LinkState.USED)), schema_named("IdentityLink"))
    unnamed = link_body(link_view(LinkState.OPEN, named=False))
    validate(unnamed, schema_named("IdentityLink"))
    created = LinksCreated([link_view(LinkState.OPEN)], [(ADMIN, "has_open_link")], {})
    validate(links_created_body(created), schema_named("IdentityLinksCreated"))
    organization = Organization(id=ORG, slug="acme", name="Acme", default_team_id=uuid.uuid4(), created_at=NOW)
    mine = MyLinkView(
        link_view(LinkState.OPEN), organization, StoredProvider(provider(ProviderStatus.ON), ADMIN, NOW, 1)
    )
    validate(my_link_body(mine), schema_named("MyIdentityLink"))

    assert unnamed["member"]["former"] is True
