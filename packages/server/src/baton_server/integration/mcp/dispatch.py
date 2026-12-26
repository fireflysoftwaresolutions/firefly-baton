"""From ``tools/call`` to the tool's command or query and back (contracts/mcp.md "Answers", mcp-auth.md "Scopes").

For every call, in this order:

1. The caller is the principal the authentication filter set; an admin token is refused (ADR 0024): no token an
   agent holds may act as an administrator at ``/mcp``.
2. The tool's scopes (``x-baton.scopes``) are checked by the same ``BatonPermissionEvaluator`` that answers the REST
   operations' ``@pre_authorize``; a missing one answers ``insufficient-scope``. A call whose operation refuses
   viewers is marked ``viewer_refused``, as the REST filter marks a request (``viewers``, ADR 0048).
3. The call takes its tokens from the REST rate limits (C-BE-20): a claim or a check from its session's claims
   and checks bucket, a write from the caller's mutations bucket; reads take none. A refusal answers 429
   ``rate-limited`` with ``retry_after``.
4. The arguments are checked against the tool's input schema; a violation answers 422 ``validation`` with the
   argument's pointer. ``as_of`` answers 422 ``validation`` at ``/as_of`` on a tool whose handlers do not read a past
   moment yet, as the journal's reads do: an answer about the present must never pass for one about the past.
5. A call that names its ``session`` acts in it (``SessionBinder``, execution's rule for a hook event of the
   session): the caller must hold the session, its own or one of its device's, live, else 404 ``not-found`` before
   the tool runs; the tool then sees the session and its agent in the principal, so every entry the call journals
   names both (contracts/mcp.md "Sessions").
6. A read tool first reads the organization's journal head (``HeadReader``), the position its answer includes at
   least, for the answer's ``_meta``. The tool function sends its command or query on pyfly's buses (the REST
   controllers' handlers) and builds the answer.
7. The structured content is checked against the tool's output schema before it leaves: an answer that breaks the
   contract is never sent (500 with the request id; the details go to the log).

Every refusal is a tool result with ``isError: true`` and the REST problem.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import re
import uuid
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Final, Protocol, cast

from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from mcp import types
from pyfly.logging import get_logger
from pyfly.security import SecurityContextHolder

from baton_server.integration.mcp import viewers
from baton_server.integration.mcp.answers import ToolAnswer, problem_of, refusal
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.catalog import Catalog, ToolSpec
from baton_server.integration.mcp.text import ANSWER_LIMIT, baton_line
from baton_server.shared.kernel.errors import Forbidden, NotFound, RateLimited, Unauthorized, ValidationFailed
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.text import ELLIPSIS
from baton_server.shared.web.principal import SCOPE_PERMISSION, BatonPermissionEvaluator, optional_principal
from baton_server.shared.web.security import CLAIMS_AND_CHECKS, MUTATIONS, BucketMap, Limit

log = get_logger(__name__)

type ToolFunction = Callable[[ToolCall], Awaitable[ToolAnswer]]

ADMIN_KIND = "admin"
AS_OF = "as_of"
AS_OF_NOT_ANSWERED = "as_of is not answered for this tool yet; leave it out to read the present state."


class HeadReader(Protocol):
    async def moment(self, principal: Principal) -> tuple[dt.datetime, int]:
        """The database time and the organization's journal head, published as the answer's position."""
        ...


class SessionBinder(Protocol):
    async def act_in(self, principal: Principal, session_id: uuid.UUID) -> Principal:
        """The caller acting in the live session it names; ``NotFound`` for a session that is not the caller's."""
        ...


SESSION = "session"


def acts_in_session(spec: ToolSpec) -> bool:
    """A tool whose input names the session the call acts in (``SessionHandle``)."""
    properties = spec.input_schema.get("properties")
    return isinstance(properties, Mapping) and SESSION in properties


