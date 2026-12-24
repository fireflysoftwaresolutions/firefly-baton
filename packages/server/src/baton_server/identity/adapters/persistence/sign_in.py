"""Organization sign-in on PostgreSQL (ADR 0049, R61; data-model.md "Organization sign-in"), as pyfly ``@repository``
classes, one per port and each the one writer of its tables: an organization's provider, its tests and group
mappings, its verified domains, the identities that link members to sign-ins, identity links, the sign-in policy
with its break-glass admins, and the broker's codes.

Every tenant table has forced row-level security, so each read and write runs in a unit bound to its organization;
the two lookups that run before the organization is known (``baton_sign_in_route``,
``baton_memberships_for_identity``) are security-definer functions called in resolver units, and ``broker_codes``
has no row-level security, like the sign-in attempts. Versioned rows are written with a guarded update that raises
``StaleVersion``; the other changes are conditional updates that answer whether they applied. Times a change
records come from the database's ``now()``. A refusal by a unique index runs in a savepoint and answers the
contract's problem (or False), so the unit stays usable.

The staged settings of a provider are one JSON object (``identity_providers.staged``) without the secret; the staged
secret's ciphertext, nonce and key id have columns of their own, and are null when the staged settings keep the live
secret.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository, Specification
from sqlalchemy import Select, and_, delete, func, insert, literal_column, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from baton_protocol.problems import ProblemType
from baton_server.configuration import BatonProperties
from baton_server.identity.adapters.persistence.models import (
    BreakGlassAdminModel,
    BrokerCodeModel,
    IdentityGroupMappingModel,
    IdentityLinkModel,
    IdentityProviderModel,
    IdentityProviderTestModel,
    MemberIdentityModel,
    OrganizationModel,
    VerifiedDomainModel,
)
from baton_server.identity.application.ports import (
    BrokerCode,
    BrokerCodeStore,
    DomainStatus,
    GroupMappingStore,
    IdentityLink,
    IdentityLinkRepository,
    IdentityMembership,
    IdentityProviderRepository,
    LinkedVia,
    LinkState,
    MemberIdentity,
    MemberIdentityRepository,
    ProviderTest,
    ProviderTestState,
    ProviderTestStore,
    SignInPolicy,
    SignInPolicyRepository,
    SignInRoute,
    StoredGroupMapping,
    StoredProvider,
    UnlinkReason,
    VerifiedDomain,
    VerifiedDomainRepository,
)
from baton_server.identity.domain.providers import GroupsFrom, ProviderKind, ProviderSettings
from baton_server.identity.domain.sign_in_policy import (
    Connection,
    IdentityProvider,
    ProviderIdentityTimes,
    ProviderStatus,
    SealedSecret,
    SecretField,
    SettingsUnderTest,
)
from baton_server.identity.domain.teams import TeamRole
from baton_server.shared.kernel.errors import Conflict, Unavailable, ValidationFailed
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.persistence.pages import bound, page_of, position, sort
from baton_server.shared.persistence.positions import AsOfReader, Moment, page_as_of
from baton_server.shared.persistence.records import write_versioned
from baton_server.shared.persistence.retryable import sqlstate

MAX_MAPPINGS = 200
"""A provider's group mappings at most (``putGroupMappings``)."""

_UNIQUE_VIOLATION = "23505"
_PROGRAM_LIMIT_EXCEEDED = "54000"
"""The SQL state of a table's cap trigger (``broker_codes_cap``)."""


def _violates(error: IntegrityError, constraint: str) -> bool:
    """Whether ``error`` is the unique index ``constraint`` refusing a row (asyncpg names it on the cause)."""
    cause = getattr(error.orig, "__cause__", None)
    names = (getattr(cause, "constraint_name", None), getattr(error.orig, "constraint_name", None))
    return sqlstate(error) == _UNIQUE_VIOLATION and constraint in names


def _in_org(org_id: uuid.UUID, *criteria: Any) -> Specification[Any]:
    def apply(root: Any, statement: Select[Any]) -> Select[Any]:
        return statement.where(root.org_id == org_id, *criteria)

    return Specification(apply)


