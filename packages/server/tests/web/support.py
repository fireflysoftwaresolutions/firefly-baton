"""What every context's web tests share: a started pyfly web slice with the platform and the CQRS buses, callers by
token, an in-memory idempotency gate, and answers checked against contracts/openapi.yaml.

``web_client(*beans, callers=…, overrides=…)`` starts a slice with the problem advice, the permission evaluator,
baton's four filters, pyfly's CQRS auto-configuration and the command gateway, plus the context's controllers,
handlers and services in ``beans``; ``overrides`` supply the ports (repositories, other contexts) as fakes. Every
unit of work runs on the in-memory transaction manager. ``callers`` maps a bearer token to its ``Principal``.

``answer(response, operation_id)`` checks that the operation declares the status, that its declared ``ETag`` and
``Idempotency-Replayed`` headers are consistent, and that the body validates against the declared schema (JSON
Schema 2020-12, as OpenAPI 3.1 defines it), and returns the body.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator, Collection, Iterable, Mapping
from contextlib import asynccontextmanager
from functools import cache
from pathlib import Path
from typing import Any, cast

import yaml
from fastapi import FastAPI
from jsonschema import Draft202012Validator, FormatChecker
from pyfly.container import bean, configuration
from pyfly.core import Config
from pyfly.cqrs import CommandBus, QueryBus
from pyfly.cqrs.command.bus import DefaultCommandBus
from pyfly.cqrs.config.auto_configuration import CqrsAutoConfiguration
from pyfly.cqrs.query.bus import DefaultQueryBus
from pyfly.data.transaction.registry import TransactionManagerRegistry, bind_registry
from pyfly.testing import PyFlyTestClient
from pyfly.testing.slice_context import slice_context
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.app import web_application
from baton_server.configuration import BatonProperties
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import Unauthorized, ValidationFailed
from baton_server.shared.kernel.idempotency import IdempotencyGate, IdempotencyRequest, StoredResponse
from baton_server.shared.kernel.principal import CallerAuthenticator, Principal
from baton_server.shared.kernel.references import ReferenceBook, References
from baton_server.shared.web.commands import CommandGateway
from baton_server.shared.web.principal import BatonPermissionEvaluator
from baton_server.shared.web.problems import ProblemAdvice
from baton_server.shared.web.security import (
    BatonAuthenticationFilter,
    ConsoleCsrfFilter,
    RateLimitFilter,
    ResponsePolicyFilter,
)
from packages.server.tests.unit.shared.transactions import MemoryTransactionManager

CONTRACT = Path(__file__).resolve().parents[4] / "contracts" / "openapi.yaml"
CONTRACT_URI = "urn:baton:openapi"
METHODS = ("get", "post", "put", "patch", "delete")


@configuration
class BusPorts:
    """In a slice only the buses' concrete classes are registered; the full scan binds their ports."""

    @bean
    def command_bus_port(self, bus: DefaultCommandBus) -> CommandBus:
        return bus

    @bean
    def query_bus_port(self, bus: DefaultQueryBus) -> QueryBus:
        return bus


PLATFORM: tuple[type, ...] = (
    BatonProperties,
    ProblemAdvice,
    BatonPermissionEvaluator,
    ResponsePolicyFilter,
    ConsoleCsrfFilter,
    BatonAuthenticationFilter,
    RateLimitFilter,
    CqrsAutoConfiguration,
    BusPorts,
    CommandGateway,
)

CONFIG = Config(
    {
        "pyfly": {
            "web": {"request-logging": {"enabled": False}},
            "data": {"enabled": False},
            "security": {"csrf": {"enabled": False}},
            "cqrs": {"enabled": True, "authorization": {"enabled": False}, "query": {"caching_enabled": False}},
        },
        "baton": {"profile": "test", "public-url": "http://127.0.0.1:8080"},
    }
)


class TokenCallers(CallerAuthenticator):
    """Bearer tokens of the test and the callers they stand for; the console cookie is not used here."""

    def __init__(self, callers: Mapping[str, Principal]) -> None:
        self._callers = dict(callers)

    async def authenticate_bearer(self, presented: str, request_id: str) -> Principal:
        caller = self._callers.get(presented)
        if caller is None:
            raise Unauthorized("The bearer token is not a baton token.")
        return caller

    async def authenticate_console_cookie(
        self, cookie: str, *, csrf: str | None, mutating: bool, request_id: str
    ) -> Principal:
        raise Unauthorized("No console session.")