class ToolSet(ABC):
    """The MCP tools of one part of baton; every ``@component`` that extends it is served."""

    @abstractmethod
    def tools(self) -> Mapping[str, ToolFunction]:
        """The tool functions by tool name."""

    def answers_as_of(self) -> frozenset[str]:
        """The tools of this set whose handlers read a past moment (R51); ``as_of`` on any other tool answers 422."""
        return frozenset()


def validator_of(schema: Mapping[str, Any]) -> Draft202012Validator:
    return Draft202012Validator(dict(schema), format_checker=FormatChecker())


def violations(validator: Draft202012Validator, value: Any) -> list[tuple[str, str]]:
    """Every violation of the validator's schema by ``value`` as (JSON pointer, message), in pointer order."""
    errors = sorted(validator.iter_errors(value), key=lambda error: [str(p) for p in error.absolute_path])
    return [("/" + "/".join(str(part) for part in error.absolute_path), error.message) for error in errors]


def _pointer(path: Sequence[Any]) -> str:
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in path) or "/"


def breached_fields(validator: Draft202012Validator, value: Any) -> list[str]:
    """The JSON pointers at which ``value`` breaks the validator's schema, each once and in pointer order, naming no
    value: a field the schema does not allow and a required field it lacks by their own pointer, a value that fits
    none of several shapes by what breaks the shape of its type, any other violation by the value's pointer."""
    found: set[str] = set()
    for error in validator.iter_errors(value):
        found.update(_fields_of(error))
    return sorted(found)


def _fields_of(error: ValidationError) -> list[str]:
    path = list(error.absolute_path)
    instance: Any = error.instance
    schema = cast("Mapping[str, Any]", error.schema) if isinstance(error.schema, Mapping) else {}
    if error.validator in ("anyOf", "oneOf") and error.context:
        branches: dict[Any, list[ValidationError]] = {}
        for inner in error.context:
            branches.setdefault(inner.relative_schema_path[0], []).append(inner)
        # A shape whose type the value does not have says nothing about its fields; of the rest, the closest fit.
        fitting = [
            branch
            for branch in branches.values()
            if not any(inner.validator == "type" and list(inner.absolute_path) == path for inner in branch)
        ]
        if fitting:
            return [field for inner in min(fitting, key=len) for field in _fields_of(inner)]
    names: list[str] = []
    if error.validator == "additionalProperties" and isinstance(instance, Mapping):
        allowed = cast("Mapping[str, Any]", schema.get("properties") or {})
        patterns = [re.compile(pattern) for pattern in cast("Mapping[str, Any]", schema.get("patternProperties") or {})]
        names = [
            str(name)
            for name in cast("Mapping[str, Any]", instance)
            if name not in allowed and not any(pattern.search(str(name)) for pattern in patterns)
        ]
    elif error.validator == "required" and isinstance(instance, Mapping):
        names = [str(name) for name in cast("Sequence[Any]", error.validator_value) if name not in instance]
    return [_pointer([*path, name]) for name in names] or [_pointer(path)]


_ANSWER_VALIDATORS: dict[str, Draft202012Validator] = {}


def require_answer_fits(spec: ToolSpec, body: Mapping[str, Any]) -> None:
    """Refuses (``ContractBreachError``) a body the tool's output schema refuses, for a tool that must know before a
    step it cannot undo, such as taking a session's notices; the dispatcher checks the final answer again."""
    validator = _ANSWER_VALIDATORS.get(spec.name)
    if validator is None:
        validator = _ANSWER_VALIDATORS[spec.name] = validator_of(spec.output_schema)
    breach = ContractBreachError.of(spec, breached_fields(validator, dict(body)))
    if breach is not None:
        breach.log()
        raise breach


def _client(context: Any) -> str | None:
    """``clientInfo.name`` of the calling client, from either protocol version's connection."""
    request_context = getattr(context, "request_context", None) if context is not None else None
    return client_of_request(request_context)


CLIENT_INFO_META = "io.modelcontextprotocol/clientInfo"