# -- identity providers ---------------------------------------------------------------------------------------------
def _iso(value: dt.date | dt.datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _staged_document(connection: Connection) -> dict[str, Any]:
    """The staged settings as ``identity_providers.staged`` keeps them: everything but the secret's ciphertext."""
    settings, secret = connection.settings, connection.secret
    return {
        "issuer": settings.issuer,
        "client_id": settings.client_id,
        "tenant_id": str(settings.tenant_id) if settings.tenant_id is not None else None,
        "workspace_domain": settings.workspace_domain,
        "groups_from": settings.groups_from.value,
        "groups_claim": settings.groups_claim,
        "secret_last4": secret.last4,
        "secret_ends_on": _iso(secret.ends_on),
        "secret_set_at": _iso(secret.set_at),
    }


def _same_sealed(one: SealedSecret, other: SealedSecret) -> bool:
    return (one.ciphertext, one.nonce, one.key_id) == (other.ciphertext, other.nonce, other.key_id)


def _provider_values(provider: IdentityProvider) -> dict[str, Any]:
    """The columns the aggregate holds. A removed provider (``live`` None) keeps its last settings and loses both
    secrets; staged settings that keep the live secret store no secret of their own."""
    values: dict[str, Any] = {
        "name": provider.name,
        "status": provider.status.value,
        "staged_at": provider.staged_at,
        "staged_version": provider.staged_version,
        "passed_test_id": provider.passed_test_id,
        "turn_on_until": provider.turn_on_until,
        "turned_on_at": provider.turned_on_at,
        "removed_at": provider.removed_at,
        "version": provider.version,
    }
    live = provider.live
    if live is None:
        values.update(
            secret_ciphertext=None,
            secret_nonce=None,
            secret_key_id=None,
            secret_last4=None,
            secret_ends_on=None,
            secret_set_at=None,
        )
    else:
        settings, secret = live.settings, live.secret
        if not secret.live_field:
            raise ValueError("seal the staged secret again under client_secret before the provider is saved")
        values.update(
            issuer=settings.issuer,
            tenant_id=settings.tenant_id,
            workspace_domain=settings.workspace_domain,
            client_id=settings.client_id,
            groups_from=settings.groups_from.value,
            groups_claim=settings.groups_claim,
            secret_ciphertext=secret.ciphertext,
            secret_nonce=secret.nonce,
            secret_key_id=secret.key_id,
            secret_last4=secret.last4,
            secret_ends_on=secret.ends_on,
            secret_set_at=secret.set_at,
        )
    staged = provider.staged
    own_secret = staged is not None and not staged.secret.live_field
    if staged is not None and not own_secret and (live is None or not _same_sealed(staged.secret, live.secret)):
        raise ValueError("staged settings under client_secret keep exactly the live secret")
    values.update(
        staged=_staged_document(staged) if staged is not None else None,
        staged_secret_ciphertext=staged.secret.ciphertext if staged is not None and own_secret else None,
        staged_secret_nonce=staged.secret.nonce if staged is not None and own_secret else None,
        staged_secret_key_id=staged.secret.key_id if staged is not None and own_secret else None,
    )
    return values


def _row_settings(row: IdentityProviderModel, kind: ProviderKind, authority: str | None) -> ProviderSettings:
    return ProviderSettings(
        kind=kind,
        issuer=row.issuer,
        client_id=row.client_id,
        tenant_id=row.tenant_id,
        workspace_domain=row.workspace_domain,
        groups_from=GroupsFrom(row.groups_from),
        groups_claim=row.groups_claim,
        emulated_authority=authority if kind is ProviderKind.ENTRA_ID else None,
    )


def _live(row: IdentityProviderModel, kind: ProviderKind, authority: str | None) -> Connection | None:
    if row.secret_ciphertext is None or row.secret_nonce is None or row.secret_key_id is None:
        return None
    settings = _row_settings(row, kind, authority)
    if row.secret_last4 is None or row.secret_set_at is None:
        raise ValueError(f"identity provider {row.id} has a secret without its last 4 characters or time")
    secret = SealedSecret(
        ciphertext=bytes(row.secret_ciphertext),
        nonce=bytes(row.secret_nonce),
        key_id=row.secret_key_id,
        last4=row.secret_last4,
        ends_on=row.secret_ends_on,
        set_at=row.secret_set_at,
        field=SecretField.CLIENT_SECRET,
    )
    return Connection(settings, secret)


def _staged(
    row: IdentityProviderModel, kind: ProviderKind, live: Connection | None, authority: str | None
) -> Connection | None:
    document: Mapping[str, Any] | None = row.staged
    if document is None:
        return None
    tenant = document.get("tenant_id")
    settings = ProviderSettings(
        kind=kind,
        issuer=document["issuer"],
        client_id=document["client_id"],
        tenant_id=uuid.UUID(tenant) if tenant is not None else None,
        workspace_domain=document.get("workspace_domain"),
        groups_from=GroupsFrom(document["groups_from"]),
        groups_claim=document.get("groups_claim"),
        emulated_authority=authority if kind is ProviderKind.ENTRA_ID else None,
    )
    ends_on, set_at = document.get("secret_ends_on"), document["secret_set_at"]
    if row.staged_secret_ciphertext is not None and row.staged_secret_nonce is not None:
        if row.staged_secret_key_id is None:
            raise ValueError(f"identity provider {row.id} has a staged secret without its key id")
        ciphertext, nonce = bytes(row.staged_secret_ciphertext), bytes(row.staged_secret_nonce)
        key_id, sealed_under = row.staged_secret_key_id, SecretField.STAGED_CLIENT_SECRET
    elif live is not None:
        # Staged settings that keep the live secret: the live ciphertext, still sealed under the live field.
        ciphertext, nonce, key_id = live.secret.ciphertext, live.secret.nonce, live.secret.key_id
        sealed_under = SecretField.CLIENT_SECRET
    else:
        raise ValueError(f"identity provider {row.id} has staged settings without a secret")
    secret = SealedSecret(
        ciphertext=ciphertext,
        nonce=nonce,
        key_id=key_id,
        last4=document["secret_last4"],
        ends_on=dt.date.fromisoformat(ends_on) if ends_on is not None else None,
        set_at=dt.datetime.fromisoformat(set_at),
        field=sealed_under,
    )
    return Connection(settings, secret)


def _stored_provider(row: IdentityProviderModel, authority: str | None) -> StoredProvider:
    """``authority`` is the deployment's emulated Entra authority (dev and test), so a stored Entra issuer is
    accepted only as that deployment's one form of the tenant's issuer (``ProviderSettings``)."""
    kind = ProviderKind(row.kind)
    live = _live(row, kind, authority)
    provider = IdentityProvider(
        org_id=row.org_id,
        id=row.id,
        name=row.name,
        status=ProviderStatus(row.status),
        live=live,
        version=row.version,
        staged=_staged(row, kind, live, authority),
        staged_at=row.staged_at,
        staged_version=row.staged_version,
        passed_test_id=row.passed_test_id,
        turn_on_until=row.turn_on_until,
        turned_on_at=row.turned_on_at,
        removed_at=row.removed_at,
    )
    return StoredProvider(
        provider,
        row.created_by_member_id,
        row.created_at,
        row.mappings_version,
        settings=live.settings if live is not None else _row_settings(row, kind, authority),
    )


_REMOVED = literal_column(f"'{ProviderStatus.REMOVED.value}'")
"""``identity_providers_one_uq``'s predicate as a literal, so every plan may use the index."""


@repository
class SqlIdentityProviders(Repository[IdentityProviderModel, tuple[uuid.UUID, uuid.UUID]], IdentityProviderRepository):
    """``identity_providers``; at most one not removed per organization (``identity_providers_one_uq``)."""

    def __init__(self, properties: BatonProperties | None = None) -> None:
        super().__init__()
        self._authority = properties.identity.emulation.entra_authority if properties is not None else None

    async def get(
        self, org_id: uuid.UUID, provider_id: uuid.UUID, *, moment: Moment | None = None
    ) -> StoredProvider | None:
        if moment is not None:
            past = await AsOfReader(self._require_session()).one(
                IdentityProviderModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id == provider_id)
            )
            return _stored_provider(past, self._authority) if past is not None else None
        row = await self._require_session().get(IdentityProviderModel, (org_id, provider_id), populate_existing=True)
        return _stored_provider(row, self._authority) if row is not None else None

    async def current(self, org_id: uuid.UUID) -> StoredProvider | None:
        row = await self._require_session().scalar(
            select(IdentityProviderModel)
            .where(
                IdentityProviderModel.org_id == org_id,
                IdentityProviderModel.status != _REMOVED,
            )
            .execution_options(populate_existing=True)
        )
        return _stored_provider(row, self._authority) if row is not None else None

    async def lock(self, org_id: uuid.UUID, provider_id: uuid.UUID) -> StoredProvider | None:
        row = await self._require_session().scalar(
            select(IdentityProviderModel)
            .where(IdentityProviderModel.org_id == org_id, IdentityProviderModel.id == provider_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _stored_provider(row, self._authority) if row is not None else None

    async def list(
        self, org_id: uuid.UUID, page: PageRequest, *, include_removed: bool = False, moment: Moment | None = None
    ) -> Page[StoredProvider]:
        if moment is not None:
            return await page_as_of(
                self._require_session(),
                IdentityProviderModel,
                moment,
                lambda t: (
                    t.c.org_id == org_id if include_removed else and_(t.c.org_id == org_id, t.c.status != _REMOVED)
                ),
                page,
                org_id=org_id,
                sort_property="created_at",
                item=lambda row: _stored_provider(row, self._authority),
            )
        criteria = () if include_removed else (IdentityProviderModel.status != _REMOVED,)
        order = sort("created_at", descending=False)
        after = position(page, IdentityProviderModel, org_id=org_id, sort_property="created_at")
        window = await self.scroll(order, after, size=page.limit, spec=bound(_in_org(org_id, *criteria), after, order))
        return page_of(window, lambda row: _stored_provider(row, self._authority), sort_property="created_at")

    async def add(self, provider: IdentityProvider, *, created_by_member_id: uuid.UUID) -> None:
        if provider.live is None:
            raise ValueError("a provider is added with its settings and its secret")
        session = self._require_session()
        try:
            async with session.begin_nested():
                await session.execute(
                    insert(IdentityProviderModel).values(
                        org_id=provider.org_id,
                        id=provider.id,
                        kind=provider.live.settings.kind.value,
                        created_by_member_id=created_by_member_id,
                        **_provider_values(provider),
                    )
                )
        except IntegrityError as error:
            if _violates(error, "identity_providers_one_uq"):
                raise Conflict(
                    ProblemType.TRANSITION_NOT_ALLOWED,
                    "The organization has an identity provider already; remove it before adding another.",
                ) from error
            raise

    async def save(self, provider: IdentityProvider, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        await write_versioned(
            self._require_session(),
            IdentityProviderModel,
            {"org_id": provider.org_id, "id": provider.id},
            _provider_values(provider),
            based_on=based_on,
        )


# -- provider tests -------------------------------------------------------------------------------------------------
def _test(row: IdentityProviderTestModel) -> ProviderTest:
    return ProviderTest(
        org_id=row.org_id,
        id=row.id,
        provider_id=row.provider_id,
        of=SettingsUnderTest(row.of_settings),
        provider_version=row.provider_version,
        started_by_member_id=row.started_by_member_id,
        state=ProviderTestState(row.state),
        steps=tuple(row.steps),
        arrived=row.arrived,
        would=row.would,
        applied=row.applied,
        started_at=row.started_at,
        ended_at=row.ended_at,
    )


@repository
class SqlProviderTests(Repository[IdentityProviderTestModel, tuple[uuid.UUID, uuid.UUID]], ProviderTestStore):
    """``identity_provider_tests``: not tracked; the hourly cleanup deletes a test and the claims it holds 24 hours
    after it ended (after it started, when its sign-in never came back), and the provider lets go of it."""

    async def add(self, test: ProviderTest) -> None:
        values: dict[str, Any] = {
            "org_id": test.org_id,
            "id": test.id,
            "provider_id": test.provider_id,
            "of_settings": test.of.value,
            "provider_version": test.provider_version,
            "state": test.state.value,
            "steps": [dict(step) for step in test.steps],
            "arrived": dict(test.arrived) if test.arrived is not None else None,
            "would": dict(test.would) if test.would is not None else None,
            "applied": test.applied,
            "started_by_member_id": test.started_by_member_id,
            "ended_at": test.ended_at,
        }
        if test.started_at is not None:
            values["started_at"] = test.started_at
        await self._require_session().execute(insert(IdentityProviderTestModel).values(values))

    async def get(self, org_id: uuid.UUID, test_id: uuid.UUID) -> ProviderTest | None:
        row = await self._require_session().get(IdentityProviderTestModel, (org_id, test_id), populate_existing=True)
        return _test(row) if row is not None else None

    async def delete_started_by(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        result = await self._require_session().execute(
            delete(IdentityProviderTestModel).where(
                IdentityProviderTestModel.org_id == org_id,
                IdentityProviderTestModel.started_by_member_id == member_id,
            )
        )
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    async def latest(self, org_id: uuid.UUID, provider_id: uuid.UUID) -> ProviderTest | None:
        row = await self._require_session().scalar(
            select(IdentityProviderTestModel)
            .where(IdentityProviderTestModel.org_id == org_id, IdentityProviderTestModel.provider_id == provider_id)
            .order_by(IdentityProviderTestModel.started_at.desc(), IdentityProviderTestModel.id.desc())
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return _test(row) if row is not None else None

    async def waiting_since(self, org_id: uuid.UUID, before: dt.datetime, limit: int) -> list[ProviderTest]:
        rows = await self._require_session().scalars(
            select(IdentityProviderTestModel)
            .where(
                IdentityProviderTestModel.org_id == org_id,
                IdentityProviderTestModel.state == ProviderTestState.WAITING_FOR_SIGN_IN.value,
                IdentityProviderTestModel.started_at <= before,
            )
            .order_by(IdentityProviderTestModel.started_at, IdentityProviderTestModel.id)
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        return [_test(row) for row in rows]

    async def finish(
        self,
        org_id: uuid.UUID,
        test_id: uuid.UUID,
        *,
        state: ProviderTestState,
        steps: Sequence[Mapping[str, Any]],
        arrived: Mapping[str, Any] | None = None,
        would: Mapping[str, Any] | None = None,
        applied: bool = False,
    ) -> ProviderTest | None:
        if state is ProviderTestState.WAITING_FOR_SIGN_IN:
            raise ValueError("a test ends passed, failed or expired")
        row = await self._require_session().scalar(
            update(IdentityProviderTestModel)
            .where(
                IdentityProviderTestModel.org_id == org_id,
                IdentityProviderTestModel.id == test_id,
                IdentityProviderTestModel.state == ProviderTestState.WAITING_FOR_SIGN_IN.value,
            )
            .values(
                state=state.value,
                steps=[dict(step) for step in steps],
                arrived=dict(arrived) if arrived is not None else None,
                would=dict(would) if would is not None else None,
                applied=applied,
                ended_at=func.now(),
            )
            .returning(IdentityProviderTestModel)
            .execution_options(populate_existing=True)
        )
        return _test(row) if row is not None else None


# -- group mappings -------------------------------------------------------------------------------------------------
def _mapping(row: IdentityGroupMappingModel) -> StoredGroupMapping:
    return StoredGroupMapping(
        id=row.id,
        provider_id=row.provider_id,
        group_value=row.group_value,
        team_id=row.team_id,
        role=TeamRole(row.team_role),
        group_name=row.group_name,
        created_at=row.created_at,
    )


@repository
class SqlGroupMappings(Repository[IdentityGroupMappingModel, tuple[uuid.UUID, uuid.UUID]], GroupMappingStore):
    """``identity_group_mappings``, versioned as a set by ``identity_providers.mappings_version``."""

    async def list(
        self, org_id: uuid.UUID, provider_id: uuid.UUID, *, moment: Moment | None = None
    ) -> Sequence[StoredGroupMapping]:
        if moment is not None:
            past = await AsOfReader(self._require_session()).models(
                IdentityGroupMappingModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.provider_id == provider_id),
                order_by=lambda c: [c.group_value, c.team_id, c.id],
            )
            return [_mapping(row) for row in past]
        rows = await self._require_session().scalars(
            select(IdentityGroupMappingModel)
            .where(IdentityGroupMappingModel.org_id == org_id, IdentityGroupMappingModel.provider_id == provider_id)
            .order_by(
                IdentityGroupMappingModel.group_value, IdentityGroupMappingModel.team_id, IdentityGroupMappingModel.id
            )
        )
        return [_mapping(row) for row in rows]

    async def replace(
        self, org_id: uuid.UUID, provider_id: uuid.UUID, mappings: Sequence[StoredGroupMapping], *, based_on: int
    ) -> int:
        wanted = {(mapping.group_value, mapping.team_id): mapping for mapping in mappings}
        if len(mappings) > MAX_MAPPINGS:
            raise ValidationFailed("A provider has at most 200 group mappings.", errors=[("/items", "maxItems")])
        if len(wanted) != len(mappings):
            raise ValidationFailed("A group maps to a team once.", errors=[("/items", "a group twice for one team")])
        if any(mapping.provider_id != provider_id for mapping in mappings):
            raise ValueError("every mapping names the provider whose set it replaces")
        session = self._require_session()
        version = based_on + 1
        await write_versioned(
            session,
            IdentityProviderModel,
            {"org_id": org_id, "id": provider_id},
            {"mappings_version": version},
            based_on=based_on,
            version_column="mappings_version",
        )
        existing = {
            (row.group_value, row.team_id): row
            for row in await session.scalars(
                select(IdentityGroupMappingModel)
                .where(IdentityGroupMappingModel.org_id == org_id, IdentityGroupMappingModel.provider_id == provider_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        }
        gone = sorted(row.id for key, row in existing.items() if key not in wanted)
        if gone:
            await session.execute(
                delete(IdentityGroupMappingModel)
                .where(IdentityGroupMappingModel.org_id == org_id, IdentityGroupMappingModel.id.in_(gone))
                .execution_options(synchronize_session=False)
            )
        for key, mapping in wanted.items():
            row = existing.get(key)
            if row is None:
                await session.execute(
                    insert(IdentityGroupMappingModel).values(
                        org_id=org_id,
                        id=mapping.id,
                        provider_id=provider_id,
                        group_value=mapping.group_value,
                        group_name=mapping.group_name,
                        team_id=mapping.team_id,
                        team_role=mapping.role.value,
                    )
                )
            elif (row.team_role, row.group_name) != (mapping.role.value, mapping.group_name):
                await session.execute(
                    update(IdentityGroupMappingModel)
                    .where(IdentityGroupMappingModel.org_id == org_id, IdentityGroupMappingModel.id == row.id)
                    .values(team_role=mapping.role.value, group_name=mapping.group_name)
                    .execution_options(synchronize_session=False)
                )
        return version


# -- verified domains -----------------------------------------------------------------------------------------------
def _domain(row: VerifiedDomainModel) -> VerifiedDomain:
    return VerifiedDomain(
        org_id=row.org_id,
        id=row.id,
        domain=row.domain,
        challenge=row.challenge,
        status=DomainStatus(row.status),
        join=row.join_on_verified_email,
        verified_at=row.verified_at,
        last_checked_at=row.last_checked_at,
        failing_since=row.failing_since,
        removed_at=row.removed_at,
        created_at=row.created_at,
        version=row.version,
    )


def _domain_values(domain: VerifiedDomain) -> dict[str, Any]:
    return {
        "status": domain.status.value,
        "join_on_verified_email": domain.join,
        "verified_at": domain.verified_at,
        "failing_since": domain.failing_since,
        "removed_at": domain.removed_at,
        "version": domain.version,
    }


_ROUTING = (DomainStatus.VERIFIED.value, DomainStatus.FAILING.value)
"""The statuses that route sign-ins and let people join (``verified_domains_deployment_uq``'s)."""


@repository
class SqlVerifiedDomains(Repository[VerifiedDomainModel, tuple[uuid.UUID, uuid.UUID]], VerifiedDomainRepository):
    """``verified_domains``: one claim per organization and domain while not removed (``verified_domains_org_uq``),
    one verifying organization per domain on the deployment (``verified_domains_deployment_uq``), which holds across
    tenants whatever row-level security shows."""

    async def get(
        self, org_id: uuid.UUID, domain_id: uuid.UUID, *, moment: Moment | None = None
    ) -> VerifiedDomain | None:
        if moment is not None:
            past = await AsOfReader(self._require_session()).one(
                VerifiedDomainModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id == domain_id)
            )
            return _domain(past) if past is not None else None
        row = await self._require_session().get(VerifiedDomainModel, (org_id, domain_id), populate_existing=True)
        return _domain(row) if row is not None else None

    async def list(self, org_id: uuid.UUID, page: PageRequest, *, moment: Moment | None = None) -> Page[VerifiedDomain]:
        if moment is not None:
            return await page_as_of(
                self._require_session(),
                VerifiedDomainModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.removed_at.is_(None)),
                page,
                org_id=org_id,
                sort_property="domain",
                item=_domain,
            )
        order = sort("domain", descending=False)
        after = position(page, VerifiedDomainModel, org_id=org_id, sort_property="domain")
        spec = _in_org(org_id, VerifiedDomainModel.removed_at.is_(None))
        window = await self.scroll(order, after, size=page.limit, spec=bound(spec, after, order))
        return page_of(window, _domain, sort_property="domain")

    async def add(self, domain: VerifiedDomain) -> None:
        session = self._require_session()
        values: dict[str, Any] = {
            "org_id": domain.org_id,
            "id": domain.id,
            "domain": domain.domain,
            "challenge": domain.challenge,
            "last_checked_at": domain.last_checked_at,
            **_domain_values(domain),
        }
        if domain.created_at is not None:
            values["created_at"] = domain.created_at
        try:
            async with session.begin_nested():
                await session.execute(insert(VerifiedDomainModel).values(values))
        except IntegrityError as error:
            if _violates(error, "verified_domains_org_uq"):
                raise Conflict(
                    ProblemType.TRANSITION_NOT_ALLOWED, "The organization has claimed this domain already."
                ) from error
            if _violates(error, "verified_domains_deployment_uq"):
                raise Conflict(ProblemType.DOMAIN_TAKEN, "Another organization verified this domain.") from error
            raise

    async def save(self, domain: VerifiedDomain, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        session = self._require_session()
        try:
            async with session.begin_nested():
                await write_versioned(
                    session,
                    VerifiedDomainModel,
                    {"org_id": domain.org_id, "id": domain.id},
                    _domain_values(domain),
                    based_on=based_on,
                )
        except IntegrityError as error:
            if _violates(error, "verified_domains_deployment_uq"):
                raise Conflict(ProblemType.DOMAIN_TAKEN, "Another organization verified this domain.") from error
            raise

    async def record_check(self, org_id: uuid.UUID, domain_id: uuid.UUID) -> None:
        await self._require_session().execute(
            update(VerifiedDomainModel)
            .where(VerifiedDomainModel.org_id == org_id, VerifiedDomainModel.id == domain_id)
            .values(last_checked_at=func.now())
            .execution_options(synchronize_session=False)
        )

    async def due(self, org_id: uuid.UUID, checked_before: dt.datetime) -> Sequence[VerifiedDomain]:
        rows = await self._require_session().scalars(
            select(VerifiedDomainModel)
            .where(
                VerifiedDomainModel.org_id == org_id,
                VerifiedDomainModel.removed_at.is_(None),
                (VerifiedDomainModel.last_checked_at.is_(None))
                | (VerifiedDomainModel.last_checked_at < checked_before),
            )
            .order_by(VerifiedDomainModel.last_checked_at.asc().nulls_first(), VerifiedDomainModel.id)
            .execution_options(populate_existing=True)
        )
        return [_domain(row) for row in rows]

    async def joinable(self, org_id: uuid.UUID) -> frozenset[str]:
        found = await self._require_session().scalars(
            select(VerifiedDomainModel.domain).where(
                VerifiedDomainModel.org_id == org_id,
                VerifiedDomainModel.removed_at.is_(None),
                VerifiedDomainModel.status.in_(_ROUTING),
                VerifiedDomainModel.join_on_verified_email.is_(True),
            )
        )
        return frozenset(found)

    async def route(self, domain: str) -> SignInRoute | None:
        row = (
            await self._require_session().execute(
                text("SELECT org_id, slug, provider_id FROM baton.baton_sign_in_route(:domain)"), {"domain": domain}
            )
        ).first()
        return SignInRoute(row.org_id, row.slug, row.provider_id) if row is not None else None


# -- member identities ----------------------------------------------------------------------------------------------
def _identity(row: MemberIdentityModel) -> MemberIdentity:
    return MemberIdentity(
        org_id=row.org_id,
        id=row.id,
        member_id=row.member_id,
        provider_id=row.provider_id,
        issuer=row.issuer,
        subject=row.subject,
        subject_hash=bytes(row.subject_hash),
        linked_via=LinkedVia(row.linked_via),
        pairwise_sub=row.pairwise_sub,
        linked_at=row.linked_at,
        last_sign_in_at=row.last_sign_in_at,
        unlinked_at=row.unlinked_at,
        unlinked_reason=UnlinkReason(row.unlinked_reason) if row.unlinked_reason is not None else None,
    )


def _of_provider(provider_id: uuid.UUID | None) -> Any:
    """``provider_id IS NULL`` for the deployment provider (an index condition, unlike ``IS NOT DISTINCT FROM``)."""
    column = MemberIdentityModel.provider_id
    return column.is_(None) if provider_id is None else column == provider_id


_LINKED = MemberIdentityModel.unlinked_at.is_(None)


@repository
class SqlMemberIdentities(Repository[MemberIdentityModel, tuple[uuid.UUID, uuid.UUID]], MemberIdentityRepository):
    """``member_identities``: a linked identity is its provider, issuer and subject once per organization
    (``member_identities_uq``, ``NULLS NOT DISTINCT``); read by member through ``member_identities_member_ix``."""

    async def find(
        self, org_id: uuid.UUID, provider_id: uuid.UUID | None, issuer: str, subject: str
    ) -> MemberIdentity | None:
        row = await self._require_session().scalar(
            select(MemberIdentityModel)
            .where(
                MemberIdentityModel.org_id == org_id,
                _of_provider(provider_id),
                MemberIdentityModel.issuer == issuer,
                MemberIdentityModel.subject == subject,
                _LINKED,
            )
            .execution_options(populate_existing=True)
        )
        return _identity(row) if row is not None else None

    async def get(self, org_id: uuid.UUID, identity_id: uuid.UUID) -> MemberIdentity | None:
        row = await self._require_session().get(MemberIdentityModel, (org_id, identity_id), populate_existing=True)
        return _identity(row) if row is not None else None

    async def provider_times(
        self, org_id: uuid.UUID, provider_id: uuid.UUID, *, member_ids: Collection[uuid.UUID] | None = None
    ) -> dict[uuid.UUID, ProviderIdentityTimes]:
        at_provider = MemberIdentityModel.provider_id == provider_id
        deployment = MemberIdentityModel.provider_id.is_(None)
        query = (
            select(
                MemberIdentityModel.member_id,
                func.max(MemberIdentityModel.last_sign_in_at).filter(at_provider).label("provider_last"),
                func.max(MemberIdentityModel.linked_at).filter(at_provider).label("provider_linked"),
                func.max(MemberIdentityModel.last_sign_in_at).filter(deployment).label("deployment_last"),
            )
            .where(MemberIdentityModel.org_id == org_id, _LINKED)
            .group_by(MemberIdentityModel.member_id)
            .having(func.count().filter(at_provider) > 0)
        )
        if member_ids is not None:
            query = query.where(MemberIdentityModel.member_id.in_(list(member_ids)))
        rows = (await self._require_session().execute(query)).all()
        return {
            row.member_id: ProviderIdentityTimes(
                provider_last_sign_in_at=row.provider_last,
                provider_linked_at=row.provider_linked,
                deployment_last_sign_in_at=row.deployment_last,
            )
            for row in rows
        }

    async def of_member(
        self, org_id: uuid.UUID, member_id: uuid.UUID, *, moment: Moment | None = None
    ) -> Sequence[MemberIdentity]:
        if moment is not None:
            past = await AsOfReader(self._require_session()).models(
                MemberIdentityModel,
                moment,
                lambda t: and_(t.c.org_id == org_id, t.c.member_id == member_id, t.c.unlinked_at.is_(None)),
                order_by=lambda c: [c.linked_at, c.id],
            )
            return [_identity(row) for row in past]
        found = await self.of_members(org_id, [member_id])
        return found.get(member_id, [])

    async def of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[MemberIdentity]]:
        wanted = sorted(set(member_ids))
        if not wanted:
            return {}
        found: dict[uuid.UUID, list[MemberIdentity]] = {}
        for row in await self._require_session().scalars(
            select(MemberIdentityModel)
            .where(MemberIdentityModel.org_id == org_id, MemberIdentityModel.member_id.in_(wanted), _LINKED)
            .order_by(MemberIdentityModel.member_id, MemberIdentityModel.linked_at, MemberIdentityModel.id)
            .execution_options(populate_existing=True)
        ):
            found.setdefault(row.member_id, []).append(_identity(row))
        return found

    async def add(self, identity: MemberIdentity) -> bool:
        values: dict[str, Any] = {
            "org_id": identity.org_id,
            "id": identity.id,
            "member_id": identity.member_id,
            "provider_id": identity.provider_id,
            "issuer": identity.issuer,
            "subject": identity.subject,
            "subject_hash": identity.subject_hash,
            "pairwise_sub": identity.pairwise_sub,
            "linked_via": identity.linked_via.value,
            "last_sign_in_at": identity.last_sign_in_at,
        }
        if identity.linked_at is not None:
            values["linked_at"] = identity.linked_at
        session = self._require_session()
        try:
            async with session.begin_nested():
                await session.execute(insert(MemberIdentityModel).values(values))
        except IntegrityError as error:
            if _violates(error, "member_identities_uq"):
                return False
            raise
        return True

    async def _unlink(self, *criteria: Any, reason: UnlinkReason) -> list[MemberIdentity]:
        values: dict[str, Any] = {"unlinked_at": func.now(), "unlinked_reason": reason.value}
        if reason is UnlinkReason.ERASED:
            values.update(issuer=None, subject=None, pairwise_sub=None)
        rows = await self._require_session().scalars(
            update(MemberIdentityModel)
            .where(*criteria, _LINKED)
            .values(values)
            .returning(MemberIdentityModel)
            .execution_options(populate_existing=True)
        )
        return sorted((_identity(row) for row in rows), key=lambda identity: identity.id)

    async def unlink(self, org_id: uuid.UUID, identity_id: uuid.UUID, reason: UnlinkReason) -> MemberIdentity | None:
        unlinked = await self._unlink(
            MemberIdentityModel.org_id == org_id, MemberIdentityModel.id == identity_id, reason=reason
        )
        return unlinked[0] if unlinked else None

    async def unlink_for_provider(
        self, org_id: uuid.UUID, provider_id: uuid.UUID, reason: UnlinkReason = UnlinkReason.PROVIDER_REMOVED
    ) -> Sequence[MemberIdentity]:
        return await self._unlink(
            MemberIdentityModel.org_id == org_id, MemberIdentityModel.provider_id == provider_id, reason=reason
        )

    async def erase_for_member(
        self, org_id: uuid.UUID, member_id: uuid.UUID
    ) -> Sequence[tuple[uuid.UUID, uuid.UUID | None]]:
        """As data-model.md's erasure writes it: linked or not, every identity of the member (journaled by the caller
        as ``member.identity_unlinked``). The subject hash becomes the SHA-256 of two random UUIDs, drawn per row."""
        random_hash = func.sha256(
            func.uuid_send(func.gen_random_uuid()).op("||")(func.uuid_send(func.gen_random_uuid()))
        )
        found = await self._require_session().execute(
            update(MemberIdentityModel)
            .where(MemberIdentityModel.org_id == org_id, MemberIdentityModel.member_id == member_id)
            .values(
                issuer=None,
                subject=None,
                pairwise_sub=None,
                subject_hash=random_hash,
                unlinked_at=func.coalesce(MemberIdentityModel.unlinked_at, func.now()),
                unlinked_reason=UnlinkReason.ERASED.value,
            )
            .returning(MemberIdentityModel.id, MemberIdentityModel.provider_id)
            .execution_options(synchronize_session=False)
        )
        return sorted(((row.id, row.provider_id) for row in found), key=lambda pair: pair[0])

    async def record_sign_in(self, org_id: uuid.UUID, identity_id: uuid.UUID) -> None:
        await self._require_session().execute(
            update(MemberIdentityModel)
            .where(MemberIdentityModel.org_id == org_id, MemberIdentityModel.id == identity_id, _LINKED)
            .values(last_sign_in_at=func.now())
            .execution_options(synchronize_session=False)
        )

    async def memberships_for_identity(self, issuer: str, subject: str) -> Sequence[IdentityMembership]:
        rows = await self._require_session().execute(
            text(
                "SELECT m.org_id, m.member_id, m.slug, m.name, m.provider_id "
                "FROM baton.baton_memberships_for_identity(:issuer, :subject) m ORDER BY m.name, m.slug, m.org_id"
            ),
            {"issuer": issuer, "subject": subject},
        )
        return [IdentityMembership(row.org_id, row.member_id, row.slug, row.name, row.provider_id) for row in rows]


# -- identity links -------------------------------------------------------------------------------------------------
def _link(row: IdentityLinkModel) -> IdentityLink:
    return IdentityLink(
        org_id=row.org_id,
        id=row.id,
        member_id=row.member_id,
        provider_id=row.provider_id,
        created_by_member_id=row.created_by_member_id,
        reason_text_id=row.reason_text_id,
        expires_at=row.expires_at,
        state=LinkState(row.state),
        created_at=row.created_at,
        used_at=row.used_at,
        identity_id=row.identity_id,
    )


_OPEN = IdentityLinkModel.state == literal_column(f"'{LinkState.OPEN.value}'")
"""An open link, as a literal, so every plan may use ``identity_links_open_uq`` and ``identity_links_expiry_ix``."""

_ERASE_LINK_REASONS = text(
    "UPDATE baton.texts t SET body = NULL, salt = NULL, erased_at = now() "
    "WHERE t.org_id = :org_id AND t.erased_at IS NULL AND t.id = ANY (ARRAY("
    "SELECT l.reason_text_id FROM baton.identity_links l WHERE l.org_id = :org_id AND l.member_id = :member_id))"
)
"""The reasons of the links that move a member, found on ``texts_pkey`` by the links' ids, as the retention's batch
finds the reasons of the links it deletes: body and salt cleared, ``erased_at`` set, the commitment kept. The
organization's links are a few per person (a link lives 7 days and is kept as long as the journal), read on the
key's leading column. The history needs no read: a link's reason never changes, so every version names the reason
its row names, and the retention that deletes a row erases that reason in the same statement."""


@repository
class SqlIdentityLinks(Repository[IdentityLinkModel, tuple[uuid.UUID, uuid.UUID]], IdentityLinkRepository):
    """``identity_links``: one open link per member and provider (``identity_links_open_uq``); expiry by the
    database's clock through ``identity_links_expiry_ix``."""

    async def add(self, link: IdentityLink) -> bool:
        values: dict[str, Any] = {
            "org_id": link.org_id,
            "id": link.id,
            "member_id": link.member_id,
            "provider_id": link.provider_id,
            "state": link.state.value,
            "created_by_member_id": link.created_by_member_id,
            "reason_text_id": link.reason_text_id,
            "expires_at": link.expires_at,
        }
        if link.created_at is not None:
            values["created_at"] = link.created_at
        session = self._require_session()
        try:
            async with session.begin_nested():
                await session.execute(insert(IdentityLinkModel).values(values))
        except IntegrityError as error:
            if _violates(error, "identity_links_open_uq"):
                return False
            raise
        return True

    async def get(self, org_id: uuid.UUID, link_id: uuid.UUID, *, moment: Moment | None = None) -> IdentityLink | None:
        if moment is not None:
            past = await AsOfReader(self._require_session()).one(
                IdentityLinkModel, moment, lambda t: and_(t.c.org_id == org_id, t.c.id == link_id)
            )
            return _link(past) if past is not None else None
        row = await self._require_session().get(IdentityLinkModel, (org_id, link_id), populate_existing=True)
        return _link(row) if row is not None else None

    async def open_for(self, org_id: uuid.UUID, member_id: uuid.UUID, provider_id: uuid.UUID) -> IdentityLink | None:
        row = await self._require_session().scalar(
            select(IdentityLinkModel)
            .where(
                IdentityLinkModel.org_id == org_id,
                IdentityLinkModel.member_id == member_id,
                IdentityLinkModel.provider_id == provider_id,
                _OPEN,
            )
            .execution_options(populate_existing=True)
        )
        return _link(row) if row is not None else None

    async def list(
        self, org_id: uuid.UUID, page: PageRequest, *, state: LinkState | None = None, moment: Moment | None = None
    ) -> Page[IdentityLink]:
        if moment is not None:
            return await page_as_of(
                self._require_session(),
                IdentityLinkModel,
                moment,
                lambda t: (
                    t.c.org_id == org_id if state is None else and_(t.c.org_id == org_id, t.c.state == state.value)
                ),
                page,
                org_id=org_id,
                sort_property="created_at",
                item=_link,
                descending=True,
            )
        criteria = () if state is None else (IdentityLinkModel.state == state.value,)
        order = sort("created_at", descending=True)
        after = position(page, IdentityLinkModel, org_id=org_id, sort_property="created_at")
        window = await self.scroll(order, after, size=page.limit, spec=bound(_in_org(org_id, *criteria), after, order))
        return page_of(window, _link, sort_property="created_at")

    async def use(self, org_id: uuid.UUID, link_id: uuid.UUID, identity_id: uuid.UUID) -> IdentityLink | None:
        # Only an identity the link's own member holds at the link's provider, linked now, uses it: a link never
        # records another member's identity.
        own_identity = (
            select(MemberIdentityModel.id)
            .where(
                MemberIdentityModel.org_id == org_id,
                MemberIdentityModel.id == identity_id,
                MemberIdentityModel.member_id == IdentityLinkModel.member_id,
                MemberIdentityModel.provider_id == IdentityLinkModel.provider_id,
                MemberIdentityModel.unlinked_at.is_(None),
            )
            .exists()
        )
        row = await self._require_session().scalar(
            update(IdentityLinkModel)
            .where(
                IdentityLinkModel.org_id == org_id,
                IdentityLinkModel.id == link_id,
                _OPEN,
                IdentityLinkModel.expires_at > func.now(),
                own_identity,
            )
            .values(state=LinkState.USED.value, used_at=func.now(), identity_id=identity_id)
            .returning(IdentityLinkModel)
            .execution_options(populate_existing=True)
        )
        return _link(row) if row is not None else None

    async def _end(self, state: LinkState, *criteria: Any) -> list[uuid.UUID]:
        found = await self._require_session().scalars(
            update(IdentityLinkModel)
            .where(*criteria, _OPEN)
            .values(state=state.value)
            .returning(IdentityLinkModel.id)
            .execution_options(synchronize_session=False)
        )
        return sorted(found)

    async def revoke(self, org_id: uuid.UUID, link_id: uuid.UUID) -> bool:
        return bool(
            await self._end(LinkState.REVOKED, IdentityLinkModel.org_id == org_id, IdentityLinkModel.id == link_id)
        )

    async def revoke_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[uuid.UUID]:
        return await self._end(
            LinkState.REVOKED, IdentityLinkModel.org_id == org_id, IdentityLinkModel.member_id == member_id
        )

    async def revoke_for_provider(self, org_id: uuid.UUID, provider_id: uuid.UUID) -> Sequence[uuid.UUID]:
        return await self._end(
            LinkState.REVOKED, IdentityLinkModel.org_id == org_id, IdentityLinkModel.provider_id == provider_id
        )

    async def expire_due(self, org_id: uuid.UUID) -> Sequence[uuid.UUID]:
        return await self._end(
            LinkState.EXPIRED, IdentityLinkModel.org_id == org_id, IdentityLinkModel.expires_at <= func.now()
        )

    async def erase_reasons_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        result = await self._require_session().execute(_ERASE_LINK_REASONS, {"org_id": org_id, "member_id": member_id})
        return int(result.rowcount)  # type: ignore[attr-defined]


# -- the sign-in policy and its break-glass admins ------------------------------------------------------------------
_POLICY_COLUMNS = (
    OrganizationModel.sign_in_required,
    OrganizationModel.sign_in_suspend_after_days,
    OrganizationModel.sign_in_policy_version,
    OrganizationModel.sign_in_required_since,
)


def _policy(row: Any, admins: Sequence[uuid.UUID]) -> SignInPolicy:
    return SignInPolicy(
        required=row.sign_in_required,
        suspend_after_days=row.sign_in_suspend_after_days,
        version=row.sign_in_policy_version,
        required_since=row.sign_in_required_since,
        break_glass_admins=tuple(admins),
    )


@repository
class SqlSignInPolicies(Repository[BreakGlassAdminModel, tuple[uuid.UUID, uuid.UUID]], SignInPolicyRepository):
    async def forget_break_glass_admin(self, org_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        result = await self._require_session().execute(
            delete(BreakGlassAdminModel).where(
                BreakGlassAdminModel.org_id == org_id, BreakGlassAdminModel.member_id == member_id
            )
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    """The ``organizations.sign_in_*`` columns (versioned by ``sign_in_policy_version``, apart from the organization's
    own ``version``) and ``break_glass_admins``; ``SqlOrganizations`` never writes those columns."""

    async def get(self, org_id: uuid.UUID, *, moment: Moment | None = None) -> SignInPolicy | None:
        session = self._require_session()
        if moment is not None:
            reader = AsOfReader(session)
            past = await reader.one(OrganizationModel, moment, lambda t: t.c.id == org_id)
            if past is None:
                return None
            named = await reader.models(
                BreakGlassAdminModel,
                moment,
                lambda t: t.c.org_id == org_id,
                order_by=lambda c: [c.named_at, c.member_id],
            )
            return _policy(past, [row.member_id for row in named])
        row = (await session.execute(select(*_POLICY_COLUMNS).where(OrganizationModel.id == org_id))).first()
        if row is None:
            return None
        admins = await session.scalars(
            select(BreakGlassAdminModel.member_id)
            .where(BreakGlassAdminModel.org_id == org_id)
            .order_by(BreakGlassAdminModel.named_at, BreakGlassAdminModel.member_id)
        )
        return _policy(row, list(admins))

    async def save(self, org_id: uuid.UUID, policy: SignInPolicy, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        session = self._require_session()
        await write_versioned(
            session,
            OrganizationModel,
            {"id": org_id},
            {
                "sign_in_required": policy.required,
                "sign_in_suspend_after_days": policy.suspend_after_days,
                "sign_in_required_since": policy.required_since,
                "sign_in_policy_version": policy.version,
            },
            based_on=based_on,
            version_column="sign_in_policy_version",
        )
        await _replace_break_glass(session, org_id, policy.break_glass_admins)


async def _replace_break_glass(session: AsyncSession, org_id: uuid.UUID, wanted: Collection[uuid.UUID]) -> None:
    named = set(
        await session.scalars(select(BreakGlassAdminModel.member_id).where(BreakGlassAdminModel.org_id == org_id))
    )
    keep = set(wanted)
    gone = sorted(named - keep)
    if gone:
        await session.execute(
            delete(BreakGlassAdminModel)
            .where(BreakGlassAdminModel.org_id == org_id, BreakGlassAdminModel.member_id.in_(gone))
            .execution_options(synchronize_session=False)
        )
    for member_id in sorted(keep - named):
        await session.execute(insert(BreakGlassAdminModel).values(org_id=org_id, member_id=member_id))


# -- broker codes ---------------------------------------------------------------------------------------------------
_BROKER_COLUMNS = (
    BrokerCodeModel.code_hash,
    BrokerCodeModel.org_id,
    BrokerCodeModel.member_id,
    BrokerCodeModel.nonce,
    BrokerCodeModel.code_challenge,
    BrokerCodeModel.redirect_uri,
    BrokerCodeModel.auth_time,
    BrokerCodeModel.created_at,
    BrokerCodeModel.expires_at,
)


@repository
class SqlBrokerCodes(Repository[BrokerCodeModel, bytes], BrokerCodeStore):
    """``broker_codes`` (no row-level security; ``baton_app`` may select, insert and delete only): a code is redeemed
    once with ``DELETE … RETURNING``, so a concurrent redemption waits for the first and finds nothing; the hourly
    cleanup deletes the codes nobody redeemed once they expired."""

    async def put(self, code: BrokerCode) -> None:
        session = self._require_session()
        try:
            async with session.begin_nested():
                await session.execute(
                    insert(BrokerCodeModel).values(
                        code_hash=code.code_hash,
                        org_id=code.org_id,
                        member_id=code.member_id,
                        nonce=code.nonce,
                        code_challenge=code.code_challenge,
                        redirect_uri=code.redirect_uri,
                        auth_time=code.auth_time,
                        created_at=code.created_at,
                        expires_at=code.expires_at,
                    )
                )
        except DBAPIError as error:
            if sqlstate(error) == _PROGRAM_LIMIT_EXCEEDED:
                raise Unavailable("Too many MCP sign-ins are waiting to be redeemed; retry shortly.") from error
            raise

    async def redeem(self, code_hash: bytes) -> BrokerCode | None:
        row = (
            await self._require_session().execute(
                delete(BrokerCodeModel)
                .where(BrokerCodeModel.code_hash == code_hash, BrokerCodeModel.expires_at > func.now())
                .returning(*_BROKER_COLUMNS)
                .execution_options(synchronize_session=False)
            )
        ).first()
        if row is None:
            return None
        return BrokerCode(
            code_hash=bytes(row.code_hash),
            org_id=row.org_id,
            member_id=row.member_id,
            nonce=row.nonce,
            code_challenge=row.code_challenge,
            redirect_uri=row.redirect_uri,
            auth_time=row.auth_time,
            created_at=row.created_at,
            expires_at=row.expires_at,
        )
