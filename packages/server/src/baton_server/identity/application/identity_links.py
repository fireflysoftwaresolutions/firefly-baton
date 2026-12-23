"""Identity links: moving existing members to the organization's provider (ADR 0049 decision 3, D296, D310, R61.9).

An admin creates a link for each member who should move (7 days, works once, journaled ``identity_link.created``).
The member opens it, signs in the old way (``consoleLogin?link=``: the deployment provider, which while the provider
is required opens a console session that reaches only the link, ``console_login.py``), then starts the link here
(``startMyIdentityLink``) and signs in through the provider; the callback (``ProviderSignIn.complete_link``) records
that identity on the link's member, marks the link used, and opens a console session through the provider.

**Who.** Creating links changes who can sign in as whom: an admin's console session signed in within 15 minutes, a
reason, never an admin token or a token an agent holds. Revoking needs an admin from the console. A link is read and
started only by its own member from a console session (404 for anyone else).

**The id is no secret (D310).** Following a link needs its member's own sign-in the old way in the same browser and
then a provider sign-in, so knowing the id grants nothing; request logs and traces still redact it.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace

from pyfly.container import service

from baton_protocol.ids import encode
from baton_server.configuration import BatonProperties
from baton_server.identity.application.outbound import OrganizationProviderClient
from baton_server.identity.application.ports import (
    IdentityLink,
    IdentityLinkRepository,
    IdentityProviderRepository,
    LinkState,
    LoginAttemptStore,
    MemberIdentityRepository,
    MemberRepository,
    OrganizationRepository,
    StoredProvider,
)
from baton_server.identity.application.sign_in_settings import reason_text, require_admin, require_sign_in_write
from baton_server.identity.domain.console import LoginAttempt, LoginPurpose, LoginStart
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus, Organization
from baton_server.identity.domain.providers import ProviderSettings
from baton_server.identity.domain.sign_in_policy import ProviderStatus
from baton_server.journal.application.api import AsOf, Journal
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, NotFound, TransitionNotAllowed, Unavailable, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal

LINK_LIFETIME = dt.timedelta(days=7)
LINKS_PER_CALL = 500
_PAGE = 500


class SkipReason:
    HAS_OPEN_LINK = "has_open_link"
    NOT_ACTIVE = "not_active"


@dataclass(frozen=True, slots=True)
class LinkView:
    """A link as an admin reads it, with the console page the admin sends (``<public url>/link/<id>``) and the
    members it names (its member and who created it; one not found is a former member)."""

    link: IdentityLink
    url: str
    now: dt.datetime
    people: Mapping[uuid.UUID, Member] = field(default_factory=dict[uuid.UUID, Member])

    @property
    def state(self) -> LinkState:
        """An open link past its end reads as expired before the hourly job marks it so."""
        if self.link.state is LinkState.OPEN and self.link.expires_at <= self.now:
            return LinkState.EXPIRED
        return self.link.state


@dataclass(frozen=True, slots=True)
class LinksCreated:
    links: Sequence[LinkView]
    skipped: Sequence[tuple[uuid.UUID, str]]
    people: Mapping[uuid.UUID, Member] = field(default_factory=dict[uuid.UUID, Member])


@dataclass(frozen=True, slots=True)
class MyLinkView:
    """``MyIdentityLink``: the link, its organization and its provider."""

    link: LinkView
    organization: Organization
    provider: StoredProvider


@dataclass(frozen=True, slots=True)
class PreparedLink:
    """What ``prepare_start`` read: the link and the provider's live settings to sign in with."""

    link_id: uuid.UUID
    provider_id: uuid.UUID
    settings: ProviderSettings


def _require_console(principal: Principal) -> None:
    if principal.console_session_id is None or principal.agent_id is not None:
        raise Forbidden("Follow a link from the console.")