def client_of_request(request_context: Any) -> str | None:
    """``clientInfo.name`` from a request's context (the SDK's ``ServerRequestContext``): the protocol session's
    initialize parameters (2025-11-25, and 2026-07-28 when the request declares capabilities), else the client
    information a 2026-07-28 request carries in its ``_meta``; None when the client gave none."""
    session = getattr(request_context, "session", None)
    params = getattr(session, "client_params", None)
    value = getattr(getattr(params, "client_info", None), "name", None)
    if not (isinstance(value, str) and value):
        meta = getattr(request_context, "meta", None)
        info = meta.get(CLIENT_INFO_META) if isinstance(meta, Mapping) else None
        value = cast("Mapping[str, Any]", info).get("name") if isinstance(info, Mapping) else None
    return value if isinstance(value, str) and value else None


def _derived_key(context: Any) -> str | None:
    """A retry of a 2025-11-25 call repeats its request id within its protocol session: key the two together."""
    request_context = getattr(context, "request_context", None) if context is not None else None
    request = getattr(request_context, "request", None)
    headers = getattr(request, "headers", None)
    session = headers.get("mcp-session-id") if headers is not None else None
    request_id = getattr(request_context, "request_id", None)
    if not session or request_id is None:
        return None
    return "mcp-" + hashlib.sha256(f"{session}\n{request_id}".encode()).hexdigest()[:48]


CLAIM_TOOLS = frozenset({"baton_claim", "baton_check"})


def rate_keys(spec: ToolSpec, principal: Principal) -> list[tuple[str, Limit]]:
    """The REST limits a call counts against (C-BE-20), by what the tool does: a claim or a check takes the claims
    and checks bucket of its session, a write the caller's mutations bucket; a read takes none."""
    actor = principal.token_id or principal.console_session_id or principal.member_id or principal.org_id
    keys: list[tuple[str, Limit]] = []
    if spec.name in CLAIM_TOOLS:
        keys.append((f"claims:{principal.org_id}:{principal.session_id or actor}", CLAIMS_AND_CHECKS))
    if not spec.read_only:
        keys.append((f"mutations:{principal.org_id}:{actor}", MUTATIONS))
    return keys


