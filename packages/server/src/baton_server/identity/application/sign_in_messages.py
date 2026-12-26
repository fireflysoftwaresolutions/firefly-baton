"""The commands and queries of an organization's sign-in settings (ADR 0049), on pyfly's buses."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from pyfly.cqrs import Command, Query

from baton_server.identity.application.domains import DomainCheck, DomainView
from baton_server.identity.application.group_mappings import MappingInput, MappingsView
from baton_server.identity.application.identity_links import LinksCreated, LinkView, MyLinkView, PreparedLink
from baton_server.identity.application.outbound import ProviderStepFailed
from baton_server.identity.application.ports import (
    LinkState,
    MemberIdentity,
    ProviderTest,
    SignInPolicy,
    StoredProvider,
)
from baton_server.identity.application.sign_in_settings import (
    PolicyPreview,
    PreparedTest,
    ProviderFields,
    ProviderTestView,
    ProviderView,
    SignInSettingsPage,
)
from baton_server.identity.domain.console import LoginStart
from baton_server.identity.domain.providers import ProviderKind
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal


@dataclass(frozen=True)
class GetSignInSettings(Query[SignInSettingsPage]):
    principal: Principal
    moment: AsOf | None = None


@dataclass(frozen=True)
class PutSignInPolicy(Command[SignInPolicy]):
    principal: Principal
    based_on: int | None
    required: bool
    break_glass_admins: Sequence[uuid.UUID]
    suspend_after_days: int
    reason: str


@dataclass(frozen=True)
class PreviewSignInPolicy(Query[PolicyPreview]):
    principal: Principal
    suspend_after_days: int


@dataclass(frozen=True)
class ListIdentityProviders(Query[Page[ProviderView]]):
    principal: Principal
    page: PageRequest
    include_removed: bool = False
    moment: AsOf | None = None


@dataclass(frozen=True)
class GetIdentityProvider(Query[ProviderView]):
    principal: Principal
    provider_id: uuid.UUID
    moment: AsOf | None = None


@dataclass(frozen=True)
class CreateIdentityProvider(Command[ProviderView]):
    principal: Principal
    kind: ProviderKind
    name: str
    fields: ProviderFields
    reason: str


@dataclass(frozen=True)
class UpdateIdentityProvider(Command[ProviderView]):
    principal: Principal
    provider_id: uuid.UUID
    based_on: int | None
    name: str | None
    name_given: bool
    fields: ProviderFields
    reason: str


@dataclass(frozen=True)
class ChangeIdentityProviderState(Command[ProviderView]):
    """``enableIdentityProvider``, ``disableIdentityProvider`` or ``removeIdentityProvider``."""

    principal: Principal
    provider_id: uuid.UUID
    based_on: int | None
    action: str
    reason: str


@dataclass(frozen=True)
class PrepareIdentityProviderTest(Query[PreparedTest]):
    principal: Principal
    provider_id: uuid.UUID


@dataclass(frozen=True)
class StartIdentityProviderTest(Command[ProviderTestView]):
    principal: Principal
    prepared: PreparedTest
    failure: ProviderStepFailed | None


@dataclass(frozen=True)
class GetIdentityProviderTest(Query[ProviderTest]):
    principal: Principal
    provider_id: uuid.UUID
    test_id: uuid.UUID


@dataclass(frozen=True)
class ListMemberIdentities(Query[tuple[Sequence[MemberIdentity], Mapping[uuid.UUID, StoredProvider]]]):
    principal: Principal
    member_id: uuid.UUID
    moment: AsOf | None = None


@dataclass(frozen=True)
class UnlinkMemberIdentity(Command[None]):
    principal: Principal
    member_id: uuid.UUID
    identity_id: uuid.UUID
    reason: str


# -- verified domains --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ListVerifiedDomains(Query[Page[DomainView]]):
    principal: Principal
    page: PageRequest
    moment: AsOf | None = None


@dataclass(frozen=True)
class AddVerifiedDomain(Command[DomainView]):
    principal: Principal
    domain: str
    join: bool
    reason: str


@dataclass(frozen=True)
class UpdateVerifiedDomain(Command[DomainView]):
    principal: Principal
    domain_id: uuid.UUID
    based_on: int | None
    join: bool
    reason: str


@dataclass(frozen=True)
class PrepareDomainCheck(Query[DomainCheck]):
    principal: Principal
    domain_id: uuid.UUID


@dataclass(frozen=True)
class VerifyDomain(Command[DomainView]):
    """The lookup's TXT strings, looked up between ``PrepareDomainCheck`` and this command (None: no resolver
    answered)."""

    principal: Principal
    domain_id: uuid.UUID
    records: tuple[str, ...] | None


@dataclass(frozen=True)
class RemoveVerifiedDomain(Command[None]):
    principal: Principal
    domain_id: uuid.UUID
    reason: str


# -- group mappings ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ListGroupMappings(Query[MappingsView]):
    principal: Principal
    provider_id: uuid.UUID
    moment: AsOf | None = None


@dataclass(frozen=True)
class PutGroupMappings(Command[MappingsView]):
    principal: Principal
    provider_id: uuid.UUID
    based_on: int | None
    items: Sequence[MappingInput]
    reason: str


# -- identity links ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ListIdentityLinks(Query[Page[LinkView]]):
    principal: Principal
    page: PageRequest
    state: LinkState | None = None
    moment: AsOf | None = None


@dataclass(frozen=True)
class CreateIdentityLinks(Command[LinksCreated]):
    principal: Principal
    members: Sequence[uuid.UUID] | None
    all_unlinked: bool
    reason: str


@dataclass(frozen=True)
class RevokeIdentityLink(Command[LinkView]):
    principal: Principal
    link_id: uuid.UUID


@dataclass(frozen=True)
class GetMyIdentityLink(Query[MyLinkView]):
    principal: Principal
    link_id: uuid.UUID


@dataclass(frozen=True)
class PrepareMyIdentityLink(Query[PreparedLink]):
    principal: Principal
    link_id: uuid.UUID


@dataclass(frozen=True)
class StartMyIdentityLink(Command[LoginStart]):
    """Answers the provider's authorization URL and the login cookie's browser secret; the provider was prepared
    between the query and this command."""

    principal: Principal
    prepared: PreparedLink