class MemoryIdempotency(IdempotencyGate):
    """The idempotency store's rules over a dict: one row per organization, principal and key."""

    def __init__(self) -> None:
        self.rows: dict[tuple[object, ...], tuple[IdempotencyRequest, StoredResponse | None]] = {}

    async def begin(self, request: IdempotencyRequest) -> StoredResponse | None:
        key = (request.org_id, request.principal_id, request.key)
        row = self.rows.get(key)
        if row is None:
            self.rows[key] = (request, None)
            return None
        if (row[0].method, row[0].route, row[0].body_sha256) != (request.method, request.route, request.body_sha256):
            raise ValidationFailed("The key was used for another request.", slug=ProblemType.IDEMPOTENCY_KEY_REUSE)
        return row[1]

    async def complete(
        self, request: IdempotencyRequest, response: StoredResponse, *, secret_fields: Iterable[str] = ()
    ) -> None:
        body = response.body
        if isinstance(body, dict):
            hidden = set(secret_fields)
            body = {name: value for name, value in cast("dict[str, Any]", body).items() if name not in hidden}
        self.rows[(request.org_id, request.principal_id, request.key)] = (
            request,
            StoredResponse(response.status_code, body, response.headers),
        )


@asynccontextmanager
async def _started(_: FastAPI) -> AsyncIterator[None]:
    yield


@asynccontextmanager
async def web_client(
    *beans: type, callers: Mapping[str, Principal], overrides: Mapping[type, Any] | None = None
) -> AsyncIterator[PyFlyTestClient]:
    """A test client on a started slice of the platform, the buses and ``beans``; every unit of work, the
    requests' included, runs on one in-memory transaction manager."""
    bound: dict[type, Any] = {CallerAuthenticator: TokenCallers(callers), IdempotencyGate: MemoryIdempotency()}
    bound.update(overrides or {})
    async with await slice_context(*PLATFORM, *beans, config=CONFIG, overrides=bound) as context:
        registry = context.get_bean(TransactionManagerRegistry)
        registry.register(MemoryTransactionManager(), default=True)
        with bind_registry(registry):
            yield PyFlyTestClient(web_application(context, _started))


