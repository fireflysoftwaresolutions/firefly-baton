"""An organization's sign-in settings over REST (contracts/openapi.yaml tag ``organization``, ADR 0049): the
settings page's read, the sign-in policy and its preview, and the provider with its tests.

Every handler carries the ``@pre_authorize`` of its operation's ``x-baton-authorization``; the service behind it
refuses admin tokens and every token an agent holds on writes (a console session signed in within 15 minutes, with
its CSRF header, which the authentication filter checks). No answer carries a client secret: only its last 4
characters, its end date and when it was set.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pyfly.container import rest_controller
from pyfly.cqrs import QueryBus
from pyfly.security import pre_authorize
from pyfly.web import (
    Body,
    Header,
    PathVar,
    QueryParam,
    Valid,
    get_mapping,
    patch_mapping,
    post_mapping,
    put_mapping,
    request_mapping,
)
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.configuration import BatonProperties
from baton_server.identity.adapters.web.bodies import body_id, page_body, path_id
from baton_server.identity.adapters.web.support import (
    ADMIN,
    READ,
    READ_BY_ADMIN,
    ask,
    json_answer,
    set_login_cookie,
    versioned,
)
from baton_server.identity.application.api import IdentityApi
from baton_server.identity.application.domains import DomainView
from baton_server.identity.application.outbound import OrganizationProviderClient, ProviderStepFailed
from baton_server.identity.application.ports import MemberIdentity, ProviderTest, SignInPolicy, StoredProvider
from baton_server.identity.application.sign_in_messages import (
    ChangeIdentityProviderState,
    CreateIdentityProvider,
    GetIdentityProvider,
    GetIdentityProviderTest,
    GetSignInSettings,
    ListIdentityProviders,
    ListMemberIdentities,
    PrepareIdentityProviderTest,
    PreviewSignInPolicy,
    PutSignInPolicy,
    StartIdentityProviderTest,
    UnlinkMemberIdentity,
    UpdateIdentityProvider,
)
from baton_server.identity.application.sign_in_settings import (
    PolicyPreview,
    ProviderFields,
    ProviderTestView,
    ProviderView,
)
from baton_server.identity.domain.providers import ProviderKind, ProviderSettings
from baton_server.identity.domain.sign_in_policy import Connection
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.versions import parse_if_match
from baton_server.shared.web.as_of import ReadAt, StateReads, parse_as_of
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal

type Json = dict[str, Any]
Reason = Field(min_length=10, max_length=500)
GroupsFromName = Literal["groups", "roles", "claim", "none"]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SignInChangeReasonBody(_Body):
    reason: str = Reason


class SignInPolicyPutBody(_Body):
    required: bool
    break_glass_admins: list[str] = Field(max_length=2)
    suspend_after_days: int = Field(ge=1, le=30)
    reason: str = Reason


class _ProviderFieldsBody(_Body):
    tenant_id: str | None = Field(default=None, min_length=36, max_length=36)
    workspace_domain: str | None = Field(default=None, min_length=3, max_length=253, pattern=r"^[a-z0-9.-]+$")
    issuer: str | None = Field(default=None, max_length=500, pattern=r"^https?://")
    client_id: str | None = Field(default=None, min_length=1, max_length=200)
    client_secret: str | None = Field(default=None, min_length=8, max_length=512, repr=False)
    client_secret_ends_on: dt.date | None = None
    groups_from: GroupsFromName | None = None
    groups_claim: str | None = Field(default=None, min_length=1, max_length=100)
    reason: str = Reason

    def fields(self) -> ProviderFields:
        given = frozenset(self.model_fields_set - {"reason", "name", "kind"})
        return ProviderFields(
            tenant_id=self.tenant_id,
            workspace_domain=self.workspace_domain,
            issuer=self.issuer,
            client_id=self.client_id,
            client_secret=self.client_secret,
            client_secret_ends_on=self.client_secret_ends_on,
            groups_from=self.groups_from,
            groups_claim=self.groups_claim,
            given=given,
        )


class IdentityProviderCreateBody(_ProviderFieldsBody):
    kind: Literal["entra_id", "google_workspace", "oidc"]
    name: str = Field(min_length=1, max_length=80)
    client_id: str = Field(min_length=1, max_length=200)  # pyright: ignore[reportIncompatibleVariableOverride]
    client_secret: str = Field(min_length=8, max_length=512, repr=False)  # pyright: ignore[reportIncompatibleVariableOverride]


class IdentityProviderUpdateBody(_ProviderFieldsBody):
    name: str | None = Field(default=None, min_length=1, max_length=80)


# -- answers ---------------------------------------------------------------------------------------------------------


def _time(value: dt.datetime | None) -> str | None:
    return format_time(value) if value is not None else None


def _settings_body(connection: Connection, view: ProviderView) -> Json:
    settings: ProviderSettings = connection.settings
    secret = connection.secret
    summary: Json = {"last4": secret.last4, "set_at": format_time(secret.set_at), "ending": view.ending(secret)}
    if secret.ends_on is not None:
        summary["ends_on"] = secret.ends_on.isoformat()
    return {
        "issuer": settings.issuer,
        "tenant_id": str(settings.tenant_id) if settings.tenant_id is not None else None,
        "workspace_domain": settings.workspace_domain,
        "client_id": settings.client_id,
        "client_secret": summary,
        "groups_from": settings.groups_from.value,
        "groups_claim": settings.groups_claim,
    }


def _test_summary(test: ProviderTest) -> Json:
    failed = next((step["step"] for step in test.steps if step.get("outcome") == "failed"), None)
    return {
        "id": encode("ipt", test.id),
        "of": test.of.value,
        "state": test.state.value,
        "failed_step": failed,
        "ended_at": _time(test.ended_at),
    }


def provider_body(view: ProviderView) -> Json:
    provider = view.provider
    live = provider.live
    if live is None:
        # A removed provider keeps its last settings; its secret is wiped, so its summary names none ("----").
        kept = view.stored.settings
        settings: Json = {
            "issuer": kept.issuer if kept is not None else "",
            "tenant_id": str(kept.tenant_id) if kept is not None and kept.tenant_id is not None else None,
            "workspace_domain": kept.workspace_domain if kept is not None else None,
            "client_id": kept.client_id if kept is not None else "",
            "client_secret": {"last4": "----", "set_at": format_time(view.stored.created_at), "ending": False},
            "groups_from": kept.groups_from.value if kept is not None else "none",
            "groups_claim": kept.groups_claim if kept is not None else None,
        }
    else:
        settings = _settings_body(live, view)
    kind = view.stored.kind.value
    return {
        "id": encode("idp", provider.id),
        "kind": kind,
        "name": provider.name,
        "status": provider.status.value,
        "settings": settings,
        "staged": _settings_body(provider.staged, view) if provider.staged is not None else None,
        "staged_at": _time(provider.staged_at),
        "last_test": _test_summary(view.last_test) if view.last_test is not None else None,
        "turn_on_until": _time(provider.turn_on_until),
        "callback_uri": view.callback_uri,
        "turned_on_at": _time(provider.turned_on_at),
        "created_at": format_time(view.stored.created_at),
        "version": provider.version,
    }


def domain_body(view: DomainView) -> Json:
    domain = view.domain
    return {
        "id": encode("dom", domain.id),
        "domain": domain.domain,
        "status": domain.status.value,
        "join": domain.join,
        "record": {"type": "TXT", "name": view.record_name, "value": view.record_value},
        "verified_at": _time(domain.verified_at),
        "last_checked_at": _time(domain.last_checked_at),
        "failing_since": _time(domain.failing_since),
        "created_at": _time(domain.created_at),
        "version": domain.version,
    }


def provider_test_body(test: ProviderTest, started_by: Json, authorization_url: str | None = None) -> Json:
    return {
        "id": encode("ipt", test.id),
        "provider": encode("idp", test.provider_id),
        "of": test.of.value,
        "state": test.state.value,
        "authorization_url": authorization_url,
        "steps": [dict(step) for step in test.steps],
        "arrived": dict(test.arrived) if test.arrived is not None else None,
        "would": dict(test.would) if test.would is not None else None,
        "applied": test.applied,
        "started_by": started_by,
        "started_at": _time(test.started_at),
        "ended_at": _time(test.ended_at),
    }


def policy_body(policy: SignInPolicy, admins: list[Json]) -> Json:
    return {
        "required": policy.required,
        "break_glass_admins": admins,
        "suspend_after_days": policy.suspend_after_days,
        "version": policy.version,
        "required_since": _time(policy.required_since),
    }


def _at(response: JSONResponse, at: ReadAt) -> JSONResponse:
    response.headers.update(at.headers())
    return response


@rest_controller
@request_mapping("/v1/organization")
class SignInSettingsController:
    def __init__(
        self,
        commands: CommandGateway,
        queries: QueryBus,
        reads: StateReads,
        identity: IdentityApi,
        client: OrganizationProviderClient,
        properties: BatonProperties,
    ) -> None:
        self._commands = commands
        self._queries = queries
        self._reads = reads
        self._identity = identity
        self._client = client
        self._properties = properties

    async def _members(self, org_id: Any, member_ids: list[Any]) -> list[Json]:
        known = await self._identity.references(org_id, members=member_ids)
        return [ref for member_id in member_ids if (ref := known.member(member_id)) is not None]

    # -- the settings page and the policy ------------------------------------------------------------------------

    @get_mapping("/sign-in")
    @pre_authorize(READ_BY_ADMIN)
    async def get_sign_in_settings(self, as_of: QueryParam[str | None] = None) -> JSONResponse:
        principal = current_principal()
        page, at = await self._reads.read(
            principal, parse_as_of(as_of), lambda moment: ask(self._queries, GetSignInSettings(principal, moment))
        )
        policy, provider = page.policy, page.provider
        admins = await self._members(principal.org_id, list(policy.break_glass_admins))
        deployment_name = self._properties.oidc.provider_name if self._properties.oidc is not None else None
        body: Json = {
            "policy": policy_body(policy, admins),
            "provider": provider_body(provider) if provider is not None else None,
            "deployment_provider": {"id": None, "kind": "deployment", "name": deployment_name or "Sign in"},
            "domains": [domain_body(view) for view in page.domains],
            "callback_uri": self._properties.callback_uri,
            "notices": [
                {"kind": notice.kind, "text": notice.text, "at": format_time(notice.at)} for notice in page.notices
            ],
            "version": policy.version,
        }
        return _at(json_answer(versioned(body, policy.version)), at)

    @put_mapping("/sign-in/policy")
    @pre_authorize(ADMIN)
    async def put_sign_in_policy(
        self, request: Request, body: Valid[Body[SignInPolicyPutBody]], if_match: Header[str | None] = None
    ) -> Response:
        principal = current_principal()
        admins = [
            body_id(value, "mbr", f"/break_glass_admins/{index}") for index, value in enumerate(body.break_glass_admins)
        ]
        command = PutSignInPolicy(
            principal,
            parse_if_match(if_match),
            body.required,
            admins,
            body.suspend_after_days,
            body.reason,
        )
        refs = await self._members(principal.org_id, admins)
        return await self._commands.send(
            request, command, lambda policy: versioned(policy_body(policy, refs), policy.version)
        )

    @get_mapping("/sign-in/policy:preview")
    @pre_authorize(READ_BY_ADMIN)
    async def preview_sign_in_policy(self, suspend_after_days: QueryParam[str | None] = None) -> JSONResponse:
        if suspend_after_days is None or not suspend_after_days.isdigit():
            raise ValidationFailed(
                "suspend_after_days is 1 to 30.", errors=[("/query/suspend_after_days", "an integer from 1 to 30")]
            )
        principal = current_principal()
        preview: PolicyPreview = await ask(self._queries, PreviewSignInPolicy(principal, int(suspend_after_days)))
        members = await self._members(principal.org_id, list(preview.members))
        return JSONResponse(
            {
                "suspend_after_days": preview.suspend_after_days,
                "stopped_at_once": preview.stopped_at_once,
                "warned_at_once": preview.warned_at_once,
                "members": members,
            },
            headers={"Cache-Control": "no-store"},
        )

    # -- the provider ---------------------------------------------------------------------------------------------

    @get_mapping("/identity-providers")
    @pre_authorize(READ_BY_ADMIN)
    async def list_identity_providers(
        self,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int | None] = None,
        as_of: QueryParam[str | None] = None,
        include_removed: QueryParam[str | None] = None,
    ) -> JSONResponse:
        if include_removed not in (None, "true", "false"):
            raise ValidationFailed("include_removed is true or false.", errors=[("/include_removed", "a boolean")])
        principal = current_principal()
        page = PageRequest.of(limit, cursor)
        found, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: ask(
                self._queries, ListIdentityProviders(principal, page, include_removed == "true", moment)
            ),
        )
        return JSONResponse(page_body(found, provider_body), headers=at.headers())

    @post_mapping("/identity-providers")
    @pre_authorize(ADMIN)
    async def create_identity_provider(
        self, request: Request, body: Valid[Body[IdentityProviderCreateBody]]
    ) -> Response:
        command = CreateIdentityProvider(
            current_principal(), ProviderKind(body.kind), body.name, body.fields(), body.reason
        )
        return await self._commands.send(
            request, command, lambda view: versioned(provider_body(view), view.provider.version, 201)
        )

    @get_mapping("/identity-providers/{provider_id:typeid}")
    @pre_authorize(READ_BY_ADMIN)
    async def get_identity_provider(
        self, provider_id: PathVar[str], as_of: QueryParam[str | None] = None
    ) -> JSONResponse:
        principal = current_principal()
        wanted = path_id(provider_id, "idp", "identity provider")
        view, at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: ask(self._queries, GetIdentityProvider(principal, wanted, moment)),
        )
        return _at(json_answer(versioned(provider_body(view), view.provider.version)), at)

    @patch_mapping("/identity-providers/{provider_id:typeid}")
    @pre_authorize(ADMIN)
    async def update_identity_provider(
        self,
        request: Request,
        provider_id: PathVar[str],
        body: Valid[Body[IdentityProviderUpdateBody]],
        if_match: Header[str | None] = None,
    ) -> Response:
        if body.model_fields_set <= {"reason"}:
            raise ValidationFailed("Name at least one setting to change.", errors=[("", "nothing to change")])
        command = UpdateIdentityProvider(
            current_principal(),
            path_id(provider_id, "idp", "identity provider"),
            parse_if_match(if_match),
            body.name,
            "name" in body.model_fields_set,
            body.fields(),
            body.reason,
        )
        return await self._commands.send(
            request, command, lambda view: versioned(provider_body(view), view.provider.version)
        )

    async def _state(
        self, request: Request, provider_id: str, action: str, body: SignInChangeReasonBody, if_match: str | None
    ) -> Response:
        command = ChangeIdentityProviderState(
            current_principal(),
            path_id(provider_id, "idp", "identity provider"),
            parse_if_match(if_match),
            action,
            body.reason,
        )
        return await self._commands.send(
            request, command, lambda view: versioned(provider_body(view), view.provider.version)
        )

    @post_mapping("/identity-providers/{provider_id:typeid}:enable")
    @pre_authorize(ADMIN)
    async def enable_identity_provider(
        self,
        request: Request,
        provider_id: PathVar[str],
        body: Valid[Body[SignInChangeReasonBody]],
        if_match: Header[str | None] = None,
    ) -> Response:
        return await self._state(request, provider_id, "enable", body, if_match)

    @post_mapping("/identity-providers/{provider_id:typeid}:disable")
    @pre_authorize(ADMIN)
    async def disable_identity_provider(
        self,
        request: Request,
        provider_id: PathVar[str],
        body: Valid[Body[SignInChangeReasonBody]],
        if_match: Header[str | None] = None,
    ) -> Response:
        return await self._state(request, provider_id, "disable", body, if_match)

    @post_mapping("/identity-providers/{provider_id:typeid}:remove")
    @pre_authorize(ADMIN)
    async def remove_identity_provider(
        self,
        request: Request,
        provider_id: PathVar[str],
        body: Valid[Body[SignInChangeReasonBody]],
        if_match: Header[str | None] = None,
    ) -> Response:
        return await self._state(request, provider_id, "remove", body, if_match)

    # -- tests ----------------------------------------------------------------------------------------------------

    @post_mapping("/identity-providers/{provider_id:typeid}:test")
    @pre_authorize(ADMIN)
    async def test_identity_provider(self, request: Request, provider_id: PathVar[str]) -> Response:
        """Rights and limits in a read-only unit; discovery and the key set read outside any unit; then the test is
        recorded under the idempotency key (a replay answers the first test again)."""
        principal = current_principal()
        prepared = await ask(
            self._queries, PrepareIdentityProviderTest(principal, path_id(provider_id, "idp", "identity provider"))
        )
        failure: ProviderStepFailed | None = None
        try:
            await self._client.prepare(prepared.provider_id, prepared.settings)
        except ProviderStepFailed as failed:
            failure = failed
        started_by = await self._members(principal.org_id, [principal.member_id])
        browsers: list[str] = []

        def render(view: ProviderTestView) -> Answer:
            if view.browser is not None:
                browsers.append(view.browser)
            return Answer(provider_test_body(view.test, started_by[0], view.authorization_url), 201)

        response = await self._commands.send(
            request, StartIdentityProviderTest(principal, prepared, failure), render, omit=("authorization_url",)
        )
        # The login cookie binds the test's callback to the admin's browser; a replay answers no URL and sets none.
        for browser in browsers[-1:]:
            set_login_cookie(response, self._properties, browser)
        return response

    @get_mapping("/identity-providers/{provider_id:typeid}/tests/{test_id:typeid}")
    @pre_authorize(READ)
    async def get_identity_provider_test(self, provider_id: PathVar[str], test_id: PathVar[str]) -> JSONResponse:
        principal = current_principal()
        test = await ask(
            self._queries,
            GetIdentityProviderTest(
                principal,
                path_id(provider_id, "idp", "identity provider"),
                path_id(test_id, "ipt", "identity provider test"),
            ),
        )
        started_by = await self._members(principal.org_id, [test.started_by_member_id])
        return JSONResponse(provider_test_body(test, started_by[0]), headers={"Cache-Control": "no-store"})


def identity_body(identity: MemberIdentity, providers: Mapping[uuid.UUID, StoredProvider], deployment: str) -> Json:
    stored = providers.get(identity.provider_id) if identity.provider_id is not None else None
    if stored is not None:
        provider: Json = {
            "id": encode("idp", stored.provider.id),
            "kind": stored.kind.value,
            "name": stored.provider.name,
        }
    else:
        provider = {"id": None, "kind": "deployment", "name": deployment}
    return {
        "id": encode("idn", identity.id),
        "provider": provider,
        "issuer": identity.issuer or "",
        "subject": identity.subject or "",
        "linked_via": identity.linked_via.value,
        "linked_at": _time(identity.linked_at),
        "last_sign_in_at": _time(identity.last_sign_in_at),
    }


@rest_controller
@request_mapping("/v1/members")
class MemberIdentityController:
    def __init__(
        self, commands: CommandGateway, queries: QueryBus, reads: StateReads, properties: BatonProperties
    ) -> None:
        self._commands = commands
        self._queries = queries
        self._reads = reads
        self._properties = properties

    @get_mapping("/{member_id:typeid}/identities")
    @pre_authorize(READ)
    async def list_member_identities(
        self, member_id: PathVar[str], as_of: QueryParam[str | None] = None
    ) -> JSONResponse:
        principal = current_principal()
        wanted = path_id(member_id, "mbr", "member")
        (found, providers), at = await self._reads.read(
            principal,
            parse_as_of(as_of),
            lambda moment: ask(self._queries, ListMemberIdentities(principal, wanted, moment)),
        )
        deployment = (self._properties.oidc.provider_name if self._properties.oidc is not None else None) or "Sign in"
        body = {"items": [identity_body(identity, providers, deployment) for identity in found]}
        return JSONResponse(body, headers={**at.headers(), "Cache-Control": "no-store"})

    @post_mapping("/{member_id:typeid}/identities/{identity_id:typeid}:unlink")
    @pre_authorize(ADMIN)
    async def unlink_member_identity(
        self,
        request: Request,
        member_id: PathVar[str],
        identity_id: PathVar[str],
        body: Valid[Body[SignInChangeReasonBody]],
    ) -> Response:
        command = UnlinkMemberIdentity(
            current_principal(),
            path_id(member_id, "mbr", "member"),
            path_id(identity_id, "idn", "member identity"),
            body.reason,
        )
        return await self._commands.send(request, command, lambda _: Answer(None, 204))
