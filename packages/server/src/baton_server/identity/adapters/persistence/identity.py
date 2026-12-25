"""Organizations, teams, members, invitations, agents, devices, tokens, delegations, service accounts, device
authorizations, console sessions and sign-in attempts on PostgreSQL (data-model.md, "Identity and access"), as pyfly
``@repository`` classes, one per port and each the one writer of its tables.

Lookups that run before the organization is known go through the security-definer resolvers
(``baton_resolve_token``, ``baton_resolve_console_session``, ``baton_organization_by_slug``, ``baton_organizations``);
the rows that precede an organization (device authorizations, sign-in attempts) have no row-level security.
Versioned rows are written with a guarded update that raises ``StaleVersion``. Runner environments leave v1, so
their tables have no repository.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import uuid
from collections.abc import Callable, Collection, Sequence
from typing import Any

from pyfly.container import repository
from pyfly.data import Mapper
from pyfly.data.relational.sqlalchemy import Repository, Specification
from pyfly.data.relational.upsert import insert_if_absent, upsert
from sqlalchemy import (
    ColumnElement,
    Select,
    Table,
    and_,
    column,
    delete,
    func,
    insert,
    or_,
    select,
    table,
    text,
    update,
)
from sqlalchemy.exc import DBAPIError, IntegrityError

from baton_server.identity.adapters.persistence.models import (
    AgentCapabilityModel,
    AgentModel,
    ConnectorRevocationModel,
    ConsoleLoginAttemptModel,
    ConsolePendingSignInModel,
    ConsoleSessionModel,
    DelegationModel,
    DeviceAuthorizationModel,
    DeviceModel,
    InvitationModel,
    MemberAwayPeriodModel,
    MemberCapabilityModel,
    MemberModel,
    OrganizationModel,
    RunnerMemberSubjectModel,
    ServiceAccountModel,
    TeamMemberModel,
    TeamModel,
    TokenModel,
)
from baton_server.identity.application.people import invitation_open
from baton_server.identity.application.ports import (
    AgentRepository,
    AgentsWithMembersAndDevices,
    AwayPeriodRepository,
    ConnectorRevocationStore,
    ConsoleSessionStore,
    Delegation,
    DelegationRepository,
    DeviceAuthorizationStore,
    DeviceRepository,
    Invitation,
    InvitationRepository,
    LoginAttemptStore,
    MappedMemberships,
    MemberRepository,
    MergeCounts,
    OrganizationRepository,
    PendingSignInStore,
    PlaceholderReferences,
    ResolvedToken,
    RunnerSubjectStore,
    ServiceAccount,
    ServiceAccountRepository,
    SignInMembership,
    Team,
    TeamMembership,
    TeamRepository,
    TokenRevocationNotifier,
    TokenStore,
)
from baton_server.identity.domain.availability import AwayPeriod
from baton_server.identity.domain.broker import BrokerRequest
from baton_server.identity.domain.console import (
    ConsoleSession,
    LoginAttempt,
    LoginPurpose,
    PendingSignIn,
    SessionPurpose,
)
from baton_server.identity.domain.device_login import DeviceAuthorization, DeviceLoginStatus
from baton_server.identity.domain.devices import Agent, ConnectorAuth, Device, DeviceKind, DeviceStatus
from baton_server.identity.domain.group_sync import CurrentMembership, MembershipSource
from baton_server.identity.domain.joining import email_key
from baton_server.identity.domain.organization import (
    Member,
    MemberKind,
    MemberStatus,
    Organization,
    SurfaceContact,
    TeamRole,
)
from baton_server.identity.domain.tokens import (
    RevocationReason,
    Token,
    TokenKind,
    TokenReuseDetected,
    TokenRevokedMeanwhile,
)
from baton_server.shared.kernel.assignment import DIRECT_HOST
from baton_server.shared.kernel.errors import Unavailable
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Scope, Surface
from baton_server.shared.persistence.notify import Channel, notify_on
from baton_server.shared.persistence.pages import bound, page_of, position, sort
from baton_server.shared.persistence.positions import AsOfKey, AsOfReader, Moment, keyset_as_of, page_as_of
from baton_server.shared.persistence.records import write_versioned
from baton_server.shared.persistence.retryable import sqlstate

CLI_CLIENT_ID = "baton-cli"
"""The one OAuth client of the device flow (``device_authorizations.client_id``)."""

_SURFACES = {
    Surface.CLAUDE_CONNECTORS: "surface_claude_connectors",
    Surface.CHATGPT_APP: "surface_chatgpt_app",
    Surface.API_TOKENS: "surface_api_tokens",
}


def _table(model: type[Any]) -> Table:
    table = model.__table__
    if not isinstance(table, Table):
        raise TypeError(f"{model.__name__} is not mapped to a table")
    return table


def _changes(values: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {name: value for name, value in values.items() if name not in keys}


def _equal_then(org_id: uuid.UUID, **equal: Any) -> Callable[[Any], ColumnElement[bool]]:
    """:func:`_org_scoped`'s filter over a tracked table's columns, for a page as of a moment."""
    return lambda t: and_(
        t.c.org_id == org_id, *[t.c[name] == value for name, value in equal.items() if value is not None]
    )


def _org_scoped(org_id: uuid.UUID, **equal: Any) -> Specification[Any]:
    def apply(root: Any, statement: Select[Any]) -> Select[Any]:
        criteria = [root.org_id == org_id]
        criteria += [getattr(root, name) == value for name, value in equal.items() if value is not None]
        return statement.where(*criteria)

    return Specification(apply)


_mapper = Mapper()
_mapper.register_projection(
    OrganizationModel,
    Organization,
    transforms={
        "surfaces": lambda row: {surface: bool(getattr(row, column)) for surface, column in _SURFACES.items()},
        # A version ended before revision 0055 has no setting: it named nobody.
        "surface_contact": lambda row: SurfaceContact(row.surface_contact or SurfaceContact.NOBODY.value),
    },
)
_mapper.register_projection(
    MemberModel,
    Member,
    transforms={
        "kind": lambda row: MemberKind(row.kind),
        "status": lambda row: MemberStatus(row.status),
        "org_role": lambda row: OrgRole(row.org_role),
    },
)
_mapper.register_projection(TeamModel, Team)
_mapper.register_projection(
    InvitationModel,
    Invitation,
    transforms={
        "org_role": lambda row: OrgRole(row.org_role),
        "team_role": lambda row: TeamRole(row.team_role) if row.team_role is not None else None,
    },
)
_mapper.register_projection(AgentModel, Agent)
_mapper.register_projection(
    DeviceModel,
    Device,
    transforms={
        "kind": lambda row: DeviceKind(row.kind),
        "status": lambda row: DeviceStatus(row.status),
        "connector_auth": lambda row: ConnectorAuth(row.connector_auth) if row.connector_auth is not None else None,
    },
)
_mapper.register_projection(
    TokenModel,
    Token,
    transforms={
        "kind": lambda row: TokenKind(row.kind),
        "scopes": lambda row: frozenset(Scope(scope) for scope in row.scopes),
        "project_ids": lambda row: frozenset(row.project_ids) if row.project_ids is not None else None,
        "revoked_reason": lambda row: RevocationReason(row.revoked_reason) if row.revoked_reason else None,
    },
)
_mapper.register_projection(
    DelegationModel,
    Delegation,
    transforms={
        "scopes": lambda row: frozenset(Scope(scope) for scope in row.scopes),
        "project_ids": lambda row: frozenset(row.project_ids),
    },
)
_mapper.register_projection(
    ServiceAccountModel, ServiceAccount, transforms={"active": lambda row: row.status == "active"}
)
_mapper.register_projection(ConsoleSessionModel, ConsoleSession)
_mapper.register_projection(
    DeviceAuthorizationModel, DeviceAuthorization, transforms={"status": lambda row: DeviceLoginStatus(row.status)}
)


# -- organizations --------------------------------------------------------------------------------------------------
_BIND_UNBOUND_UNIT = text(
    "SELECT set_config('baton.org_id', :org, true) "
    "WHERE coalesce(current_setting('baton.org_id', true), '') IN ('', :org)"
)
"""Bind a resolver unit to one organization for the rest of the unit; a unit bound to another one is left alone."""


def _organization_values(organization: Organization) -> dict[str, Any]:
    return {
        "id": organization.id,
        "slug": organization.slug,
        "name": organization.name,
        "default_team_id": organization.default_team_id,
        "created_at": organization.created_at,
        "retention_months": organization.retention_months,
        "legal_hold": organization.legal_hold,
        "stale_end_minutes": organization.stale_end_minutes,
        "idle_after_minutes": organization.idle_after_minutes,
        "member_auto_join_group": organization.member_auto_join_group,
        "privacy_notice": organization.privacy_notice,
        "time_zone": organization.time_zone,
        "take_requests_per_person": organization.take_requests_per_person,
        "take_requests_per_agent": organization.take_requests_per_agent,
        "distribution_units": organization.distribution_units,
        "surface_contact": organization.surface_contact.value,
        "surface_contact_text": organization.surface_contact_text,
        **{column: organization.surfaces.get(surface, False) for surface, column in _SURFACES.items()},
    }


@repository
class SqlOrganizations(Repository[OrganizationModel, uuid.UUID], OrganizationRepository):
    async def get(self, org_id: uuid.UUID, *, moment: Moment | None = None) -> Organization | None:
        if moment is not None:
            past = await AsOfReader(self._require_session()).one(OrganizationModel, moment, lambda t: t.c.id == org_id)
            return _mapper.project(past, Organization) if past is not None else None
        row = await self._require_session().get(OrganizationModel, org_id, populate_existing=True)
        return _mapper.project(row, Organization) if row is not None else None

    async def get_by_slug(self, slug: str) -> Organization | None:
        """``baton_organization_by_slug``, then the row. A resolver unit (no organization yet) is bound to the
        organization the slug names first, since the tenant policy hides every row from it; a unit bound to another
        organization stays bound and reads nothing."""
        session = self._require_session()
        org_id = await session.scalar(text("SELECT baton.baton_organization_by_slug(:slug)"), {"slug": slug})
        if org_id is None:
            return None
        await session.execute(_BIND_UNBOUND_UNIT, {"org": str(org_id)})
        return await self.get(org_id)

    async def count(self) -> int:
        """Every organization of the database (``baton_organizations``), not only the visible one: the bootstrap
        allows the first organization only."""
        return int(await self._require_session().scalar(text("SELECT count(*) FROM baton.baton_organizations()")) or 0)

    async def next_pseudonym(self, org_id: uuid.UUID) -> int:
        """``pseudonym_counter + 1``, written and answered in one statement: two erasures never share a number.
        The counter is not a tracked change of the organization's version."""
        found = await self._require_session().scalar(
            update(OrganizationModel)
            .where(OrganizationModel.id == org_id)
            .values(pseudonym_counter=OrganizationModel.pseudonym_counter + 1)
            .returning(OrganizationModel.pseudonym_counter)
        )
        if found is None:
            raise LookupError(f"organization {org_id} does not exist")
        return int(found)

    async def list_ids(self) -> Sequence[uuid.UUID]:
        """Every organization of the deployment (``baton_organizations``), oldest id first."""
        rows = await self._require_session().scalars(
            text("SELECT id FROM baton.baton_organizations() AS o (id) ORDER BY id")
        )
        return list(rows)

    async def add(self, organization: Organization) -> None:
        await self._require_session().execute(
            insert(OrganizationModel).values(**_organization_values(organization), version=organization.version)
        )

    async def save(self, organization: Organization, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        values = _changes(_organization_values(organization), "id", "created_at")
        await write_versioned(
            self._require_session(),
            OrganizationModel,
            {"id": organization.id},
            {**values, "version": organization.version},
            based_on=based_on,
        )


# -- teams ------------------------------------------------------------------------------------------------------------
def _membership(row: TeamMemberModel) -> TeamMembership:
    return TeamMembership(row.team_id, row.member_id, TeamRole(row.role), added_at=row.added_at)


@repository
class SqlTeams(Repository[TeamModel, tuple[uuid.UUID, uuid.UUID]], TeamRepository, MappedMemberships):
    async def get(self, org_id: uuid.UUID, team_id: uuid.UUID, *, moment: Moment | None = None) -> Team | None:
        if moment is not None:
            past = await AsOfReader(self._require_session()).one(
                TeamModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id == team_id)
            )
            return _mapper.project(past, Team) if past is not None else None
        row = await self._require_session().get(TeamModel, (org_id, team_id), populate_existing=True)
        return _mapper.project(row, Team) if row is not None else None

    async def add(self, team: Team) -> None:
        await self._require_session().execute(
            insert(TeamModel).values(
                org_id=team.org_id,
                id=team.id,
                name=team.name,
                created_at=team.created_at,
                archived_at=team.archived_at,
                version=team.version,
            )
        )

    async def save(self, team: Team, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        await write_versioned(
            self._require_session(),
            TeamModel,
            {"org_id": team.org_id, "id": team.id},
            {"name": team.name, "archived_at": team.archived_at, "version": team.version},
            based_on=based_on,
        )

    async def list(self, org_id: uuid.UUID, page: PageRequest, *, moment: Moment | None = None) -> Page[Team]:
        """By name, then id."""
        if moment is not None:
            return await page_as_of(
                self._require_session(),
                TeamModel,
                moment,
                lambda t: t.c.org_id == org_id,
                page,
                org_id=org_id,
                sort_property="name",
                item=lambda row: _mapper.project(row, Team),
            )
        order = sort("name", descending=False)
        after = position(page, TeamModel, org_id=org_id, sort_property="name")
        window = await self.scroll(order, after, size=page.limit, spec=bound(_org_scoped(org_id), after, order))
        return page_of(window, lambda row: _mapper.project(row, Team), sort_property="name")

    async def put_member(self, org_id: uuid.UUID, membership: TeamMembership) -> None:
        """Add the member to the team or change their role there."""
        session = self._require_session()
        values: dict[str, Any] = {
            "org_id": org_id,
            "team_id": membership.team_id,
            "member_id": membership.member_id,
            "role": membership.role.value,
        }
        if membership.added_at is not None:
            values["added_at"] = membership.added_at
        if not await insert_if_absent(session, _table(TeamMemberModel), values, key=("org_id", "team_id", "member_id")):
            await session.execute(
                update(TeamMemberModel)
                .where(
                    TeamMemberModel.org_id == org_id,
                    TeamMemberModel.team_id == membership.team_id,
                    TeamMemberModel.member_id == membership.member_id,
                )
                .values(role=membership.role.value)
                .execution_options(synchronize_session=False)
            )

    async def remove_member(self, org_id: uuid.UUID, team_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        result = await self._require_session().execute(
            delete(TeamMemberModel).where(
                TeamMemberModel.org_id == org_id,
                TeamMemberModel.team_id == team_id,
                TeamMemberModel.member_id == member_id,
            )
        )
        return result.rowcount == 1  # type: ignore[attr-defined]

    async def lock(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Team | None:
        """The team, its row locked ``FOR UPDATE`` until the unit ends (the last-lead check runs under it)."""
        row = await self._require_session().scalar(
            select(TeamModel)
            .where(TeamModel.org_id == org_id, TeamModel.id == team_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _mapper.project(row, Team) if row is not None else None

    async def sourced_memberships_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[CurrentMembership]:
        rows = await self._require_session().execute(
            select(TeamMemberModel.team_id, TeamMemberModel.role, TeamMemberModel.source)
            .where(TeamMemberModel.org_id == org_id, TeamMemberModel.member_id == member_id)
            .order_by(TeamMemberModel.team_id)
        )
        return [CurrentMembership(row.team_id, TeamRole(row.role), MembershipSource(row.source)) for row in rows]

    async def put_mapped_member(self, org_id: uuid.UUID, membership: TeamMembership, mapping_id: uuid.UUID) -> bool:
        """Insert the membership as a mapping's; else change its role and mapping only while its source is
        ``mapping``, so a membership set by hand stays as it is."""
        session = self._require_session()
        values: dict[str, Any] = {
            "org_id": org_id,
            "team_id": membership.team_id,
            "member_id": membership.member_id,
            "role": membership.role.value,
            "source": MembershipSource.MAPPING.value,
            "mapping_id": mapping_id,
        }
        if membership.added_at is not None:
            values["added_at"] = membership.added_at
        if await insert_if_absent(session, _table(TeamMemberModel), values, key=("org_id", "team_id", "member_id")):
            return True
        result = await session.execute(
            update(TeamMemberModel)
            .where(
                TeamMemberModel.org_id == org_id,
                TeamMemberModel.team_id == membership.team_id,
                TeamMemberModel.member_id == membership.member_id,
                TeamMemberModel.source == MembershipSource.MAPPING.value,
            )
            .values(role=membership.role.value, mapping_id=mapping_id)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1  # type: ignore[attr-defined]

    async def lead_counts(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, int]:
        wanted = sorted(set(team_ids))
        if not wanted:
            return {}
        rows = await self._require_session().execute(
            select(TeamMemberModel.team_id, func.count().label("leads"))
            .where(
                TeamMemberModel.org_id == org_id,
                TeamMemberModel.team_id.in_(wanted),
                TeamMemberModel.role == TeamRole.LEAD.value,
            )
            .group_by(TeamMemberModel.team_id)
        )
        return {row.team_id: int(row.leads) for row in rows}

    async def members_of_teams(
        self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID], *, moment: Moment | None = None
    ) -> dict[uuid.UUID, list[TeamMembership]]:
        """Each team's memberships by member id, in one read on the primary key, now or as of ``moment`` (the
        memberships and their history valid then); unknown teams and teams without members are absent."""
        wanted = sorted(set(team_ids))
        if not wanted:
            return {}
        if moment is not None:
            rows: Sequence[TeamMemberModel] = await AsOfReader(self._require_session()).models(
                TeamMemberModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.team_id.in_(wanted)),
                order_by=lambda c: [c.team_id, c.member_id],
            )
        else:
            rows = list(
                await self._require_session().scalars(
                    select(TeamMemberModel)
                    .where(TeamMemberModel.org_id == org_id, TeamMemberModel.team_id.in_(wanted))
                    .order_by(TeamMemberModel.team_id, TeamMemberModel.member_id)
                )
            )
        found: dict[uuid.UUID, list[TeamMembership]] = {}
        for row in rows:
            found.setdefault(row.team_id, []).append(_membership(row))
        return found

    async def memberships_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[TeamMembership]:
        rows = await self._require_session().scalars(
            select(TeamMemberModel)
            .where(TeamMemberModel.org_id == org_id, TeamMemberModel.member_id == member_id)
            .order_by(TeamMemberModel.team_id)
        )
        return [_membership(row) for row in rows]

    async def membership(self, org_id: uuid.UUID, team_id: uuid.UUID, member_id: uuid.UUID) -> TeamMembership | None:
        row = await self._require_session().get(TeamMemberModel, (org_id, team_id, member_id), populate_existing=True)
        return _membership(row) if row is not None else None

    async def members(
        self, org_id: uuid.UUID, team_id: uuid.UUID, *, moment: Moment | None = None
    ) -> Sequence[TeamMembership]:
        if moment is not None:
            past = await AsOfReader(self._require_session()).models(
                TeamMemberModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.team_id == team_id),
                order_by=lambda c: [c.member_id],
            )
            return [_membership(row) for row in past]
        rows = await self._require_session().scalars(
            select(TeamMemberModel)
            .where(TeamMemberModel.org_id == org_id, TeamMemberModel.team_id == team_id)
            .order_by(TeamMemberModel.member_id)
        )
        return [_membership(row) for row in rows]


# -- members ----------------------------------------------------------------------------------------------------------
def _member_values(member: Member) -> dict[str, Any]:
    return {
        "org_id": member.org_id,
        "id": member.id,
        "kind": member.kind.value,
        "status": member.status.value,
        "org_role": member.org_role.value,
        "display_name": member.display_name,
        "email": member.email,
        "oidc_issuer": member.oidc_issuer,
        "oidc_subject": member.oidc_subject,
        "placeholder_identity": member.placeholder_identity,
        "time_zone": member.time_zone,
        "created_at": member.created_at,
        "deactivated_at": member.deactivated_at,
        "merged_into_member_id": member.merged_into_member_id,
        "capacity": member.capacity,
        "erased_at": member.erased_at,
        "pseudonym_no": member.pseudonym_no,
    }


@repository
class SqlMembers(Repository[MemberModel, tuple[uuid.UUID, uuid.UUID]], MemberRepository):
    async def get(self, org_id: uuid.UUID, member_id: uuid.UUID, *, moment: Moment | None = None) -> Member | None:
        if moment is not None:
            found = await self.get_many(org_id, [member_id], moment=moment)
            return found.get(member_id)
        row = await self._require_session().get(MemberModel, (org_id, member_id), populate_existing=True)
        return _mapper.project(row, Member) if row is not None else None

    async def get_many(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, moment: Moment | None = None
    ) -> dict[uuid.UUID, Member]:
        """One query; unknown ids are left out (and, as of ``moment``, members that did not exist then)."""
        if not member_ids:
            return {}
        if moment is not None:
            wanted = list(dict.fromkeys(member_ids))
            past = await AsOfReader(self._require_session()).models(
                MemberModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id.in_(wanted))
            )
            return {row.id: _mapper.project(row, Member) for row in past}
        rows = await self._require_session().scalars(
            select(MemberModel).where(MemberModel.org_id == org_id, MemberModel.id.in_(list(dict.fromkeys(member_ids))))
        )
        return {row.id: _mapper.project(row, Member) for row in rows}

    async def _one(self, *criteria: Any) -> Member | None:
        row = await self._require_session().scalar(select(MemberModel).where(*criteria))
        return _mapper.project(row, Member) if row is not None else None

    async def find_by_oidc(self, org_id: uuid.UUID, issuer: str, subject: str) -> Member | None:
        return await self._one(
            MemberModel.org_id == org_id, MemberModel.oidc_issuer == issuer, MemberModel.oidc_subject == subject
        )

    async def find_by_email(self, org_id: uuid.UUID, email: str) -> Member | None:
        """Email compared case-insensitively, as ``members_email_uq`` keys it."""
        return await self._one(MemberModel.org_id == org_id, func.lower(MemberModel.email) == email.lower())

    async def holding_email(self, org_id: uuid.UUID, email: str) -> Sequence[Member]:
        """The members whose whole address has ``email``'s key. SQL narrows them to the addresses whose lowercase
        form equals the key (exact for ASCII, where case folding is lowercasing) and every address with a character
        beyond ASCII (where case folding reaches further, ``ß`` and ``ss``); the domain's ``email_key`` then decides."""
        key = email_key(email)
        if key is None:
            return []
        trimmed = func.btrim(MemberModel.email)
        rows = (
            await self._require_session().scalars(
                select(MemberModel)
                .where(
                    MemberModel.org_id == org_id,
                    MemberModel.status.in_([MemberStatus.ACTIVE.value, MemberStatus.DEACTIVATED.value]),
                    MemberModel.email.is_not(None),
                    or_(func.lower(trimmed) == key, func.octet_length(trimmed) != func.char_length(trimmed)),
                )
                .order_by(MemberModel.id)
            )
        ).all()
        return [_mapper.project(row, Member) for row in rows if email_key(row.email) == key]

    async def find_by_email_sha256(self, org_id: uuid.UUID, digest: bytes) -> Member | None:
        """The active member whose email, trimmed and lowercased, has this SHA-256 (PostgreSQL's ``sha256``): the
        digest is compared in the query, over the organization's members, and never stored or indexed."""
        email_digest = func.sha256(func.convert_to(func.lower(func.btrim(MemberModel.email)), "UTF8"))
        return await self._one(
            MemberModel.org_id == org_id,
            MemberModel.status == MemberStatus.ACTIVE.value,
            MemberModel.email.is_not(None),
            email_digest == digest,
        )

    async def add(self, member: Member) -> None:
        await self._require_session().execute(
            insert(MemberModel).values(**_member_values(member), version=member.version)
        )

    async def save(self, member: Member, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        values = _changes(_member_values(member), "org_id", "id", "created_at")
        await write_versioned(
            self._require_session(),
            MemberModel,
            {"org_id": member.org_id, "id": member.id},
            {**values, "version": member.version},
            based_on=based_on,
        )

    async def count_active_people(self, org_id: uuid.UUID) -> int:
        """Active members of kind person (placeholders are left out; service accounts are not members)."""
        return int(
            await self._require_session().scalar(
                select(func.count()).where(
                    MemberModel.org_id == org_id,
                    MemberModel.kind == MemberKind.PERSON.value,
                    MemberModel.status == MemberStatus.ACTIVE.value,
                )
            )
            or 0
        )

    async def active_admin_ids(self, org_id: uuid.UUID) -> Sequence[uuid.UUID]:
        rows = await self._require_session().scalars(
            select(MemberModel.id)
            .where(
                MemberModel.org_id == org_id,
                MemberModel.status == MemberStatus.ACTIVE.value,
                MemberModel.org_role == OrgRole.ADMIN.value,
            )
            .order_by(MemberModel.id)
        )
        return list(rows)

    async def count_active_admins(self, org_id: uuid.UUID) -> int:
        """The organization's active admins, counted with their rows locked (``FOR NO KEY UPDATE``, in id order)
        until the unit ends: a demotion or deactivation decides whether an admin would remain under the lock, so two
        admins changing each other at once queue, and the second recounts without the first's changed row (a row
        that changed while waited on is read again and drops out when it is no longer an active admin). The weaker
        lock leaves inserts whose foreign key names an admin free."""
        rows = await self._require_session().scalars(
            select(MemberModel.id)
            .where(
                MemberModel.org_id == org_id,
                MemberModel.status == MemberStatus.ACTIVE.value,
                MemberModel.org_role == OrgRole.ADMIN.value,
            )
            .order_by(MemberModel.id)
            .with_for_update(key_share=True)
        )
        return len(list(rows))

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        status: str | None = None,
        team_id: uuid.UUID | None = None,
        name_prefix: str | None = None,
        moment: Moment | None = None,
    ) -> Page[Member]:
        """By display name, then id (``listMembers``); ``name_prefix`` matches the start of the display name
        case-insensitively; ``team_id`` keeps the team's members. As of ``moment``, the members and the team's
        memberships as they were then."""
        escaped = (
            name_prefix.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            if name_prefix
            else None
        )
        if moment is not None:
            reader = AsOfReader(self._require_session())
            memberships = (
                reader.union(
                    TeamMemberModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.team_id == team_id)
                ).subquery("memberships")
                if team_id is not None
                else None
            )

            def then(t: Any) -> Any:
                criteria: list[Any] = [t.c.org_id == org_id]
                if status is not None:
                    criteria.append(t.c.status == status)
                if memberships is not None:
                    criteria.append(t.c.id.in_(select(memberships.c.member_id)))
                if escaped is not None:
                    criteria.append(func.lower(t.c.display_name).like(escaped, escape="\\"))
                return and_(*criteria)

            return await page_as_of(
                self._require_session(),
                MemberModel,
                moment,
                then,
                page,
                org_id=org_id,
                sort_property="display_name",
                item=lambda row: _mapper.project(row, Member),
            )
        order = sort("display_name", descending=False)
        after = position(page, MemberModel, org_id=org_id, sort_property="display_name")

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            criteria: list[Any] = [root.org_id == org_id]
            if status is not None:
                criteria.append(root.status == status)
            if team_id is not None:
                criteria.append(
                    root.id.in_(
                        select(TeamMemberModel.member_id).where(
                            TeamMemberModel.org_id == org_id, TeamMemberModel.team_id == team_id
                        )
                    )
                )
            if escaped is not None:
                criteria.append(func.lower(root.display_name).like(escaped, escape="\\"))
            return statement.where(*criteria)

        window = await self.scroll(order, after, size=page.limit, spec=bound(Specification(apply), after, order))
        return page_of(window, lambda row: _mapper.project(row, Member), sort_property="display_name")

    async def lock(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Member | None:
        """The member, its row locked ``FOR UPDATE`` until the unit ends: capabilities and away periods are counted
        under it."""
        row = await self._require_session().scalar(
            select(MemberModel)
            .where(MemberModel.org_id == org_id, MemberModel.id == member_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _mapper.project(row, Member) if row is not None else None

    async def lock_merged_into(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[Member]:
        """The placeholders merged into the member, on the organization's range of members_pkey (an organization's
        members are few, and only an erasure asks)."""
        rows = await self._require_session().scalars(
            select(MemberModel)
            .where(MemberModel.org_id == org_id, MemberModel.merged_into_member_id == member_id)
            .order_by(MemberModel.created_at, MemberModel.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return [_mapper.project(row, Member) for row in rows]

    async def capabilities(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, moment: Moment | None = None
    ) -> dict[uuid.UUID, tuple[str, ...]]:
        """Each member's capabilities, sorted (D158), in one query by the key; members with none are left out."""
        if not member_ids:
            return {}
        found: dict[uuid.UUID, list[str]] = {}
        if moment is not None:
            wanted = sorted(set(member_ids))
            for row in await AsOfReader(self._require_session()).models(
                MemberCapabilityModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.member_id.in_(wanted)),
                order_by=lambda c: [c.member_id, c.capability],
            ):
                found.setdefault(row.member_id, []).append(row.capability)
            return {member_id: tuple(values) for member_id, values in found.items()}
        for member_id, capability in await self._require_session().execute(
            select(MemberCapabilityModel.member_id, MemberCapabilityModel.capability)
            .where(
                MemberCapabilityModel.org_id == org_id,
                MemberCapabilityModel.member_id.in_(sorted(set(member_ids))),
            )
            .order_by(MemberCapabilityModel.member_id, MemberCapabilityModel.capability)
        ):
            found.setdefault(member_id, []).append(capability)
        return {member_id: tuple(values) for member_id, values in found.items()}

    async def set_capabilities(self, org_id: uuid.UUID, member_id: uuid.UUID, capabilities: Collection[str]) -> None:
        """The person's whole set: the ones gone are deleted and the new ones inserted; those kept keep their
        version (history tracking records the rest)."""
        session = self._require_session()
        wanted = set(capabilities)
        stored = set(
            await session.scalars(
                select(MemberCapabilityModel.capability).where(
                    MemberCapabilityModel.org_id == org_id, MemberCapabilityModel.member_id == member_id
                )
            )
        )
        if stored - wanted:
            await session.execute(
                delete(MemberCapabilityModel).where(
                    MemberCapabilityModel.org_id == org_id,
                    MemberCapabilityModel.member_id == member_id,
                    MemberCapabilityModel.capability.in_(sorted(stored - wanted)),
                )
            )
        if wanted - stored:
            await session.execute(
                insert(MemberCapabilityModel).values(
                    [{"org_id": org_id, "member_id": member_id, "capability": c} for c in sorted(wanted - stored)]
                )
            )

    async def erase_history(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """``baton_erase_member_history`` in the open unit: older versions take the erased row's pseudonyms, the
        notes of the member's away periods are erased and their past versions removed (revision 0028).

        First the erased row's subject hash becomes the SHA-256 of two random UUIDs (D382, as ``member_identities``
        gets at erasure), so the copy the history function makes into every version holds no hash a sign-in
        identity could be matched with."""
        session = self._require_session()
        await session.execute(
            update(MemberModel)
            .where(
                MemberModel.org_id == org_id,
                MemberModel.id == member_id,
                MemberModel.status == MemberStatus.ERASED.value,
            )
            .values(
                subject_hash=func.sha256(
                    func.uuid_send(func.gen_random_uuid()).op("||")(func.uuid_send(func.gen_random_uuid()))
                )
            )
            .execution_options(synchronize_session=False)
        )
        found = await session.scalar(
            text("SELECT baton.baton_erase_member_history(:member_id)"), {"member_id": member_id}
        )
        return int(found or 0)

    async def display_names(self, org_id: uuid.UUID, member_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not member_ids:
            return {}
        rows = await self._require_session().execute(
            select(MemberModel.id, MemberModel.display_name).where(
                MemberModel.org_id == org_id, MemberModel.id.in_(list(dict.fromkeys(member_ids)))
            )
        )
        return {row.id: row.display_name for row in rows}


# -- invitations ------------------------------------------------------------------------------------------------------
def _open_invitation_taken(error: IntegrityError) -> bool:
    cause = getattr(error.orig, "__cause__", None)
    names = (getattr(cause, "constraint_name", None), getattr(error.orig, "constraint_name", None))
    return sqlstate(error) == "23505" and "invitations_open_uq" in names


@repository
class SqlInvitations(Repository[InvitationModel, tuple[uuid.UUID, uuid.UUID]], InvitationRepository):
    async def get(self, org_id: uuid.UUID, invitation_id: uuid.UUID) -> Invitation | None:
        row = await self._require_session().get(InvitationModel, (org_id, invitation_id), populate_existing=True)
        return _mapper.project(row, Invitation) if row is not None else None

    async def find_open_for(
        self, org_id: uuid.UUID, *, email: str | None, issuer: str, subject: str
    ) -> Invitation | None:
        """The open, unexpired invitation for this email or this issuer and subject, oldest first. Emails compare as
        ``joining.email_key`` compares them (trimmed, NFC, case-folded; D342), the one comparison of invitations,
        joins and the member check: SQL narrows to the lowercase match and to addresses beyond ASCII, and the key
        decides."""
        matches = [and_(InvitationModel.oidc_issuer == issuer, InvitationModel.oidc_subject == subject)]
        key = email_key(email)
        if key is not None:
            trimmed = func.btrim(InvitationModel.email)
            matches.append(
                and_(
                    InvitationModel.email.is_not(None),
                    or_(func.lower(trimmed) == key, func.octet_length(trimmed) != func.char_length(trimmed)),
                )
            )
        rows = await self._require_session().scalars(
            select(InvitationModel)
            .where(
                InvitationModel.org_id == org_id,
                InvitationModel.accepted_at.is_(None),
                InvitationModel.expires_at > func.now(),
                or_(*matches),
            )
            .order_by(InvitationModel.created_at, InvitationModel.id)
        )
        for row in rows:
            by_identity = (row.oidc_issuer, row.oidc_subject) == (issuer, subject)
            if by_identity or (key is not None and email_key(row.email) == key):
                return _mapper.project(row, Invitation)
        return None

    async def unaccepted_for(self, org_id: uuid.UUID, email: str) -> Invitation | None:
        """The unaccepted invitation of this email, expired or not, an open one first (D437). Emails compare as
        ``find_open_for`` compares them: SQL narrows, ``joining.email_key`` decides."""
        key = email_key(email)
        if key is None:
            return None
        trimmed = func.btrim(InvitationModel.email)
        rows = await self._require_session().scalars(
            select(InvitationModel)
            .where(
                InvitationModel.org_id == org_id,
                InvitationModel.accepted_at.is_(None),
                InvitationModel.email.is_not(None),
                or_(func.lower(trimmed) == key, func.octet_length(trimmed) != func.char_length(trimmed)),
            )
            .order_by((InvitationModel.expires_at > func.now()).desc(), InvitationModel.created_at, InvitationModel.id)
        )
        for row in rows:
            if email_key(row.email) == key:
                return _mapper.project(row, Invitation)
        return None

    async def add(self, invitation: Invitation) -> None:
        """Insert in a savepoint; a unique violation of ``invitations_open_uq`` (another admin's invitation of that
        email committed first) answers ``invitation-open`` naming the one that won, re-read in this unit, as
        ``imports_open_uq`` answers ``import-open``."""
        session = self._require_session()
        try:
            async with session.begin_nested():
                await session.execute(
                    insert(InvitationModel).values(
                        org_id=invitation.org_id,
                        id=invitation.id,
                        email=invitation.email,
                        oidc_issuer=invitation.oidc_issuer,
                        oidc_subject=invitation.oidc_subject,
                        org_role=invitation.org_role.value,
                        team_id=invitation.team_id,
                        team_role=invitation.team_role.value if invitation.team_role is not None else None,
                        invited_by=invitation.invited_by,
                        expires_at=invitation.expires_at,
                        accepted_at=invitation.accepted_at,
                        member_id=invitation.member_id,
                        created_at=invitation.created_at,
                    )
                )
        except IntegrityError as error:
            if not _open_invitation_taken(error) or invitation.email is None:
                raise
            winner = await session.scalar(
                select(InvitationModel.id)
                .where(
                    InvitationModel.org_id == invitation.org_id,
                    InvitationModel.accepted_at.is_(None),
                    func.lower(InvitationModel.email) == func.lower(invitation.email),
                )
                .order_by(InvitationModel.created_at, InvitationModel.id)
                .limit(1)
            )
            if winner is None:
                raise
            raise invitation_open(winner) from error

    async def accept(self, org_id: uuid.UUID, invitation_id: uuid.UUID, member_id: uuid.UUID, at: dt.datetime) -> bool:
        """Mark it accepted once (a guarded update); False when another sign-in took it first."""
        result = await self._require_session().execute(
            update(InvitationModel)
            .where(
                InvitationModel.org_id == org_id,
                InvitationModel.id == invitation_id,
                InvitationModel.accepted_at.is_(None),
            )
            .values(accepted_at=at, member_id=member_id)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1  # type: ignore[attr-defined]

    async def list_open(self, org_id: uuid.UUID, page: PageRequest) -> Page[Invitation]:
        """Open invitations, newest first."""
        order = sort("created_at")
        after = position(page, InvitationModel, org_id=org_id, sort_property="created_at")

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            return statement.where(root.org_id == org_id, root.accepted_at.is_(None))

        window = await self.scroll(order, after, size=page.limit, spec=bound(Specification(apply), after, order))
        return page_of(window, lambda row: _mapper.project(row, Invitation), sort_property="created_at")

    async def delete_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID, email: str | None) -> int:
        """Erasure: the invitations the member accepted, and those whose email is theirs as ``joining.email_key``
        compares them (trimmed, NFC, case-folded; D342), as ``find_open_for`` does: SQL narrows to the lowercase match
        and to addresses beyond ASCII, the key decides, and the invitations it chose go by id."""
        session = self._require_session()
        named = [InvitationModel.member_id == member_id]
        key = email_key(email)
        if key is not None:
            trimmed = func.btrim(InvitationModel.email)
            candidates = await session.execute(
                select(InvitationModel.id, InvitationModel.email).where(
                    InvitationModel.org_id == org_id,
                    InvitationModel.email.is_not(None),
                    or_(func.lower(trimmed) == key, func.octet_length(trimmed) != func.char_length(trimmed)),
                )
            )
            theirs = [row.id for row in candidates if email_key(row.email) == key]
            if theirs:
                named.append(InvitationModel.id.in_(theirs))
        result = await session.execute(
            delete(InvitationModel)
            .where(InvitationModel.org_id == org_id, or_(*named))
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    async def delete(self, org_id: uuid.UUID, invitation_id: uuid.UUID) -> bool:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's delete
        result = await self._require_session().execute(
            delete(InvitationModel).where(
                InvitationModel.org_id == org_id,
                InvitationModel.id == invitation_id,
                InvitationModel.accepted_at.is_(None),
            )
        )
        return result.rowcount == 1  # type: ignore[attr-defined]


# -- agents -----------------------------------------------------------------------------------------------------------
def _holding(org_id: uuid.UUID, owner: uuid.UUID | None, host_kind: str, device_id: uuid.UUID | None) -> Select[Any]:
    """The agent of a member or service account, host kind and device, or of no device. The device is an equality or
    ``IS NULL``, an index condition of the full key (``IS NOT DISTINCT FROM`` is none: it read every agent of the host
    kind in the organization), so a device's agent is one entry; under row-level security ``coalesce`` stays a filter,
    so the agent on no device reads the organization's agents of the host kind on none."""
    device = AgentModel.device_id.is_(None) if device_id is None else AgentModel.device_id == device_id
    return (
        select(AgentModel)
        .where(
            AgentModel.org_id == org_id,
            func.coalesce(AgentModel.member_id, AgentModel.service_account_id) == owner,
            AgentModel.host_kind == host_kind,
            device,
        )
        .order_by(AgentModel.created_at, AgentModel.id)
        .limit(1)
    )


def _an_agent() -> ColumnElement[bool]:
    """Not a person's direct record (host kind ``direct``, her console sign-in or her CLI outside an agent): the
    record stays for each session's attribution, but it is the person herself, so no list of agents answers it
    (D726). Reads by id and by key (``get``, ``get_many``, ``find``) still find it."""
    return AgentModel.host_kind != DIRECT_HOST


def _listed_agents(org_id: uuid.UUID, member_id: uuid.UUID | None) -> Specification[Any]:
    """The organization's agents, or one member's, that ``listAgents`` answers."""

    def apply(root: Any, statement: Select[Any]) -> Select[Any]:
        criteria = [root.org_id == org_id, _an_agent()]
        if member_id is not None:
            criteria.append(root.member_id == member_id)
        return statement.where(*criteria)

    return Specification(apply)


def _held_capabilities() -> Any:
    """The array of an agent's capabilities, in order, as a column of a statement that reads ``agents``."""
    return func.array(
        select(AgentCapabilityModel.capability)
        .where(AgentCapabilityModel.org_id == AgentModel.org_id, AgentCapabilityModel.agent_id == AgentModel.id)
        .order_by(AgentCapabilityModel.capability)
        .scalar_subquery()
    )


def _agent(row: AgentModel, capabilities: Sequence[str] | None) -> Agent:
    """An agent of its row and its capabilities."""
    agent = _mapper.project(row, Agent)
    agent.surfaces = tuple(row.surfaces or ())
    agent.capabilities = tuple(capabilities or ())
    return agent


@repository
class SqlAgents(Repository[AgentModel, tuple[uuid.UUID, uuid.UUID]], AgentRepository):
    """``agents`` with the surfaces its member declares, and ``agent_capabilities`` (R46.1): agents read by id come
    with their capabilities in the same statement, other reads in one more query per batch, and a save replaces them
    by their difference, so a capability it keeps keeps its version."""

    async def _agents(self, org_id: uuid.UUID, rows: Sequence[AgentModel], moment: Moment | None = None) -> list[Agent]:
        """Agents of rows with their capabilities; as of ``moment``, the capabilities they had then."""
        if not rows:
            return []
        capabilities: dict[uuid.UUID, list[str]] = {row.id: [] for row in rows}
        if moment is not None:
            for row in await AsOfReader(self._require_session()).models(
                AgentCapabilityModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.agent_id.in_(list(capabilities))),
                order_by=lambda c: [c.agent_id, c.capability],
            ):
                capabilities[row.agent_id].append(row.capability)
        else:
            for agent_id, capability in await self._require_session().execute(
                select(AgentCapabilityModel.agent_id, AgentCapabilityModel.capability)
                .where(AgentCapabilityModel.org_id == org_id, AgentCapabilityModel.agent_id.in_(list(capabilities)))
                .order_by(AgentCapabilityModel.agent_id, AgentCapabilityModel.capability)
            ):
                capabilities[agent_id].append(capability)
        return [_agent(row, capabilities[row.id]) for row in rows]

    async def _write_capabilities(self, agent: Agent) -> None:
        """The agent's capabilities as declared: the missing ones deleted, the new ones inserted."""
        session = self._require_session()
        stored = set(
            await session.scalars(
                select(AgentCapabilityModel.capability).where(
                    AgentCapabilityModel.org_id == agent.org_id, AgentCapabilityModel.agent_id == agent.id
                )
            )
        )
        wanted = set(agent.capabilities)
        if gone := sorted(stored - wanted):
            await session.execute(
                delete(AgentCapabilityModel).where(
                    AgentCapabilityModel.org_id == agent.org_id,
                    AgentCapabilityModel.agent_id == agent.id,
                    AgentCapabilityModel.capability.in_(gone),
                )
            )
        if added := sorted(wanted - stored):
            await session.execute(
                insert(AgentCapabilityModel),
                [{"org_id": agent.org_id, "agent_id": agent.id, "capability": capability} for capability in added],
            )

    async def get(self, org_id: uuid.UUID, agent_id: uuid.UUID) -> Agent | None:
        row = await self._require_session().get(AgentModel, (org_id, agent_id), populate_existing=True)
        found = await self._agents(org_id, [row] if row is not None else [])
        return found[0] if found else None

    async def get_many(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Agent]:
        """Agents by id with their capabilities, in one statement: every answer that names an agent (a conflict's
        holder, a journal entry's actor) reads it here."""
        if not agent_ids:
            return {}
        rows = await self._require_session().execute(
            select(AgentModel, _held_capabilities()).where(
                AgentModel.org_id == org_id, AgentModel.id.in_(list(dict.fromkeys(agent_ids)))
            )
        )
        return {model.id: _agent(model, held) for model, held in rows}

    async def get_many_with_members_and_devices(
        self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]
    ) -> AgentsWithMembersAndDevices:
        """One statement: the agents with their capabilities, and each agent's member and device by an outer join,
        so a conflict's holder or an entry's actor costs identity one round trip."""
        agents: dict[uuid.UUID, Agent] = {}
        members: dict[uuid.UUID, Member] = {}
        devices: dict[uuid.UUID, Device] = {}
        if not agent_ids:
            return AgentsWithMembersAndDevices(agents, members, devices)
        rows = await self._require_session().execute(
            select(AgentModel, _held_capabilities(), MemberModel, DeviceModel)
            .outerjoin(
                MemberModel, and_(MemberModel.org_id == AgentModel.org_id, MemberModel.id == AgentModel.member_id)
            )
            .outerjoin(
                DeviceModel, and_(DeviceModel.org_id == AgentModel.org_id, DeviceModel.id == AgentModel.device_id)
            )
            .where(AgentModel.org_id == org_id, AgentModel.id.in_(list(dict.fromkeys(agent_ids))))
        )
        for model, held, member, device in rows:
            agents[model.id] = _agent(model, held)
            if member is not None:
                members[member.id] = _mapper.project(member, Member)
            if device is not None:
                devices[device.id] = _mapper.project(device, Device)
        return AgentsWithMembersAndDevices(agents, members, devices)

    async def find(
        self,
        org_id: uuid.UUID,
        *,
        member_id: uuid.UUID | None,
        service_account_id: uuid.UUID | None,
        host_kind: str,
        device_id: uuid.UUID | None,
    ) -> Agent | None:
        """The agent of one member or service account, host kind and device or connector (R46.9, the full key
        ``agents_owner_device_uq``; a null device, the agent that runs on none); never by its label."""
        owner = member_id if member_id is not None else service_account_id
        row = await self._require_session().scalar(_holding(org_id, owner, host_kind, device_id))
        found = await self._agents(org_id, [row] if row is not None else [])
        return found[0] if found else None

    async def add(self, agent: Agent) -> Agent:
        """Insert with its device, surfaces and capabilities, and answer the stored agent: ``agent``, or the one that
        already holds its member or service account, host kind and device (a concurrent first session). The insert
        names the full key as its conflict target; its ``WHERE device_id IS NOT NULL`` also infers 0056's
        ``agents_device_uq`` in the moments after revision 0063 commits and before the full key is built, and the
        full key, once valid, holds the agent on no device too (``NULLS NOT DISTINCT``)."""
        session = self._require_session()
        inserted = await session.execute(
            text(
                "INSERT INTO baton.agents (org_id, id, member_id, service_account_id, host_kind, label, device_id, "
                "created_at, version, capacity, surfaces) VALUES (:org_id, :id, :member_id, :service_account_id, "
                ":host_kind, :label, :device_id, :created_at, :version, :capacity, CAST(:surfaces AS text[])) "
                "ON CONFLICT (org_id, coalesce(member_id, service_account_id), host_kind, device_id) "
                "WHERE device_id IS NOT NULL DO NOTHING RETURNING id"
            ),
            {
                "org_id": agent.org_id,
                "id": agent.id,
                "member_id": agent.member_id,
                "service_account_id": agent.service_account_id,
                "host_kind": agent.host_kind,
                "label": agent.label,
                "device_id": agent.device_id,
                "created_at": agent.created_at,
                "version": agent.version,
                "capacity": agent.capacity,
                "surfaces": list(agent.surfaces),
            },
        )
        if inserted.first() is not None:
            if agent.capabilities:
                await self._write_capabilities(agent)
            return agent
        owner = agent.member_id if agent.member_id is not None else agent.service_account_id
        row = await session.scalar(_holding(agent.org_id, owner, agent.host_kind, agent.device_id))
        if row is None:
            raise Unavailable("The agent could not be registered; try again.")
        return (await self._agents(agent.org_id, [row]))[0]

    async def save(self, agent: Agent, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        """The agent's label, host kind, capacity and surfaces at ``based_on`` (``StaleVersion`` otherwise), then its
        capabilities by their difference."""
        await write_versioned(
            self._require_session(),
            AgentModel,
            {"org_id": agent.org_id, "id": agent.id},
            {
                "label": agent.label,
                "host_kind": agent.host_kind,
                "capacity": agent.capacity,
                "surfaces": list(agent.surfaces),
                "version": agent.version,
            },
            based_on=based_on,
        )
        await self._write_capabilities(agent)

    async def ids_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[uuid.UUID]]:
        """Each member's agent ids, by id, in one read (the agent key leads with the agent's member), never the
        member's direct record (``_an_agent``); members without an agent are absent."""
        wanted = sorted(set(member_ids))
        if not wanted:
            return {}
        found: dict[uuid.UUID, list[uuid.UUID]] = {}
        for member_id, agent_id in await self._require_session().execute(
            select(AgentModel.member_id, AgentModel.id)
            .where(
                AgentModel.org_id == org_id,
                func.coalesce(AgentModel.member_id, AgentModel.service_account_id).in_(wanted),
                AgentModel.member_id.in_(wanted),
                _an_agent(),
            )
            .order_by(AgentModel.member_id, AgentModel.id)
        ):
            if member_id is not None:  # the filter names members, so every row has one
                found.setdefault(member_id, []).append(agent_id)
        return found

    async def list(
        self, org_id: uuid.UUID, page: PageRequest, *, member_id: uuid.UUID | None = None, moment: Moment | None = None
    ) -> Page[Agent]:
        """Oldest first (``listAgents``), never a person's direct record (``_an_agent``), so its pages and cursors
        skip it. As of ``moment``, the agents then, with their capabilities then."""
        if moment is not None:
            session = self._require_session()
            listed = _equal_then(org_id, member_id=member_id)
            rows, cursor = await keyset_as_of(
                session,
                AgentModel,
                moment,
                lambda t: and_(listed(t), t.c.host_kind != DIRECT_HOST),
                page,
                org_id=org_id,
                keys=[AsOfKey("created_at")],
            )
            return Page(await self._agents(org_id, rows, moment), cursor)
        order = sort("created_at", descending=False)
        after = position(page, AgentModel, org_id=org_id, sort_property="created_at")
        window = await self.scroll(
            order, after, size=page.limit, spec=bound(_listed_agents(org_id, member_id), after, order)
        )
        agents = {agent.id: agent for agent in await self._agents(org_id, list(window.items))}
        return page_of(window, lambda row: agents[row.id], sort_property="created_at")


# -- devices ----------------------------------------------------------------------------------------------------------
def _device_values(device: Device) -> dict[str, Any]:
    return {
        "org_id": device.org_id,
        "id": device.id,
        "member_id": device.member_id,
        "service_account_id": device.service_account_id,
        "kind": device.kind.value,
        "name": device.name,
        "platform": device.platform,
        "os_version": device.os_version,
        "install_id_hash": device.install_id_hash,
        "mcp_client_id": device.mcp_client_id,
        "connector_auth": device.connector_auth.value if device.connector_auth is not None else None,
        "connector_host": device.connector_host,
        "runner_platform": device.runner_platform,
        "runner_environment_id": device.runner_environment_id,
        "status": device.status.value,
        "created_at": device.created_at,
        "last_seen_at": device.last_seen_at,
        "revoked_at": device.revoked_at,
    }


@repository
class SqlDevices(Repository[DeviceModel, tuple[uuid.UUID, uuid.UUID]], DeviceRepository):
    async def get(self, org_id: uuid.UUID, device_id: uuid.UUID, *, moment: Moment | None = None) -> Device | None:
        """The device; as of ``moment``, as it stood then (None when it did not exist then)."""
        if moment is not None:
            past = await AsOfReader(self._require_session()).one(
                DeviceModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id == device_id)
            )
            return _mapper.project(past, Device) if past is not None else None
        row = await self._require_session().get(DeviceModel, (org_id, device_id), populate_existing=True)
        return _mapper.project(row, Device) if row is not None else None

    async def lock(self, org_id: uuid.UUID, device_id: uuid.UUID, *, shared: bool = False) -> Device | None:
        row = await self._require_session().scalar(
            select(DeviceModel)
            .where(DeviceModel.org_id == org_id, DeviceModel.id == device_id)
            .with_for_update(read=shared)
            .execution_options(populate_existing=True)
        )
        return _mapper.project(row, Device) if row is not None else None

    async def get_many(self, org_id: uuid.UUID, device_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Device]:
        if not device_ids:
            return {}
        rows = await self._require_session().scalars(
            select(DeviceModel).where(DeviceModel.org_id == org_id, DeviceModel.id.in_(list(dict.fromkeys(device_ids))))
        )
        return {row.id: _mapper.project(row, Device) for row in rows}

    async def _active(self, *criteria: Any) -> Device | None:
        row = await self._require_session().scalar(
            select(DeviceModel).where(*criteria, DeviceModel.status == DeviceStatus.ACTIVE.value)
        )
        return _mapper.project(row, Device) if row is not None else None

    async def find_by_install(self, org_id: uuid.UUID, member_id: uuid.UUID, install_id_hash: bytes) -> Device | None:
        """The member's active device of one installation (``devices_install_uq``)."""
        return await self._active(
            DeviceModel.org_id == org_id,
            func.coalesce(DeviceModel.member_id, DeviceModel.service_account_id) == member_id,
            DeviceModel.install_id_hash == install_id_hash,
        )

    async def find_connector(self, org_id: uuid.UUID, member_id: uuid.UUID, client_id: str) -> Device | None:
        """The member's active connector of one OAuth client (``devices_connector_uq``)."""
        return await self._active(
            DeviceModel.org_id == org_id,
            func.coalesce(DeviceModel.member_id, DeviceModel.service_account_id) == member_id,
            DeviceModel.kind == DeviceKind.CONNECTOR.value,
            DeviceModel.mcp_client_id == client_id,
        )

    async def find_cloud(self, org_id: uuid.UUID, member_id: uuid.UUID, runner_platform: str) -> Device | None:
        """The member's active cloud device of one runner platform; the oldest, so two first cloud starts that raced
        each other converge on one device from then on."""
        row = await self._require_session().scalar(
            select(DeviceModel)
            .where(
                DeviceModel.org_id == org_id,
                DeviceModel.member_id == member_id,
                DeviceModel.kind == DeviceKind.CLOUD.value,
                DeviceModel.runner_platform == runner_platform,
                DeviceModel.status == DeviceStatus.ACTIVE.value,
            )
            .order_by(DeviceModel.created_at, DeviceModel.id)
            .limit(1)
        )
        return _mapper.project(row, Device) if row is not None else None

    async def count_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """The member's active devices (``devices_member_ix``)."""
        return int(
            await self._require_session().scalar(
                select(func.count()).where(
                    DeviceModel.org_id == org_id,
                    DeviceModel.member_id == member_id,
                    DeviceModel.status == DeviceStatus.ACTIVE.value,
                )
            )
            or 0
        )

    async def add(self, device: Device) -> None:
        await self._require_session().execute(
            insert(DeviceModel).values(**_device_values(device), version=device.version)
        )

    async def save(self, device: Device, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        values = _changes(_device_values(device), "org_id", "id", "created_at")
        await write_versioned(
            self._require_session(),
            DeviceModel,
            {"org_id": device.org_id, "id": device.id},
            {**values, "version": device.version},
            based_on=based_on,
        )

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        member_id: uuid.UUID | None = None,
        status: str | None = None,
        moment: Moment | None = None,
    ) -> Page[Device]:
        """Newest first (``listDevices``); as of ``moment``, the devices then, as they stood."""
        if moment is not None:
            return await page_as_of(
                self._require_session(),
                DeviceModel,
                moment,
                _equal_then(org_id, member_id=member_id, status=status),
                page,
                org_id=org_id,
                sort_property="created_at",
                item=lambda row: _mapper.project(row, Device),
                descending=True,
            )
        order = sort("created_at")
        after = position(page, DeviceModel, org_id=org_id, sort_property="created_at")
        spec = _org_scoped(org_id, member_id=member_id, status=status)
        window = await self.scroll(order, after, size=page.limit, spec=bound(spec, after, order))
        return page_of(window, lambda row: _mapper.project(row, Device), sort_property="created_at")

    async def pseudonymize_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """Erasure: each of the member's devices is renamed ``former device <k>``, k from 1 in the order the devices
        were created (then by id), in one statement."""
        result = await self._require_session().execute(
            text(
                "UPDATE baton.devices d SET name = 'former device ' || n.k "
                "FROM (SELECT id, row_number() OVER (ORDER BY created_at, id) AS k FROM baton.devices "
                "       WHERE org_id = :org_id AND member_id = :member_id) n "
                "WHERE d.org_id = :org_id AND d.id = n.id"
            ),
            {"org_id": org_id, "member_id": member_id},
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    async def touch(self, org_id: uuid.UUID, device_id: uuid.UUID, at: dt.datetime) -> None:
        """``last_seen_at`` moves forward only, so concurrent calls never set it back."""
        await self._require_session().execute(
            update(DeviceModel)
            .where(
                DeviceModel.org_id == org_id,
                DeviceModel.id == device_id,
                or_(DeviceModel.last_seen_at.is_(None), DeviceModel.last_seen_at < at),
            )
            .values(last_seen_at=at)
            .execution_options(synchronize_session=False)
        )


# -- tokens -----------------------------------------------------------------------------------------------------------
def _token_values(token: Token) -> dict[str, Any]:
    return {
        "org_id": token.org_id,
        "id": token.id,
        "kind": token.kind.value,
        "token_hash": token.token_hash,
        "subject_member_id": token.subject_member_id,
        "subject_service_account_id": token.subject_service_account_id,
        "actor_agent_id": token.actor_agent_id,
        "actor_service_account_id": token.actor_service_account_id,
        "device_id": token.device_id,
        "session_id": token.session_id,
        "delegation_id": token.delegation_id,
        "scopes": sorted(scope.value for scope in token.scopes),
        "project_ids": sorted(token.project_ids) if token.project_ids is not None else None,
        "created_at": token.created_at,
        "expires_at": token.expires_at,
        "sliding_days": token.sliding_days,
        "last_used_at": token.last_used_at,
        "rotated_from_token_id": token.rotated_from_token_id,
        "successor_token_id": token.successor_token_id,
        "family_id": token.family_id if token.family_id is not None else token.id,
        "grace_until": token.grace_until,
        "revoked_at": token.revoked_at,
        "revoked_reason": token.revoked_reason.value if token.revoked_reason is not None else None,
    }


_LOCK_WORK_SESSION_SHARED = text(
    "SELECT ended_at IS NULL FROM baton.sessions WHERE org_id = :org AND id = :session FOR SHARE"
)
_LOCK_WORK_SESSION = text(
    "SELECT ended_at IS NULL FROM baton.sessions WHERE org_id = :org AND id = :session FOR NO KEY UPDATE"
)


@repository
class SqlTokens(Repository[TokenModel, tuple[uuid.UUID, uuid.UUID]], TokenStore, TokenRevocationNotifier):
    async def resolve(self, token_hash: bytes) -> ResolvedToken | None:
        """``baton_resolve_token``: the token's organization before any is known (a resolver unit)."""
        row = (
            await self._require_session().execute(
                text("SELECT org_id, token_id, kind FROM baton.baton_resolve_token(:hash)"), {"hash": token_hash}
            )
        ).first()
        return ResolvedToken(row.org_id, row.token_id, TokenKind(row.kind)) if row is not None else None

    async def get(self, org_id: uuid.UUID, token_id: uuid.UUID) -> Token | None:
        row = await self._require_session().get(TokenModel, (org_id, token_id), populate_existing=True)
        return _mapper.project(row, Token) if row is not None else None

    async def add(self, token: Token) -> None:
        await self._require_session().execute(insert(TokenModel).values(_token_values(token)))

    async def save(self, token: Token) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        """Write the token. A token that names a successor is written only while its stored row names none or that
        same one, so two rotations of one token racing each other write one successor: the later write waits for
        the earlier's row lock, finds the successor set, and raises ``TokenReuseDetected``, which the caller answers
        as a second rotation in sequence (the family is revoked, C-BE-11)."""
        values = _changes(_token_values(token), "org_id", "id", "kind", "token_hash", "created_at")
        criteria: list[Any] = [TokenModel.org_id == token.org_id, TokenModel.id == token.id]
        if token.successor_token_id is not None:
            criteria.append(
                or_(
                    TokenModel.successor_token_id.is_(None),
                    TokenModel.successor_token_id == token.successor_token_id,
                )
            )
            # Only a live token, or one in a rotation's grace, gets a successor: a revocation that committed while
            # this write waited for the row (a revoked delegation, an ended session) keeps its reason and wins.
            criteria.append(
                or_(
                    TokenModel.revoked_at.is_(None),
                    TokenModel.revoked_reason.in_([RevocationReason.ROTATED.value, RevocationReason.REISSUED.value]),
                )
            )
        result = await self._require_session().execute(
            update(TokenModel).where(*criteria).values(values).execution_options(synchronize_session=False)
        )
        if token.successor_token_id is not None and result.rowcount != 1:  # type: ignore[attr-defined]
            stored = await self.get(token.org_id, token.id)
            if (
                stored is not None
                and stored.revoked_at is not None
                and stored.revoked_reason
                not in (
                    RevocationReason.ROTATED,
                    RevocationReason.REISSUED,
                )
            ):
                raise TokenRevokedMeanwhile(token.id)
            raise TokenReuseDetected(token.family)

    async def _revoke(self, criteria: Sequence[Any], at: dt.datetime, reason: RevocationReason) -> Sequence[Token]:
        """Revoke the live tokens matching ``criteria``, and end the grace of the rotated ones still in it: a
        rotated parent keeps working for ten minutes after its rotation, so a revocation that left it would leave
        a copied parent working after its family, device or member was revoked (AB-13). Its ``revoked_at`` stays
        the rotation's; its reason becomes this revocation's."""
        in_grace = and_(
            TokenModel.revoked_reason == RevocationReason.ROTATED.value,
            TokenModel.grace_until.is_not(None),
            TokenModel.grace_until > at,
        )
        rows = await self._require_session().scalars(
            update(TokenModel)
            .where(*criteria, or_(TokenModel.revoked_at.is_(None), in_grace))
            .values(
                revoked_at=func.coalesce(TokenModel.revoked_at, at),
                revoked_reason=reason.value,
                grace_until=None,
            )
            .returning(TokenModel)
            .execution_options(synchronize_session=False)
        )
        tokens = sorted((_mapper.project(row, Token) for row in rows), key=lambda token: token.id)
        return tokens

    async def lock_work_session(self, org_id: uuid.UUID, session_id: uuid.UUID, *, shared: bool) -> bool:
        """The work session's row ``FOR SHARE`` or ``FOR NO KEY UPDATE`` (the lock a session's end takes when it
        writes the row); ``True`` while the session has not ended. A missing session counts as ended."""
        statement = _LOCK_WORK_SESSION_SHARED if shared else _LOCK_WORK_SESSION
        live = await self._require_session().scalar(statement, {"org": org_id, "session": session_id})
        return bool(live)

    async def revoke_family(
        self, org_id: uuid.UUID, family_id: uuid.UUID, at: dt.datetime, reason: RevocationReason
    ) -> Sequence[Token]:
        return await self._revoke([TokenModel.org_id == org_id, TokenModel.family_id == family_id], at, reason)

    async def revoke_where(
        self,
        org_id: uuid.UUID,
        at: dt.datetime,
        reason: RevocationReason,
        *,
        device_id: uuid.UUID | None = None,
        session_id: uuid.UUID | None = None,
        member_id: uuid.UUID | None = None,
        service_account_id: uuid.UUID | None = None,
        delegation_id: uuid.UUID | None = None,
    ) -> Sequence[Token]:
        """Revoke the live tokens matching every given filter (``service_account_id`` matches the subject or the
        actor); returns them."""
        if all(value is None for value in (device_id, session_id, member_id, service_account_id, delegation_id)):
            raise ValueError("revoke the tokens of a device, session, member, service account or delegation only")
        criteria: list[Any] = [TokenModel.org_id == org_id]
        if device_id is not None:
            criteria.append(TokenModel.device_id == device_id)
        if session_id is not None:
            criteria.append(TokenModel.session_id == session_id)
        if member_id is not None:
            criteria.append(TokenModel.subject_member_id == member_id)
        if service_account_id is not None:
            criteria.append(
                or_(
                    TokenModel.subject_service_account_id == service_account_id,
                    TokenModel.actor_service_account_id == service_account_id,
                )
            )
        if delegation_id is not None:
            criteria.append(TokenModel.delegation_id == delegation_id)
        return await self._revoke(criteria, at, reason)

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        member_id: uuid.UUID | None = None,
        kind: TokenKind | None = None,
        device_id: uuid.UUID | None = None,
        moment: Moment | None = None,
    ) -> Page[Token]:
        """Newest first (``listTokens``); as of ``moment``, the tokens then, as they stood (their last use, which
        history does not keep, as of the version then)."""
        if moment is not None:
            return await page_as_of(
                self._require_session(),
                TokenModel,
                moment,
                _equal_then(
                    org_id,
                    subject_member_id=member_id,
                    kind=kind.value if kind is not None else None,
                    device_id=device_id,
                ),
                page,
                org_id=org_id,
                sort_property="created_at",
                item=lambda row: _mapper.project(row, Token),
                descending=True,
            )
        order = sort("created_at")
        after = position(page, TokenModel, org_id=org_id, sort_property="created_at")
        spec = _org_scoped(
            org_id, subject_member_id=member_id, kind=kind.value if kind is not None else None, device_id=device_id
        )
        window = await self.scroll(order, after, size=page.limit, spec=bound(spec, after, order))
        return page_of(window, lambda row: _mapper.project(row, Token), sort_property="created_at")

    async def record_use(
        self, org_id: uuid.UUID, token_id: uuid.UUID, at: dt.datetime, expires_at: dt.datetime
    ) -> None:
        """``last_used_at`` and the sliding expiry, at most once a minute per token (a guarded update)."""
        await self._require_session().execute(
            update(TokenModel)
            .where(
                TokenModel.org_id == org_id,
                TokenModel.id == token_id,
                or_(TokenModel.last_used_at.is_(None), TokenModel.last_used_at <= at - dt.timedelta(minutes=1)),
            )
            .values(last_used_at=at, expires_at=func.greatest(TokenModel.expires_at, expires_at))
            .execution_options(synchronize_session=False)
        )

    async def token_revoked(self, org_id: uuid.UUID, token_ids: Sequence[uuid.UUID]) -> None:
        """``NOTIFY baton_token_revoked`` per token, sent when the unit commits."""
        session = self._require_session()
        for token_id in dict.fromkeys(token_ids):
            await notify_on(session, Channel.TOKEN_REVOKED, f"{org_id}:{token_id}")


# -- delegations and service accounts -------------------------------------------------------------------------------
@repository
class SqlDelegations(Repository[DelegationModel, tuple[uuid.UUID, uuid.UUID]], DelegationRepository):
    async def get(self, org_id: uuid.UUID, delegation_id: uuid.UUID) -> Delegation | None:
        row = await self._require_session().get(DelegationModel, (org_id, delegation_id), populate_existing=True)
        return _mapper.project(row, Delegation) if row is not None else None

    async def lock_shared(self, org_id: uuid.UUID, delegation_id: uuid.UUID) -> Delegation | None:
        row = await self._require_session().scalar(
            select(DelegationModel)
            .where(DelegationModel.org_id == org_id, DelegationModel.id == delegation_id)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        return _mapper.project(row, Delegation) if row is not None else None

    async def add(self, delegation: Delegation) -> None:
        await self._require_session().execute(
            insert(DelegationModel).values(
                org_id=delegation.org_id,
                id=delegation.id,
                member_id=delegation.member_id,
                service_account_id=delegation.service_account_id,
                scopes=sorted(scope.value for scope in delegation.scopes),
                project_ids=sorted(delegation.project_ids),
                expires_at=delegation.expires_at,
                created_at=delegation.created_at,
                revoked_at=delegation.revoked_at,
            )
        )

    async def revoke(self, org_id: uuid.UUID, delegation_id: uuid.UUID, at: dt.datetime) -> bool:
        result = await self._require_session().execute(
            update(DelegationModel)
            .where(
                DelegationModel.org_id == org_id,
                DelegationModel.id == delegation_id,
                DelegationModel.revoked_at.is_(None),
            )
            .values(revoked_at=at)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1  # type: ignore[attr-defined]

    async def revoke_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID, at: dt.datetime) -> Sequence[uuid.UUID]:
        rows = await self._require_session().scalars(
            update(DelegationModel)
            .where(
                DelegationModel.org_id == org_id,
                DelegationModel.member_id == member_id,
                DelegationModel.revoked_at.is_(None),
            )
            .values(revoked_at=at)
            .returning(DelegationModel.id)
            .execution_options(synchronize_session=False)
        )
        return sorted(rows)

    async def list(
        self,
        org_id: uuid.UUID,
        page: PageRequest,
        *,
        member_id: uuid.UUID | None = None,
        service_account_id: uuid.UUID | None = None,
        moment: Moment | None = None,
    ) -> Page[Delegation]:
        """Newest first (``listDelegations``); as of ``moment``, the delegations then, as they stood."""
        if moment is not None:
            return await page_as_of(
                self._require_session(),
                DelegationModel,
                moment,
                _equal_then(org_id, member_id=member_id, service_account_id=service_account_id),
                page,
                org_id=org_id,
                sort_property="created_at",
                item=lambda row: _mapper.project(row, Delegation),
                descending=True,
            )
        order = sort("created_at")
        after = position(page, DelegationModel, org_id=org_id, sort_property="created_at")
        spec = _org_scoped(org_id, member_id=member_id, service_account_id=service_account_id)
        window = await self.scroll(order, after, size=page.limit, spec=bound(spec, after, order))
        return page_of(window, lambda row: _mapper.project(row, Delegation), sort_property="created_at")


@repository
class SqlServiceAccounts(Repository[ServiceAccountModel, tuple[uuid.UUID, uuid.UUID]], ServiceAccountRepository):
    async def get(self, org_id: uuid.UUID, service_account_id: uuid.UUID) -> ServiceAccount | None:
        row = await self._require_session().get(
            ServiceAccountModel, (org_id, service_account_id), populate_existing=True
        )
        return _mapper.project(row, ServiceAccount) if row is not None else None

    async def get_many(
        self, org_id: uuid.UUID, service_account_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, ServiceAccount]:
        if not service_account_ids:
            return {}
        rows = await self._require_session().scalars(
            select(ServiceAccountModel).where(
                ServiceAccountModel.org_id == org_id,
                ServiceAccountModel.id.in_(list(dict.fromkeys(service_account_ids))),
            )
        )
        return {row.id: _mapper.project(row, ServiceAccount) for row in rows}

    async def add(self, account: ServiceAccount) -> None:
        await self._require_session().execute(
            insert(ServiceAccountModel).values(
                org_id=account.org_id,
                id=account.id,
                name=account.name,
                status="active" if account.active else "disabled",
                created_by=account.created_by,
                created_at=account.created_at,
                version=account.version,
            )
        )

    async def save(self, account: ServiceAccount, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        await write_versioned(
            self._require_session(),
            ServiceAccountModel,
            {"org_id": account.org_id, "id": account.id},
            {"name": account.name, "status": "active" if account.active else "disabled", "version": account.version},
            based_on=based_on,
        )

    async def list(self, org_id: uuid.UUID, page: PageRequest, *, moment: Moment | None = None) -> Page[ServiceAccount]:
        """By name, then id; as of ``moment``, the service accounts then, as they stood."""
        if moment is not None:
            return await page_as_of(
                self._require_session(),
                ServiceAccountModel,
                moment,
                _equal_then(org_id),
                page,
                org_id=org_id,
                sort_property="name",
                item=lambda row: _mapper.project(row, ServiceAccount),
            )
        order = sort("name", descending=False)
        after = position(page, ServiceAccountModel, org_id=org_id, sort_property="name")
        window = await self.scroll(order, after, size=page.limit, spec=bound(_org_scoped(org_id), after, order))
        return page_of(window, lambda row: _mapper.project(row, ServiceAccount), sort_property="name")


# -- rows before an organization: device authorizations, sign-in attempts -------------------------------------------
def _authorization_values(authorization: DeviceAuthorization) -> dict[str, Any]:
    return {
        "id": authorization.id,
        "device_code_hash": authorization.device_code_hash,
        "user_code": authorization.user_code,
        "client_id": CLI_CLIENT_ID,
        "requested_name": authorization.requested_name,
        "platform": authorization.platform,
        "os_version": authorization.os_version,
        "install_id_hash": authorization.install_id_hash,
        "purpose": authorization.purpose,
        "organization_slug": authorization.organization_slug,
        "ip_country": authorization.ip_country,
        "ip_network": authorization.ip_network,
        "approved_name": authorization.approved_name,
        "status": authorization.status.value,
        "failed_approvals": authorization.failed_approvals,
        "poll_interval_s": authorization.poll_interval_s,
        "last_polled_at": authorization.last_polled_at,
        "approved_org_id": authorization.approved_org_id,
        "approved_member_id": authorization.approved_member_id,
        "device_id": authorization.device_id,
        "created_at": authorization.created_at,
        "expires_at": authorization.expires_at,
        "used_at": authorization.used_at,
    }


@repository
class SqlDeviceAuthorizations(Repository[DeviceAuthorizationModel, uuid.UUID], DeviceAuthorizationStore):
    """``device_authorizations``: no row-level security, a request precedes the organization."""

    async def add(self, authorization: DeviceAuthorization) -> None:
        await self._require_session().execute(
            insert(DeviceAuthorizationModel).values(_authorization_values(authorization))
        )

    async def by_device_code(self, device_code_hash: bytes) -> DeviceAuthorization | None:
        """Read ``FOR UPDATE``, so two polls of one approval serialize."""
        row = await self._require_session().scalar(
            select(DeviceAuthorizationModel)
            .where(DeviceAuthorizationModel.device_code_hash == device_code_hash)
            .with_for_update()  # racing polls of one approval issue one token: the second reads it consumed
            .execution_options(populate_existing=True)
        )
        return _mapper.project(row, DeviceAuthorization) if row is not None else None

    async def pending_by_user_code(self, user_code: str) -> DeviceAuthorization | None:
        row = await self._require_session().scalar(
            select(DeviceAuthorizationModel)
            .where(
                DeviceAuthorizationModel.user_code == user_code,
                DeviceAuthorizationModel.status == DeviceLoginStatus.PENDING.value,
            )
            .execution_options(populate_existing=True)
        )
        return _mapper.project(row, DeviceAuthorization) if row is not None else None

    async def save(self, authorization: DeviceAuthorization) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        values = _changes(_authorization_values(authorization), "id", "device_code_hash", "client_id", "created_at")
        await self._require_session().execute(
            update(DeviceAuthorizationModel)
            .where(DeviceAuthorizationModel.id == authorization.id)
            .values(values)
            .execution_options(synchronize_session=False)
        )

    async def latest_by_user_code(self, user_code: str) -> DeviceAuthorization | None:
        """The newest authorization with this user code, in any status, until the hourly cleanup removes it: the
        approval page says used, denied, expired or locked (ADR 0046). Codes repeat only after a request ended, so
        the newest one is the one the person typed."""
        row = await self._require_session().scalar(
            select(DeviceAuthorizationModel)
            .where(DeviceAuthorizationModel.user_code == user_code)
            .order_by(DeviceAuthorizationModel.created_at.desc(), DeviceAuthorizationModel.id.desc())
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return _mapper.project(row, DeviceAuthorization) if row is not None else None

    async def count_pending(self, at: dt.datetime) -> int:
        return int(
            await self._require_session().scalar(
                select(func.count()).where(
                    DeviceAuthorizationModel.status == DeviceLoginStatus.PENDING.value,
                    DeviceAuthorizationModel.expires_at > at,
                )
            )
            or 0
        )


@repository
class SqlConsoleSessions(Repository[ConsoleSessionModel, tuple[uuid.UUID, uuid.UUID]], ConsoleSessionStore):
    async def resolve(self, session_hash: bytes) -> tuple[uuid.UUID, uuid.UUID] | None:
        """``baton_resolve_console_session``: (org_id, console session id), before any organization is known."""
        row = (
            await self._require_session().execute(
                text("SELECT org_id, console_session_id FROM baton.baton_resolve_console_session(:hash)"),
                {"hash": session_hash},
            )
        ).first()
        return (row.org_id, row.console_session_id) if row is not None else None

    async def get(self, org_id: uuid.UUID, session_id: uuid.UUID) -> ConsoleSession | None:
        row = await self._require_session().get(ConsoleSessionModel, (org_id, session_id), populate_existing=True)
        if row is None:
            return None
        return ConsoleSession(
            org_id=row.org_id,
            id=row.id,
            session_hash=bytes(row.session_hash),
            csrf_hash=bytes(row.csrf_hash),
            member_id=row.member_id,
            baton_session_id=row.baton_session_id,
            created_at=row.created_at,
            last_seen_at=row.last_seen_at,
            expires_at=row.expires_at,
            idle_expires_at=row.idle_expires_at,
            auth_time=row.auth_time,
            ended_at=row.ended_at,
            provider_id=row.provider_id,
            purpose=SessionPurpose(row.purpose),
            identity_id=row.identity_id,
        )

    async def add(self, session: ConsoleSession) -> None:
        await self._require_session().execute(
            insert(ConsoleSessionModel).values(
                org_id=session.org_id,
                id=session.id,
                session_hash=session.session_hash,
                csrf_hash=session.csrf_hash,
                member_id=session.member_id,
                baton_session_id=session.baton_session_id,
                created_at=session.created_at,
                last_seen_at=session.last_seen_at,
                expires_at=session.expires_at,
                idle_expires_at=session.idle_expires_at,
                auth_time=session.auth_time,
                ended_at=session.ended_at,
                provider_id=session.provider_id,
                purpose=session.purpose.value,
                identity_id=session.identity_id,
            )
        )

    async def save(self, session: ConsoleSession) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        await self._require_session().execute(
            update(ConsoleSessionModel)
            .where(ConsoleSessionModel.org_id == session.org_id, ConsoleSessionModel.id == session.id)
            .values(
                csrf_hash=session.csrf_hash,
                last_seen_at=session.last_seen_at,
                expires_at=session.expires_at,
                idle_expires_at=session.idle_expires_at,
                auth_time=session.auth_time,
                ended_at=session.ended_at,
            )
            .execution_options(synchronize_session=False)
        )

    async def end_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID, at: dt.datetime) -> Sequence[uuid.UUID]:
        """End the member's open console sessions; each is announced on ``baton_console_session_ended``."""
        session = self._require_session()
        ended = sorted(
            await session.scalars(
                update(ConsoleSessionModel)
                .where(
                    ConsoleSessionModel.org_id == org_id,
                    ConsoleSessionModel.member_id == member_id,
                    ConsoleSessionModel.ended_at.is_(None),
                )
                .values(ended_at=at)
                .returning(ConsoleSessionModel.id)
                .execution_options(synchronize_session=False)
            )
        )
        for console_session_id in ended:
            await notify_on(session, Channel.CONSOLE_SESSION_ENDED, f"{org_id}:{console_session_id}")
        return ended


def _state_hash(state: str) -> bytes:
    return hashlib.sha256(state.encode()).digest()


@repository
class SqlLoginAttempts(Repository[ConsoleLoginAttemptModel, bytes], LoginAttemptStore):
    """Sign-ins in flight, keyed by the SHA-256 of their OIDC state, with the SHA-256 of the browser secret that binds
    the callback to the browser that started them (neither secret is stored)."""

    async def put(self, attempt: LoginAttempt) -> None:
        await self._require_session().execute(
            insert(ConsoleLoginAttemptModel).values(
                state_hash=_state_hash(attempt.state),
                nonce=attempt.nonce,
                code_verifier=attempt.code_verifier,
                return_to=attempt.return_to,
                max_age_seconds=attempt.max_age_seconds,
                created_at=attempt.created_at,
                organization_slug=attempt.organization,
                purpose=attempt.purpose.value,
                org_id=attempt.org_id,
                provider_id=attempt.provider_id,
                member_id=attempt.member_id,
                target_id=attempt.target_id,
                login_hint=attempt.login_hint,
                broker_request=attempt.broker_request.record() if attempt.broker_request is not None else None,
                browser_hash=attempt.browser_hash,
            )
        )

    async def take(self, state: str) -> LoginAttempt | None:
        """Remove and return the attempt for ``state`` in one statement: a state is used once."""
        row = (
            await self._require_session().execute(
                delete(ConsoleLoginAttemptModel)
                .where(ConsoleLoginAttemptModel.state_hash == _state_hash(state))
                .returning(
                    ConsoleLoginAttemptModel.nonce,
                    ConsoleLoginAttemptModel.code_verifier,
                    ConsoleLoginAttemptModel.return_to,
                    ConsoleLoginAttemptModel.created_at,
                    ConsoleLoginAttemptModel.max_age_seconds,
                    ConsoleLoginAttemptModel.organization_slug,
                    ConsoleLoginAttemptModel.purpose,
                    ConsoleLoginAttemptModel.org_id,
                    ConsoleLoginAttemptModel.provider_id,
                    ConsoleLoginAttemptModel.member_id,
                    ConsoleLoginAttemptModel.target_id,
                    ConsoleLoginAttemptModel.login_hint,
                    ConsoleLoginAttemptModel.broker_request,
                    ConsoleLoginAttemptModel.browser_hash,
                )
            )
        ).first()
        if row is None:
            return None
        return LoginAttempt(
            state=state,
            nonce=row.nonce,
            code_verifier=row.code_verifier,
            return_to=row.return_to or "",
            created_at=row.created_at,
            max_age_seconds=row.max_age_seconds,
            organization=row.organization_slug,
            purpose=LoginPurpose(row.purpose),
            org_id=row.org_id,
            provider_id=row.provider_id,
            member_id=row.member_id,
            target_id=row.target_id,
            login_hint=row.login_hint,
            broker_request=BrokerRequest.from_record(row.broker_request) if row.broker_request is not None else None,
            browser_hash=row.browser_hash,
        )


_PROGRAM_LIMIT_EXCEEDED = "54000"
"""The SQL state of a table's cap trigger (``console_pending_sign_ins_cap``)."""


def _pending_sign_in(row: Any) -> PendingSignIn:
    return PendingSignIn(
        id_hash=row.id_hash,
        issuer=row.oidc_issuer,
        subject=row.oidc_subject,
        auth_time=row.auth_time,
        return_to=row.return_to or "",
        email=row.email,
        created_at=row.created_at,
        expires_at=row.expires_at,
    )


_PENDING_COLUMNS = (
    ConsolePendingSignInModel.id_hash,
    ConsolePendingSignInModel.oidc_issuer,
    ConsolePendingSignInModel.oidc_subject,
    ConsolePendingSignInModel.auth_time,
    ConsolePendingSignInModel.return_to,
    ConsolePendingSignInModel.email,
    ConsolePendingSignInModel.created_at,
    ConsolePendingSignInModel.expires_at,
)


@repository
class SqlPendingSignIns(Repository[ConsolePendingSignInModel, bytes], PendingSignInStore):
    """``console_pending_sign_ins`` (no row-level security: the person has not chosen an organization yet) and
    ``baton_sign_in_memberships``. A row lives while its ``expires_at`` is after the database's ``now()``; the
    choice takes it with one ``DELETE … RETURNING``, so a concurrent choice waits for the first and finds nothing."""

    async def put(self, pending: PendingSignIn) -> None:
        """Insert the row as given; the table's cap of 1,000 live rows raises ``Unavailable``."""
        try:
            async with self._require_session().begin_nested():
                await self._require_session().execute(
                    insert(ConsolePendingSignInModel).values(
                        id_hash=pending.id_hash,
                        oidc_issuer=pending.issuer,
                        oidc_subject=pending.subject,
                        auth_time=pending.auth_time,
                        return_to=pending.return_to or None,
                        email=pending.email,
                        created_at=pending.created_at,
                        expires_at=pending.expires_at,
                    )
                )
        except DBAPIError as error:
            if sqlstate(error) == _PROGRAM_LIMIT_EXCEEDED:
                raise Unavailable("Too many sign-ins are waiting for an organization; retry shortly.") from error
            raise

    async def find(self, id_hash: bytes) -> PendingSignIn | None:
        row = (
            await self._require_session().execute(
                select(*_PENDING_COLUMNS).where(
                    ConsolePendingSignInModel.id_hash == id_hash, ConsolePendingSignInModel.expires_at > func.now()
                )
            )
        ).first()
        return _pending_sign_in(row) if row is not None else None

    async def take(self, id_hash: bytes) -> PendingSignIn | None:
        row = (
            await self._require_session().execute(
                delete(ConsolePendingSignInModel)
                .where(ConsolePendingSignInModel.id_hash == id_hash, ConsolePendingSignInModel.expires_at > func.now())
                .returning(*_PENDING_COLUMNS)
                .execution_options(synchronize_session=False)
            )
        ).first()
        return _pending_sign_in(row) if row is not None else None

    async def memberships(self, issuer: str, subject: str) -> Sequence[SignInMembership]:
        rows = await self._require_session().execute(
            text(
                "SELECT m.org_id, m.slug, m.name, m.member_id "
                "FROM baton.baton_sign_in_memberships(:issuer, :subject) m ORDER BY m.slug, m.org_id"
            ),
            {"issuer": issuer, "subject": subject},
        )
        return [SignInMembership(row.org_id, row.slug, row.name, row.member_id) for row in rows]


# -- connector revocations and placeholder merges -------------------------------------------------------------------
@repository
class SqlConnectorRevocations(
    Repository[ConnectorRevocationModel, tuple[uuid.UUID, uuid.UUID, str]], ConnectorRevocationStore
):
    """``connector_revocations``: the watermark per member and OAuth client (C-SE-04)."""

    async def put(self, org_id: uuid.UUID, member_id: uuid.UUID, mcp_client_id: str, not_before: dt.datetime) -> None:
        """Insert or move the watermark forward: a later ``not_before`` wins, an earlier one changes nothing."""
        connector = _table(ConnectorRevocationModel)
        await upsert(
            self._require_session(),
            connector,
            {"org_id": org_id, "member_id": member_id, "mcp_client_id": mcp_client_id, "not_before": not_before},
            key=("org_id", "member_id", "mcp_client_id"),
            where=lambda existing, incoming: existing.not_before < incoming.not_before,
        )

    async def not_before(self, org_id: uuid.UUID, member_id: uuid.UUID, mcp_client_id: str) -> dt.datetime | None:
        return await self._require_session().scalar(
            select(ConnectorRevocationModel.not_before).where(
                ConnectorRevocationModel.org_id == org_id,
                ConnectorRevocationModel.member_id == member_id,
                ConnectorRevocationModel.mcp_client_id == mcp_client_id,
            )
        )

    async def delete_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """Erasure: one range of the key, which leads with the organization and the member."""
        result = await self._require_session().execute(
            delete(ConnectorRevocationModel)
            .where(ConnectorRevocationModel.org_id == org_id, ConnectorRevocationModel.member_id == member_id)
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount)  # type: ignore[attr-defined]


@repository
class SqlRunnerSubjects(Repository[RunnerMemberSubjectModel, tuple[uuid.UUID, uuid.UUID, str]], RunnerSubjectStore):
    """``runner_member_subjects``: a handful per runner environment an admin mapped, so the erasure reads the
    organization's few rows on the key's leading column rather than an index of its own."""

    async def delete_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        result = await self._require_session().execute(
            delete(RunnerMemberSubjectModel)
            .where(RunnerMemberSubjectModel.org_id == org_id, RunnerMemberSubjectModel.member_id == member_id)
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount)  # type: ignore[attr-defined]


# The member references of other contexts' tables that a merge re-points (R32.3); the merge is their only writer
# outside their own repositories, and it runs in the merge command's unit.
_journal = table("journal_entries", column("org_id"), column("member_id"), schema="baton")
_items = table("work_items", column("org_id"), column("created_by_member_id"), schema="baton")
_revisions = table("plan_revisions", column("org_id"), column("plan_id"), column("member_id"), schema="baton")
_comments = table("comments", column("org_id"), column("author_member_id"), schema="baton")
_lessons = table("lessons", column("org_id"), column("recorded_by_member_id"), column("shared"), schema="baton")
_lines = table("session_log_lines", column("org_id"), column("member_id"), schema="baton")
_MOVED = (
    (_items, "created_by_member_id", "items"),
    (_revisions, "member_id", "plans"),
    (_comments, "author_member_id", "comments"),
    (_lessons, "recorded_by_member_id", "lessons"),
    (_lines, "member_id", "session_lines"),
)


@repository
class SqlPlaceholderReferences(Repository[MemberModel, tuple[uuid.UUID, uuid.UUID]], PlaceholderReferences):
    """What a placeholder member is named in. Journal entries are never rewritten: readers resolve
    ``members.merged_into_member_id``, so they are counted, not moved."""

    async def _count(self, org_id: uuid.UUID, placeholder_id: uuid.UUID) -> dict[str, int]:
        session = self._require_session()
        counts = {
            "imported_records": int(
                await session.scalar(
                    select(func.count()).where(_journal.c.org_id == org_id, _journal.c.member_id == placeholder_id)
                )
                or 0
            )
        }
        for clause, name, field in _MOVED:
            measured = (
                select(func.count(func.distinct(clause.c.plan_id))) if clause is _revisions else select(func.count())
            )
            counts[field] = int(
                await session.scalar(measured.where(clause.c.org_id == org_id, clause.c[name] == placeholder_id)) or 0
            )
        # The lessons that still wait for a person (knowledge's ``shared``, D47): the merge confirms none of them.
        counts["lessons_unconfirmed"] = int(
            await session.scalar(
                select(func.count()).where(
                    _lessons.c.org_id == org_id,
                    _lessons.c.recorded_by_member_id == placeholder_id,
                    _lessons.c.shared.is_(False),
                )
            )
            or 0
        )
        return counts

    async def count(self, org_id: uuid.UUID, placeholder_id: uuid.UUID) -> MergeCounts:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's count
        return MergeCounts(**await self._count(org_id, placeholder_id))

    async def move(self, org_id: uuid.UUID, placeholder_id: uuid.UUID, into_id: uuid.UUID) -> MergeCounts:
        """Re-point every reference but journal entries to ``into_id`` in the open unit; returns what it names."""
        counts = await self._count(org_id, placeholder_id)
        session = self._require_session()
        for clause, name, _field in _MOVED:
            await session.execute(
                update(clause)
                .where(clause.c.org_id == org_id, clause.c[name] == placeholder_id)
                .values({name: into_id})
            )
        return MergeCounts(**counts)


# -- away periods -------------------------------------------------------------------------------------------------
def _away(row: MemberAwayPeriodModel) -> AwayPeriod:
    return AwayPeriod(
        org_id=row.org_id,
        id=row.id,
        member_id=row.member_id,
        starts_on=row.starts_on,
        ends_on=row.ends_on,
        created_at=row.created_at,
        note_text_id=row.note_text_id,
    )


@repository
class SqlAwayPeriods(Repository[MemberAwayPeriodModel, tuple[uuid.UUID, uuid.UUID]], AwayPeriodRepository):
    """``member_away_periods`` (R59.7): dates here, the note as a text; read through
    ``member_away_periods_member_ix`` (organization, member, end, start)."""

    async def add(self, period: AwayPeriod) -> None:
        await self._require_session().execute(
            insert(MemberAwayPeriodModel).values(
                org_id=period.org_id,
                id=period.id,
                member_id=period.member_id,
                starts_on=period.starts_on,
                ends_on=period.ends_on,
                note_text_id=period.note_text_id,
                created_at=period.created_at,
            )
        )

    async def get(self, org_id: uuid.UUID, period_id: uuid.UUID) -> AwayPeriod | None:
        row = await self._require_session().get(MemberAwayPeriodModel, (org_id, period_id), populate_existing=True)
        return _away(row) if row is not None else None

    async def delete(self, org_id: uuid.UUID, period_id: uuid.UUID) -> bool:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's delete
        result = await self._require_session().execute(
            delete(MemberAwayPeriodModel)
            .where(MemberAwayPeriodModel.org_id == org_id, MemberAwayPeriodModel.id == period_id)
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount) == 1  # type: ignore[attr-defined]

    async def list(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        page: PageRequest,
        *,
        ends_on_or_after: dt.date,
        moment: Moment | None = None,
    ) -> Page[AwayPeriod]:
        """By ``starts_on`` then id, in pages: a person keeps at most 20 such periods, so the page reads them all
        through the member's index and the cursor narrows them."""
        if moment is not None:
            return await page_as_of(
                self._require_session(),
                MemberAwayPeriodModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.member_id == member_id, t.c.ends_on >= ends_on_or_after),
                page,
                org_id=org_id,
                sort_property="starts_on",
                item=_away,
            )
        order = sort("starts_on", descending=False)
        after = position(page, MemberAwayPeriodModel, org_id=org_id, sort_property="starts_on")
        spec: Specification[MemberAwayPeriodModel] = Specification(
            lambda root, q: q.where(
                root.org_id == org_id, root.member_id == member_id, root.ends_on >= ends_on_or_after
            )
        )
        window = await self.scroll(order, after, size=page.limit, spec=bound(spec, after, order))
        return page_of(window, _away, sort_property="starts_on")

    async def upcoming(
        self,
        org_id: uuid.UUID,
        member_ids: Collection[uuid.UUID],
        *,
        ends_on_or_after: dt.date,
        moment: Moment | None = None,
    ) -> dict[uuid.UUID, list[AwayPeriod]]:
        if not member_ids:
            return {}
        if moment is not None:
            wanted = sorted(set(member_ids))
            past: dict[uuid.UUID, list[AwayPeriod]] = {}
            for row in await AsOfReader(self._require_session()).models(
                MemberAwayPeriodModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.member_id.in_(wanted), t.c.ends_on >= ends_on_or_after),
                order_by=lambda c: [c.member_id, c.starts_on, c.id],
            ):
                past.setdefault(row.member_id, []).append(_away(row))
            return past
        rows = await self._require_session().scalars(
            select(MemberAwayPeriodModel)
            .where(
                MemberAwayPeriodModel.org_id == org_id,
                MemberAwayPeriodModel.member_id.in_(sorted(set(member_ids))),
                MemberAwayPeriodModel.ends_on >= ends_on_or_after,
            )
            .order_by(MemberAwayPeriodModel.member_id, MemberAwayPeriodModel.starts_on, MemberAwayPeriodModel.id)
        )
        found: dict[uuid.UUID, list[AwayPeriod]] = {}
        for row in rows:
            found.setdefault(row.member_id, []).append(_away(row))
        return found

    async def count_upcoming(self, org_id: uuid.UUID, member_id: uuid.UUID, *, ends_on_or_after: dt.date) -> int:
        return int(
            await self._require_session().scalar(
                select(func.count()).where(
                    MemberAwayPeriodModel.org_id == org_id,
                    MemberAwayPeriodModel.member_id == member_id,
                    MemberAwayPeriodModel.ends_on >= ends_on_or_after,
                )
            )
            or 0
        )

    async def delete_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        result = await self._require_session().execute(
            delete(MemberAwayPeriodModel)
            .where(MemberAwayPeriodModel.org_id == org_id, MemberAwayPeriodModel.member_id == member_id)
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount)  # type: ignore[attr-defined]