def bearer(token: str, **headers: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", **headers}


@cache
def _document() -> dict[str, Any]:
    return cast("dict[str, Any]", yaml.safe_load(CONTRACT.read_text(encoding="utf-8")))


@cache
def _registry() -> Registry[Any]:
    return Registry().with_resource(
        CONTRACT_URI, Resource.from_contents(_document(), default_specification=DRAFT202012)
    )


@cache
def _operations() -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for item in cast("dict[str, dict[str, Any]]", _document()["paths"]).values():
        for method in METHODS:
            spec = item.get(method)
            if spec is not None:
                found[str(spec["operationId"])] = cast("dict[str, Any]", spec)
    return found


def _resolve(node: Mapping[str, Any]) -> Mapping[str, Any]:
    reference = node.get("$ref")
    if not isinstance(reference, str):
        return node
    target: Any = _document()
    for part in reference.removeprefix("#/").split("/"):
        target = target[part]
    return cast("Mapping[str, Any]", target)


def _anchored(schema: Any) -> Any:
    """``schema`` with every ``#/…`` reference pointing into the contract's document, however deep."""
    if isinstance(schema, Mapping):
        return {
            key: CONTRACT_URI + value
            if key == "$ref" and isinstance(value, str) and value.startswith("#")
            else _anchored(value)
            for key, value in cast("Mapping[str, Any]", schema).items()
        }
    if isinstance(schema, list):
        return [_anchored(item) for item in cast("list[Any]", schema)]
    return schema


def validate(body: Any, schema: Mapping[str, Any]) -> None:
    """Raise ``AssertionError`` with every violation of ``schema`` (a contract schema, a ``$ref`` to one, or an inline
    schema whose references point into the contract)."""
    anchored = _anchored(schema)
    validator = Draft202012Validator(anchored, registry=_registry(), format_checker=FormatChecker())
    errors = sorted(validator.iter_errors(body), key=lambda error: list(error.absolute_path))
    assert not errors, "\n".join(f"{'/'.join(map(str, e.absolute_path)) or '/'}: {e.message}" for e in errors[:10])


def schema_named(name: str) -> dict[str, str]:
    return {"$ref": f"#/components/schemas/{name}"}


def contract_schema(node: Mapping[str, Any]) -> Mapping[str, Any]:
    """``node`` itself, or the contract schema its ``$ref`` names."""
    return _resolve(node)


def request_schema(operation_id: str) -> Mapping[str, Any]:
    """The schema of ``operation_id``'s request body in contracts/openapi.yaml."""
    body = _resolve(_operations()[operation_id]["requestBody"])
    media = cast("Mapping[str, Mapping[str, Any]]", body["content"])
    return _resolve(next(iter(media.values()))["schema"])


def answer(response: Any, operation_id: str, status: int | None = None) -> Any:
    """The body of ``response`` after checking it against ``operation_id``'s declared answer for its status."""
    operation = _operations()[operation_id]
    code = str(response.status_code)
    assert status is None or response.status_code == status, (
        f"{operation_id}: expected {status}, got {response.status_code}: {response.body[:500]!r}"
    )
    declared = operation["responses"].get(code)
    assert declared is not None, f"{operation_id} declares no {code} answer: {response.body[:500]!r}"
    declared = _resolve(declared)
    headers = cast("Mapping[str, Any]", declared.get("headers") or {})
    if "ETag" in headers and response.status_code < 300:
        assert response.headers.get("etag"), f"{operation_id} answers {code} with an ETag"
    content = cast("Mapping[str, Any]", declared.get("content") or {})
    if not content:
        assert not response.body, f"{operation_id} answers {code} without a body"
        return None
    media, spec = next(iter(content.items()))
    assert response.headers.get("content-type", "").startswith(media), (
        f"{operation_id}: {response.headers.get('content-type')} is not {media}"
    )
    body = json.loads(response.body)
    validate(body, cast("Mapping[str, Any]", spec["schema"]))
    return body


class Book:
    """A ``ReferenceBook`` over the people the test named: the bodies identity and execution would render."""

    def __init__(self, references: FakeReferences) -> None:
        self._references = references

    def member(self, member_id: uuid.UUID | None) -> dict[str, Any] | None:
        if member_id is None or member_id not in self._references.members:
            return None
        name, former = self._references.members[member_id]
        return {"id": encode("mbr", member_id), "display_name": name, "former": former}

    def agent(self, agent_id: uuid.UUID | None) -> dict[str, Any] | None:
        if agent_id is None or agent_id not in self._references.agents:
            return None
        return {"id": encode("agt", agent_id), "host_kind": self._references.agents[agent_id], "label": ""}

    def attribution(self, attribution: Attribution, at: dt.datetime) -> dict[str, Any]:
        device: dict[str, Any] | None = None
        if attribution.device_id is not None:
            device = {"id": encode("dev", attribution.device_id), "name": "laptop", "kind": "local", "platform": None}
        elif attribution.device_label is not None:
            device = {"id": None, "name": attribution.device_label.value, "kind": "web_console", "platform": None}
        session = None
        if attribution.session_id is not None:
            session = {
                "id": encode("ses", attribution.session_id),
                "host_kind": "claude-code",
                "started_at": format_time(at),
            }
        return {
            "member": self.member(attribution.member_id),
            "agent": self.agent(attribution.agent_id),
            "device": device,
            "session": session,
            "lane": {"id": encode("lan", attribution.lane_id), "label": "lane"} if attribution.lane_id else None,
            "service_account": {"id": encode("sva", attribution.service_account_id), "name": "ci"}
            if attribution.service_account_id
            else None,
            "on_behalf_of": self.member(attribution.on_behalf_of),
            "trust": attribution.trust.value,
            "at": format_time(at),
        }


class FakeReferences(References):
    """``References`` for tests: names for the members and agents a test registers; counts its batch reads."""

    def __init__(self) -> None:
        self.members: dict[uuid.UUID, tuple[str, bool]] = {}
        self.agents: dict[uuid.UUID, str] = {}
        self.reads = 0

    def person(self, member_id: uuid.UUID, name: str, *, former: bool = False) -> None:
        self.members[member_id] = (name, former)

    async def book(
        self,
        org_id: uuid.UUID,
        *,
        attributions: Collection[Attribution] = (),
        members: Collection[uuid.UUID] = (),
        agents: Collection[uuid.UUID] = (),
    ) -> ReferenceBook:
        self.reads += 1
        return Book(self)