class ToolDispatcher:
    """Runs the served tools; built by the MCP configuration from the catalog and every ``ToolSet`` bean."""

    def __init__(
        self,
        catalog: Catalog,
        toolsets: list[ToolSet],
        permissions: BatonPermissionEvaluator,
        buckets: BucketMap | None = None,
        heads: Sequence[HeadReader] = (),
        sessions: SessionBinder | None = None,
    ) -> None:
        self._catalog = catalog
        self._heads = tuple(heads)
        self._sessions = sessions
        self._permissions = permissions
        self._buckets = buckets if buckets is not None else BucketMap()
        functions: dict[str, ToolFunction] = {}
        past: set[str] = set()
        for toolset in toolsets:
            past |= toolset.answers_as_of()
            for tool, function in toolset.tools().items():
                if catalog.tool(tool) is None:
                    raise ValueError(f"{type(toolset).__name__} serves {tool}, which contracts/mcp-tools.json lacks")
                if tool in functions:
                    raise ValueError(f"{tool} is served twice")
                functions[tool] = function
        self._functions = functions
        self._past = frozenset(past)
        self._inputs = {tool: validator_of(spec.input_schema) for tool, spec in self._specs()}
        self._outputs = {tool: validator_of(spec.output_schema) for tool, spec in self._specs()}
        self._in_session = frozenset(tool for tool, spec in self._specs() if acts_in_session(spec))

    def _specs(self) -> list[tuple[str, ToolSpec]]:
        return [(tool.name, tool) for tool in self.served()]

    def served(self) -> list[ToolSpec]:
        """The tools this server runs, in the contract's order."""
        return [tool for tool in self._catalog.tools if tool.name in self._functions]

    async def call(self, name: str, arguments: Mapping[str, Any], context: Any = None) -> types.CallToolResult:
        try:
            spec = self._catalog.tool(name)
            function = self._functions.get(name)
            if spec is None or function is None:
                raise NotFound("tool")
            principal = viewers.marked(self._authorized(spec), spec, arguments)
            call = ToolCall(spec, principal, dict(arguments), _derived_key(context), _client(context))
            await self._take_tokens(spec, call.principal)
            self._check_arguments(spec, self._inputs[name], call.arguments)
            if AS_OF in call.arguments and name not in self._past:
                raise ValidationFailed(AS_OF_NOT_ANSWERED, errors=[("/as_of", "not supported")])
            call = await self._in_named_session(call)
            if spec.read_only:
                for heads in self._heads[:1]:
                    await heads.moment(call.principal)
            answer = await function(call)
        except Exception as error:  # every refusal and failure is the REST problem, as a tool error
            return refusal(problem_of(error))
        return self._checked(spec, answer)

    async def _in_named_session(self, call: ToolCall) -> ToolCall:
        """The call acting in the session it names, by execution's rule; a call that names none stays as it is."""
        if self._sessions is None or call.spec.name not in self._in_session:
            return call
        named = call.id(SESSION, "ses")
        if named is None:
            return call
        return dataclasses.replace(call, principal=await self._sessions.act_in(call.principal, named))

    def _authorized(self, spec: ToolSpec) -> Any:
        principal = optional_principal()
        if principal is None:
            raise Unauthorized
        if principal.token_kind == ADMIN_KIND:
            raise Forbidden("Admin tokens are not accepted at /mcp.")
        context = SecurityContextHolder.get_context()
        for scope in spec.scopes:
            self._permissions.has_permission(context, None, SCOPE_PERMISSION + scope.value)
        return principal

    async def _take_tokens(self, spec: ToolSpec, principal: Principal) -> None:
        for key, limit in rate_keys(spec, principal):
            wait = await self._buckets.take(key, limit)
            if wait is not None:
                raise RateLimited(wait)

    @staticmethod
    def _check_arguments(spec: ToolSpec, validator: Draft202012Validator, arguments: Mapping[str, Any]) -> None:
        found = violations(validator, dict(arguments))
        if found:
            pointer, message = found[0]
            raise ValidationFailed(
                f"The arguments do not match {spec.name}'s input schema at {pointer}: {baton_line(message, 200)}",
                errors=[(pointer, baton_line(message, 200)) for pointer, message in found[:20]],
            )

    def _checked(self, spec: ToolSpec, answer: ToolAnswer) -> types.CallToolResult:
        breach = ContractBreachError.of(spec, breached_fields(self._outputs[spec.name], dict(answer.body)))
        if breach is not None:
            breach.log()
            return refusal(problem_of(breach))
        budget = min(spec.text_budget, ANSWER_LIMIT)
        if len(answer.text) > budget:
            log.error("mcp_text_over_budget", tool=spec.name, length=len(answer.text), budget=budget)
            return dataclasses.replace(answer, text=answer.text[: budget - 1] + ELLIPSIS).result()
        return answer.result()


class ContractBreachError(RuntimeError):
    """A tool built an answer its output schema refuses: the server's bug, answered 500 with the request id. It names
    the tool, the published schema's document and version, and the fields (R48.5), never a value, so a test that
    builds such an answer fails with all three and the log keeps no content."""

    FIELDS_NAMED: Final = 10

    def __init__(self, tool: str, schema: str, fields: Sequence[str]) -> None:
        self.tool, self.schema, self.fields = tool, schema, list(fields)
        named = ", ".join(self.fields[: self.FIELDS_NAMED])
        more = len(self.fields) - self.FIELDS_NAMED
        super().__init__(
            f"{tool} answers outside its output schema of {schema} at {named}"
            + (f" and {more} more" if more > 0 else "")
        )

    @classmethod
    def of(cls, spec: ToolSpec, fields: Sequence[str]) -> ContractBreachError | None:
        return cls(spec.name, spec.schema, fields) if fields else None

    def log(self) -> None:
        log.error(
            "mcp_answer_breaks_contract", tool=self.tool, schema=self.schema, fields=self.fields[: self.FIELDS_NAMED]
        )
