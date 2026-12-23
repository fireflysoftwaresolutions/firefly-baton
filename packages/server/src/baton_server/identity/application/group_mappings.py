"""An organization provider's group mappings to teams, as its admins set them (ADR 0049 decision 6, D291, R61.7).

A mapping links a group value the provider sends to one team as member or lead, never an organization role. They
apply at each person's next sign-in through the provider (``ProviderSignIn._sync_teams``). Replacing them is a
console-session write signed in within 15 minutes, with a reason, refused to admin tokens and every token an agent
holds, because it changes who gets which rights at sign-in. A provider that sends no groups (Google Workspace, or
another provider set to send none) takes no mappings (409).

``identity_provider.mappings_changed`` journals the mappings before and after by id, team, role and the SHA-256 of
the group value: the values and their display names, which an ``oidc`` provider's admin may fill with any text, stay
in the mapping rows and their history.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from pyfly.container import service

from baton_server.identity.application.ports import (
    GroupMappingStore,
    IdentityProviderRepository,
    StoredGroupMapping,
    StoredProvider,
    TeamRepository,
)
from baton_server.identity.application.sign_in_settings import reason_text, require_admin, require_sign_in_write
from baton_server.identity.domain.providers import GroupsFrom, ProviderKind
from baton_server.identity.domain.sign_in_policy import ProviderStatus
from baton_server.identity.domain.teams import Team, TeamRole
from baton_server.journal.application.api import AsOf, Journal
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.versions import require_version

MAPPINGS_MAX = 200
GOOGLE_NOTE = "Google Workspace sends no groups at sign-in, so teams are set in baton."
NO_GROUPS_NOTE = "This provider is set to send no groups at sign-in, so teams are set in baton."


@dataclass(frozen=True, slots=True)
class MappingInput:
    """One mapping of ``putGroupMappings``."""

    group: str
    group_name: str | None
    team_id: uuid.UUID
    role: TeamRole


@dataclass(frozen=True, slots=True)
class MappingsView:
    """``GroupMappings``: the mappings with their teams, by team name, then group, then id."""

    items: Sequence[tuple[StoredGroupMapping, Team]]
    groups_supported: bool
    note: str | None
    version: int


def groups_supported(stored: StoredProvider) -> tuple[bool, str | None]:
    """Whether the provider's live settings send groups, and the page's fixed words when they do not."""
    if stored.kind is ProviderKind.GOOGLE_WORKSPACE:
        return False, GOOGLE_NOTE
    live = stored.provider.live
    settings = live.settings if live is not None else stored.settings
    if settings is None or settings.groups_from is GroupsFrom.NONE:
        return False, NO_GROUPS_NOTE
    return True, None


def _entry(mapping: StoredGroupMapping) -> dict[str, Any]:
    return {
        "mapping": str(mapping.id),
        "group_sha256": hashlib.sha256(mapping.group_value.encode("utf-8")).hexdigest(),
        "team": str(mapping.team_id),
        "role": mapping.role.value,
    }


@service
class GroupMappingService:
    def __init__(
        self,
        providers: IdentityProviderRepository,
        mappings: GroupMappingStore,
        teams: TeamRepository,
        journal: Journal,
        clock: DatabaseClock,
    ) -> None:
        self._providers = providers
        self._mappings = mappings
        self._teams = teams
        self._journal = journal
        self._clock = clock

    async def _view(
        self, org_id: uuid.UUID, stored: StoredProvider, version: int, *, moment: AsOf | None = None
    ) -> MappingsView:
        found = await self._mappings.list(org_id, stored.provider.id, moment=moment)
        teams: dict[uuid.UUID, Team] = {}
        # One read per distinct team, at most 200 (the mappings' cap).
        for team_id in dict.fromkeys(mapping.team_id for mapping in found):
            team = await self._teams.get(org_id, team_id, moment=moment)
            if team is not None:
                teams[team_id] = team
        items = [(mapping, teams[mapping.team_id]) for mapping in found if mapping.team_id in teams]
        items.sort(key=lambda item: (item[1].name.casefold(), item[1].name, item[0].group_value, str(item[0].id)))
        supported, note = groups_supported(stored)
        return MappingsView(items, supported, note, version)

    async def list(self, principal: Principal, provider_id: uuid.UUID, *, moment: AsOf | None = None) -> MappingsView:
        require_admin(principal)
        stored = await self._providers.get(principal.org_id, provider_id, moment=moment)
        if stored is None:
            raise NotFound("identity provider")
        return await self._view(principal.org_id, stored, stored.mappings_version, moment=moment)

    async def put(
        self,
        principal: Principal,
        provider_id: uuid.UUID,
        *,
        based_on: int | None,
        items: Sequence[MappingInput],
        reason: str,
    ) -> MappingsView:
        now = await self._clock.now()
        require_sign_in_write(principal, now)
        texts = reason_text(principal, reason)
        stored = await self._providers.lock(principal.org_id, provider_id)
        if stored is None:
            raise NotFound("identity provider")
        require_version(stored.mappings_version, based_on)
        if stored.provider.status is ProviderStatus.REMOVED:
            raise TransitionNotAllowed("identity provider", "removed", "map groups", [])
        supported, _ = groups_supported(stored)
        if not supported:
            raise TransitionNotAllowed("identity provider", "sends no groups", "map groups", [])
        if len(items) > MAPPINGS_MAX:
            raise ValidationFailed(f"At most {MAPPINGS_MAX} mappings.", errors=[("/items", "too many")])
        seen: set[tuple[str, uuid.UUID]] = set()
        for index, item in enumerate(items):
            key = (item.group, item.team_id)
            if key in seen:
                raise ValidationFailed(
                    "A group is mapped to a team once.", errors=[(f"/items/{index}", "a group twice for one team")]
                )
            seen.add(key)
            if not item.role.works:
                raise ValidationFailed("A mapping makes a member or a lead.", errors=[(f"/items/{index}/role", "role")])
        for index, team_id in enumerate(item.team_id for item in items):
            team = await self._teams.get(principal.org_id, team_id)
            if team is None or team.archived_at is not None:
                raise ValidationFailed(
                    "A mapping names a team of the organization that is not archived.",
                    errors=[(f"/items/{index}/team", "no such team")],
                )
        before = sorted(await self._mappings.list(principal.org_id, provider_id), key=lambda mapping: str(mapping.id))
        wanted = [
            StoredGroupMapping(
                id=uuid7(),
                provider_id=provider_id,
                group_value=item.group,
                team_id=item.team_id,
                role=item.role,
                group_name=item.group_name,
            )
            for item in items
        ]
        version = await self._mappings.replace(principal.org_id, provider_id, wanted, based_on=stored.mappings_version)
        after = sorted(await self._mappings.list(principal.org_id, provider_id), key=lambda mapping: str(mapping.id))
        payload: dict[str, Any] = {
            "count": len(after),
            "teams": sorted({str(mapping.team_id) for mapping in [*before, *after]}),
            "before": [_entry(mapping) for mapping in before],
            "after": [_entry(mapping) for mapping in after],
        }
        await self._journal.record(
            principal.org_id,
            ChainRef.organization(principal.org_id),
            [EntryDraft("identity_provider.mappings_changed", "identity_provider", provider_id, payload, texts)],
            principal.attribution(),
        )
        return await self._view(principal.org_id, stored, version)
