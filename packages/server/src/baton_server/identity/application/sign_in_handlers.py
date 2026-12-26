"""Handlers of an organization's sign-in settings. Writes join the unit the command gateway opened (the idempotency
key in the same transaction); reads run read-only. A provider test's discovery and key set reads run between its
query and its command, outside any unit."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence

from pyfly.container import service
from pyfly.cqrs import CommandHandler, QueryHandler, command_handler, query_handler
from pyfly.data import Isolation, transactional

from baton_server.identity.application.domains import DomainCheck, DomainView, VerifiedDomainService
from baton_server.identity.application.group_mappings import GroupMappingService, MappingsView
from baton_server.identity.application.identity_links import (
    IdentityLinkService,
    LinksCreated,
    LinkView,
    MyLinkView,
    PreparedLink,
)
from baton_server.identity.application.ports import (
    MemberIdentity,
    OrganizationRepository,
    ProviderTest,
    SignInPolicy,
    StoredProvider,
)
from baton_server.identity.application.sign_in_messages import (
    AddVerifiedDomain,
    ChangeIdentityProviderState,
    CreateIdentityLinks,
    CreateIdentityProvider,
    GetIdentityProvider,
    GetIdentityProviderTest,
    GetMyIdentityLink,
    GetSignInSettings,
    ListGroupMappings,
    ListIdentityLinks,
    ListIdentityProviders,
    ListMemberIdentities,
    ListVerifiedDomains,
    PrepareDomainCheck,
    PrepareIdentityProviderTest,
    PrepareMyIdentityLink,
    PreviewSignInPolicy,
    PutGroupMappings,
    PutSignInPolicy,
    RemoveVerifiedDomain,
    RevokeIdentityLink,
    StartIdentityProviderTest,
    StartMyIdentityLink,
    UnlinkMemberIdentity,
    UpdateIdentityProvider,
    UpdateVerifiedDomain,
    VerifyDomain,
)
from baton_server.identity.application.sign_in_settings import (
    PolicyPreview,
    PreparedTest,
    ProviderTestView,
    ProviderView,
    SignInSettingsPage,
    SignInSettingsService,
    sign_in_notices,
)
from baton_server.identity.domain.console import LoginStart
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.pagination import Page


@query_handler
@service
class GetSignInSettingsHandler(QueryHandler[GetSignInSettings, SignInSettingsPage]):
    def __init__(
        self, settings: SignInSettingsService, domains: VerifiedDomainService, organizations: OrganizationRepository
    ) -> None:
        super().__init__()
        self._settings = settings
        self._domains = domains
        self._organizations = organizations

    @transactional(read_only=True)
    async def do_handle(self, query: GetSignInSettings) -> SignInSettingsPage:
        policy = await self._settings.policy(query.principal, moment=query.moment)
        provider = await self._settings.current(query.principal)
        domains = await self._domains.first(query.principal.org_id, moment=query.moment)
        journaled = await self._settings.journal_notices(query.principal)
        organization = await self._organizations.get(query.principal.org_id)  # as the provider: as it is now
        if organization is None:
            raise NotFound("organization")
        notices = sign_in_notices(provider, domains, journaled, organization=organization.name)
        return SignInSettingsPage(policy, provider, domains, notices)


@command_handler
@service
class PutSignInPolicyHandler(CommandHandler[PutSignInPolicy, SignInPolicy]):
    def __init__(self, settings: SignInSettingsService) -> None:
        super().__init__()
        self._settings = settings

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: PutSignInPolicy) -> SignInPolicy:
        return await self._settings.put_policy(
            command.principal,
            based_on=command.based_on,
            required=command.required,
            break_glass_admins=command.break_glass_admins,
            window_days=command.suspend_after_days,
            reason=command.reason,
        )


@query_handler
@service
class PreviewSignInPolicyHandler(QueryHandler[PreviewSignInPolicy, PolicyPreview]):
    def __init__(self, settings: SignInSettingsService) -> None:
        super().__init__()
        self._settings = settings

    @transactional(read_only=True)
    async def do_handle(self, query: PreviewSignInPolicy) -> PolicyPreview:
        return await self._settings.preview(query.principal, query.suspend_after_days)


@query_handler
@service
class ListIdentityProvidersHandler(QueryHandler[ListIdentityProviders, Page[ProviderView]]):
    def __init__(self, settings: SignInSettingsService) -> None:
        super().__init__()
        self._settings = settings

    @transactional(read_only=True)
    async def do_handle(self, query: ListIdentityProviders) -> Page[ProviderView]:
        return await self._settings.list(
            query.principal, query.page, include_removed=query.include_removed, moment=query.moment
        )


@query_handler
@service
class GetIdentityProviderHandler(QueryHandler[GetIdentityProvider, ProviderView]):
    def __init__(self, settings: SignInSettingsService) -> None:
        super().__init__()
        self._settings = settings

    @transactional(read_only=True)
    async def do_handle(self, query: GetIdentityProvider) -> ProviderView:
        return await self._settings.get(query.principal, query.provider_id, moment=query.moment)


@command_handler
@service
class CreateIdentityProviderHandler(CommandHandler[CreateIdentityProvider, ProviderView]):
    def __init__(self, settings: SignInSettingsService) -> None:
        super().__init__()
        self._settings = settings

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CreateIdentityProvider) -> ProviderView:
        return await self._settings.create(
            command.principal, kind=command.kind, name=command.name, fields=command.fields, reason=command.reason
        )


@command_handler
@service
class UpdateIdentityProviderHandler(CommandHandler[UpdateIdentityProvider, ProviderView]):
    def __init__(self, settings: SignInSettingsService) -> None:
        super().__init__()
        self._settings = settings

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: UpdateIdentityProvider) -> ProviderView:
        return await self._settings.update(
            command.principal,
            command.provider_id,
            based_on=command.based_on,
            name=command.name,
            name_given=command.name_given,
            fields=command.fields,
            reason=command.reason,
        )


@command_handler
@service
class ChangeIdentityProviderStateHandler(CommandHandler[ChangeIdentityProviderState, ProviderView]):
    def __init__(self, settings: SignInSettingsService) -> None:
        super().__init__()
        self._settings = settings

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: ChangeIdentityProviderState) -> ProviderView:
        action = {"enable": self._settings.enable, "disable": self._settings.disable, "remove": self._settings.remove}
        return await action[command.action](
            command.principal, command.provider_id, based_on=command.based_on, reason=command.reason
        )


@query_handler
@service
class PrepareIdentityProviderTestHandler(QueryHandler[PrepareIdentityProviderTest, PreparedTest]):
    def __init__(self, settings: SignInSettingsService) -> None:
        super().__init__()
        self._settings = settings

    @transactional(read_only=True)
    async def do_handle(self, query: PrepareIdentityProviderTest) -> PreparedTest:
        return await self._settings.prepare_test(query.principal, query.provider_id)


@command_handler
@service
class StartIdentityProviderTestHandler(CommandHandler[StartIdentityProviderTest, ProviderTestView]):
    def __init__(self, settings: SignInSettingsService) -> None:
        super().__init__()
        self._settings = settings

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: StartIdentityProviderTest) -> ProviderTestView:
        return await self._settings.start_test(command.principal, command.prepared, command.failure)


@query_handler
@service
class GetIdentityProviderTestHandler(QueryHandler[GetIdentityProviderTest, ProviderTest]):
    def __init__(self, settings: SignInSettingsService) -> None:
        super().__init__()
        self._settings = settings

    @transactional(read_only=True)
    async def do_handle(self, query: GetIdentityProviderTest) -> ProviderTest:
        return await self._settings.get_test(query.principal, query.provider_id, query.test_id)


@query_handler
@service
class ListMemberIdentitiesHandler(
    QueryHandler[ListMemberIdentities, tuple[Sequence[MemberIdentity], Mapping[uuid.UUID, StoredProvider]]]
):
    def __init__(self, settings: SignInSettingsService) -> None:
        super().__init__()
        self._settings = settings

    @transactional(read_only=True)
    async def do_handle(
        self, query: ListMemberIdentities
    ) -> tuple[Sequence[MemberIdentity], Mapping[uuid.UUID, StoredProvider]]:
        return await self._settings.member_identities(query.principal, query.member_id, moment=query.moment)


@command_handler
@service
class UnlinkMemberIdentityHandler(CommandHandler[UnlinkMemberIdentity, None]):
    def __init__(self, settings: SignInSettingsService) -> None:
        super().__init__()
        self._settings = settings

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: UnlinkMemberIdentity) -> None:
        await self._settings.unlink(command.principal, command.member_id, command.identity_id, reason=command.reason)


# -- verified domains --------------------------------------------------------------------------------------------------


@query_handler
@service
class ListVerifiedDomainsHandler(QueryHandler[ListVerifiedDomains, Page[DomainView]]):
    def __init__(self, domains: VerifiedDomainService) -> None:
        super().__init__()
        self._domains = domains

    @transactional(read_only=True)
    async def do_handle(self, query: ListVerifiedDomains) -> Page[DomainView]:
        return await self._domains.list(query.principal, query.page, moment=query.moment)


@command_handler
@service
class AddVerifiedDomainHandler(CommandHandler[AddVerifiedDomain, DomainView]):
    def __init__(self, domains: VerifiedDomainService) -> None:
        super().__init__()
        self._domains = domains

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: AddVerifiedDomain) -> DomainView:
        return await self._domains.add(
            command.principal, domain=command.domain, join=command.join, reason=command.reason
        )


@command_handler
@service
class UpdateVerifiedDomainHandler(CommandHandler[UpdateVerifiedDomain, DomainView]):
    def __init__(self, domains: VerifiedDomainService) -> None:
        super().__init__()
        self._domains = domains

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: UpdateVerifiedDomain) -> DomainView:
        return await self._domains.update(
            command.principal,
            command.domain_id,
            based_on=command.based_on,
            join=command.join,
            reason=command.reason,
        )


@query_handler
@service
class PrepareDomainCheckHandler(QueryHandler[PrepareDomainCheck, DomainCheck]):
    def __init__(self, domains: VerifiedDomainService) -> None:
        super().__init__()
        self._domains = domains

    @transactional(read_only=True)
    async def do_handle(self, query: PrepareDomainCheck) -> DomainCheck:
        return await self._domains.prepare_verify(query.principal, query.domain_id)


@command_handler
@service
class VerifyDomainHandler(CommandHandler[VerifyDomain, DomainView]):
    def __init__(self, domains: VerifiedDomainService) -> None:
        super().__init__()
        self._domains = domains

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: VerifyDomain) -> DomainView:
        return await self._domains.verify(command.principal, command.domain_id, command.records)


@command_handler
@service
class RemoveVerifiedDomainHandler(CommandHandler[RemoveVerifiedDomain, None]):
    def __init__(self, domains: VerifiedDomainService) -> None:
        super().__init__()
        self._domains = domains

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RemoveVerifiedDomain) -> None:
        await self._domains.remove(command.principal, command.domain_id, reason=command.reason)


# -- group mappings ----------------------------------------------------------------------------------------------------


@query_handler
@service
class ListGroupMappingsHandler(QueryHandler[ListGroupMappings, MappingsView]):
    def __init__(self, mappings: GroupMappingService) -> None:
        super().__init__()
        self._mappings = mappings

    @transactional(read_only=True)
    async def do_handle(self, query: ListGroupMappings) -> MappingsView:
        return await self._mappings.list(query.principal, query.provider_id, moment=query.moment)


@command_handler
@service
class PutGroupMappingsHandler(CommandHandler[PutGroupMappings, MappingsView]):
    def __init__(self, mappings: GroupMappingService) -> None:
        super().__init__()
        self._mappings = mappings

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: PutGroupMappings) -> MappingsView:
        return await self._mappings.put(
            command.principal,
            command.provider_id,
            based_on=command.based_on,
            items=command.items,
            reason=command.reason,
        )


# -- identity links ----------------------------------------------------------------------------------------------------


@query_handler
@service
class ListIdentityLinksHandler(QueryHandler[ListIdentityLinks, Page[LinkView]]):
    def __init__(self, links: IdentityLinkService) -> None:
        super().__init__()
        self._links = links

    @transactional(read_only=True)
    async def do_handle(self, query: ListIdentityLinks) -> Page[LinkView]:
        return await self._links.list(query.principal, query.page, state=query.state, moment=query.moment)


@command_handler
@service
class CreateIdentityLinksHandler(CommandHandler[CreateIdentityLinks, LinksCreated]):
    def __init__(self, links: IdentityLinkService) -> None:
        super().__init__()
        self._links = links

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CreateIdentityLinks) -> LinksCreated:
        return await self._links.create(
            command.principal, members=command.members, all_unlinked=command.all_unlinked, reason=command.reason
        )


@command_handler
@service
class RevokeIdentityLinkHandler(CommandHandler[RevokeIdentityLink, LinkView]):
    def __init__(self, links: IdentityLinkService) -> None:
        super().__init__()
        self._links = links

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RevokeIdentityLink) -> LinkView:
        return await self._links.revoke(command.principal, command.link_id)


@query_handler
@service
class GetMyIdentityLinkHandler(QueryHandler[GetMyIdentityLink, MyLinkView]):
    def __init__(self, links: IdentityLinkService) -> None:
        super().__init__()
        self._links = links

    @transactional(read_only=True)
    async def do_handle(self, query: GetMyIdentityLink) -> MyLinkView:
        return await self._links.mine(query.principal, query.link_id)


@query_handler
@service
class PrepareMyIdentityLinkHandler(QueryHandler[PrepareMyIdentityLink, PreparedLink]):
    def __init__(self, links: IdentityLinkService) -> None:
        super().__init__()
        self._links = links

    @transactional(read_only=True)
    async def do_handle(self, query: PrepareMyIdentityLink) -> PreparedLink:
        return await self._links.prepare_start(query.principal, query.link_id)


@command_handler
@service
class StartMyIdentityLinkHandler(CommandHandler[StartMyIdentityLink, LoginStart]):
    def __init__(self, links: IdentityLinkService) -> None:
        super().__init__()
        self._links = links

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: StartMyIdentityLink) -> LoginStart:
        return await self._links.start(command.principal, command.prepared)