@service
class IdentityLinkService:
    def __init__(
        self,
        links: IdentityLinkRepository,
        providers: IdentityProviderRepository,
        members: MemberRepository,
        identities: MemberIdentityRepository,
        organizations: OrganizationRepository,
        attempts: LoginAttemptStore,
        client: OrganizationProviderClient,
        journal: Journal,
        clock: DatabaseClock,
        properties: BatonProperties,
    ) -> None:
        self._links = links
        self._providers = providers
        self._members = members
        self._identities = identities
        self._organizations = organizations
        self._attempts = attempts
        self._client = client
        self._journal = journal
        self._clock = clock
        self._public_url = properties.public_url.rstrip("/")
        self._redirect_uri = properties.callback_uri

    def _view(self, link: IdentityLink, now: dt.datetime) -> LinkView:
        return LinkView(link, f"{self._public_url}/link/{encode('lnk', link.id)}", now)

    async def _people(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Member]:
        return await self._members.get_many(org_id, list(set(member_ids))) if member_ids else {}

    async def _named(self, org_id: uuid.UUID, views: Sequence[LinkView]) -> list[LinkView]:
        """Each view with the members of the page, read once."""
        people = await self._people(
            org_id, {view.link.member_id for view in views} | {view.link.created_by_member_id for view in views}
        )
        return [replace(view, people=people) for view in views]

    async def _on(self, org_id: uuid.UUID) -> StoredProvider:
        stored = await self._providers.current(org_id)
        if stored is None or stored.provider.status is not ProviderStatus.ON:
            raise TransitionNotAllowed("identity link", "no provider on", "create", ["turn the provider on"])
        return stored

    # -- an admin's links -----------------------------------------------------------------------------------------

    async def list(
        self, principal: Principal, page: PageRequest, *, state: LinkState | None, moment: AsOf | None = None
    ) -> Page[LinkView]:
        require_admin(principal)
        found = await self._links.list(principal.org_id, page, state=state, moment=moment)
        now = await self._clock.now()
        views = await self._named(principal.org_id, [self._view(link, now) for link in found.items])
        return Page(views, found.next_cursor)

    async def _active_people(self, org_id: uuid.UUID) -> list[Member]:
        people: list[Member] = []
        page = PageRequest(limit=_PAGE)
        while True:
            found = await self._members.list(org_id, page, status=MemberStatus.ACTIVE.value)
            people += [member for member in found.items if member.kind is MemberKind.PERSON]
            if found.next_cursor is None or len(people) > LINKS_PER_CALL:
                return people
            page = PageRequest.of(_PAGE, found.next_cursor)

    async def create(
        self, principal: Principal, *, members: Sequence[uuid.UUID] | None, all_unlinked: bool, reason: str
    ) -> LinksCreated:
        """One link per named member, or per active person not yet linked to the provider; a member with an open
        link or not active is skipped with the reason. A named member already linked to the provider gets a link too
        (D458, AC-401): following it adds the identity they sign in with now and keeps the old one until an admin
        unlinks it, so a person whose provider identity changed (a new account after they left and came back) signs
        in as their old member."""
        now = await self._clock.now()
        require_sign_in_write(principal, now)
        texts = reason_text(principal, reason)
        if (members is None) == (not all_unlinked):
            raise ValidationFailed(
                "Name the members, or ask for every unlinked person; not both.", errors=[("", "members or all")]
            )
        if principal.member_id is None:
            raise Forbidden("A member creates links.")
        stored = await self._on(principal.org_id)
        provider_id = stored.provider.id
        if members is not None:
            wanted = list(dict.fromkeys(members))
            if len(wanted) > LINKS_PER_CALL:
                raise ValidationFailed(f"At most {LINKS_PER_CALL} members.", errors=[("/members", "too many")])
            found = await self._members.get_many(principal.org_id, wanted)
            unknown = [index for index, member_id in enumerate(wanted) if member_id not in found]
            if unknown:
                raise ValidationFailed(
                    "A link names a member of the organization.",
                    errors=[(f"/members/{index}", "no such member") for index in unknown],
                )
            candidates = [found[member_id] for member_id in wanted]
        else:
            candidates = await self._active_people(principal.org_id)
        identities = await self._identities.of_members(principal.org_id, [member.id for member in candidates])
        text = await self._journal.store_text(
            principal.org_id, "reason", texts[0].text, author_member_id=principal.member_id, limit=500
        )
        if text.text_id is None:
            raise RuntimeError("the journal stored the reason without an id")
        created: list[IdentityLink] = []
        skipped: list[tuple[uuid.UUID, str]] = []
        for member in candidates:
            linked = any(identity.provider_id == provider_id for identity in identities.get(member.id, []))
            if not member.active or member.kind is not MemberKind.PERSON:
                skipped.append((member.id, SkipReason.NOT_ACTIVE))
                continue
            if linked and members is None:
                continue
            link = IdentityLink(
                org_id=principal.org_id,
                id=uuid7(),
                member_id=member.id,
                provider_id=provider_id,
                created_by_member_id=principal.member_id,
                reason_text_id=text.text_id,
                expires_at=now + LINK_LIFETIME,
            )
            if not await self._links.add(link):
                skipped.append((member.id, SkipReason.HAS_OPEN_LINK))
                continue
            created.append(link)
            if len(created) >= LINKS_PER_CALL:
                break
        if created:
            await self._journal.record(
                principal.org_id,
                ChainRef.organization(principal.org_id),
                [
                    EntryDraft(
                        "identity_link.created",
                        "identity_link",
                        link.id,
                        {"member": str(link.member_id), "provider": str(provider_id)},
                        (text,),
                    )
                    for link in created
                ],
                principal.attribution(),
            )
        stored_links = [await self._links.get(principal.org_id, link.id) or link for link in created]
        views = await self._named(principal.org_id, [self._view(link, now) for link in stored_links])
        skipped_people = await self._people(principal.org_id, [member_id for member_id, _ in skipped])
        return LinksCreated(views, skipped, skipped_people)

    async def revoke(self, principal: Principal, link_id: uuid.UUID) -> LinkView:
        """An open link only (409 otherwise)."""
        require_admin(principal)
        _require_console(principal)
        link = await self._links.get(principal.org_id, link_id)
        if link is None:
            raise NotFound("identity link")
        now = await self._clock.now()
        if not await self._links.revoke(principal.org_id, link_id):
            raise TransitionNotAllowed("identity link", self._view(link, now).state.value, "revoke", [])
        await self._journal.record(
            principal.org_id,
            ChainRef.organization(principal.org_id),
            [
                EntryDraft(
                    "identity_link.revoked",
                    "identity_link",
                    link_id,
                    {"member": str(link.member_id), "provider": str(link.provider_id)},
                )
            ],
            principal.attribution(),
        )
        revoked = await self._links.get(principal.org_id, link_id)
        return (await self._named(principal.org_id, [self._view(revoked or link, now)]))[0]

    # -- the member's own link ------------------------------------------------------------------------------------

    async def _mine(self, principal: Principal, link_id: uuid.UUID) -> IdentityLink:
        _require_console(principal)
        link = await self._links.get(principal.org_id, link_id)
        if link is None or principal.member_id is None or link.member_id != principal.member_id:
            raise NotFound("identity link")
        return link

    async def mine(self, principal: Principal, link_id: uuid.UUID) -> MyLinkView:
        link = await self._mine(principal, link_id)
        organization = await self._organizations.get(principal.org_id)
        stored = await self._providers.get(principal.org_id, link.provider_id)
        if organization is None or stored is None:
            raise NotFound("identity link")
        view = (await self._named(principal.org_id, [self._view(link, await self._clock.now())]))[0]
        return MyLinkView(view, organization, stored)

    async def prepare_start(self, principal: Principal, link_id: uuid.UUID) -> PreparedLink:
        """Read only: the member's own open link, and the provider it names, still on."""
        link = await self._mine(principal, link_id)
        now = await self._clock.now()
        state = self._view(link, now).state
        if state is not LinkState.OPEN:
            raise TransitionNotAllowed("identity link", state.value, "start", ["ask an admin for a new link"])
        stored = await self._providers.get(principal.org_id, link.provider_id)
        if stored is None or stored.provider.status is not ProviderStatus.ON or stored.provider.live is None:
            raise TransitionNotAllowed("identity link", "provider off", "start", ["ask an admin to turn it on"])
        return PreparedLink(link.id, link.provider_id, stored.provider.live.settings)

    async def start(self, principal: Principal, prepared: PreparedLink) -> LoginStart:
        """The login attempt bound to the link, its member and its provider (purpose ``link``), and the provider's
        authorization URL with the browser secret for the login cookie; the provider was prepared outside any unit."""
        link = await self._mine(principal, prepared.link_id)
        now = await self._clock.now()
        if self._view(link, now).state is not LinkState.OPEN:
            raise TransitionNotAllowed("identity link", link.state.value, "start", ["ask an admin for a new link"])
        attempt = LoginAttempt.start(
            return_to=None,
            now=now,
            purpose=LoginPurpose.LINK,
            org_id=principal.org_id,
            provider_id=prepared.provider_id,
            member_id=link.member_id,
            target_id=link.id,
        )
        url = self._client.authorization_url(
            prepared.provider_id,
            prepared.settings,
            redirect_uri=self._redirect_uri,
            state=attempt.state,
            nonce=attempt.nonce,
            code_challenge=attempt.code_challenge,
        )
        if url is None:
            raise Unavailable(
                "The organization's identity provider cannot be reached; try again in a minute.",
                retry_after_seconds=60,
            )
        await self._attempts.put(attempt)
        return attempt.started(url)

    # -- the hourly expiry ------------------------------------------------------------------------------------------

    async def expire(self, org_id: uuid.UUID) -> int:
        """The open links past their end become expired, each journaled ``identity_link.expired``."""
        expired = await self._links.expire_due(org_id)
        events: list[EntryDraft] = []
        for link_id in expired:
            link = await self._links.get(org_id, link_id)
            if link is not None:
                payload = {"member": str(link.member_id), "provider": str(link.provider_id)}
                events.append(EntryDraft("identity_link.expired", "identity_link", link_id, payload))
        if events:
            await self._journal.record(org_id, ChainRef.organization(org_id), events, Attribution.system(org_id))
        return len(events)
