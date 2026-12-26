"""One tool call as a tool function sees it: the tool, the caller, the checked arguments and the call's
idempotency (contracts/mcp.md "Answers": ``idempotency_key`` as an argument, ids as TypeIDs).

Arguments are already valid against the tool's input schema when a tool function reads them; what the schema
cannot say (an id of the right kind) answers 422 ``validation`` with the argument's pointer, as a REST body field
would (``shared.web.representation``).
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from baton_protocol.canonical import CanonicalValueError, jcs
from baton_server.integration.mcp.catalog import ToolSpec
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.idempotency import IdempotencyRequest
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.web.representation import body_id, body_ids

IDEMPOTENCY_METHOD = "MCP"
IDEMPOTENCY_ARGUMENT = "idempotency_key"


def route_of(tool: str) -> str:
    """The route an MCP call stores its idempotency key under: one per tool."""
    return f"mcp:{tool}"


def arguments_digest(arguments: Mapping[str, Any]) -> bytes:
    """SHA-256 of the arguments in full RFC 8785 form (``jcs``, as a REST body's digest, ADR 0055) without the key
    itself: a replay with other arguments is a reuse of the key (422 ``idempotency-key-reuse``). Arguments with no
    canonical form (an integer past 2^53-1, a lone surrogate, nesting deeper than 64) answer 422 ``validation``,
    naming the first argument that has none."""
    kept = {key: value for key, value in arguments.items() if key != IDEMPOTENCY_ARGUMENT}
    try:
        return hashlib.sha256(jcs(kept)).digest()
    except CanonicalValueError as error:
        name = next((key for key, value in kept.items() if not _canonical(value)), None)
        pointer = "" if name is None else "/" + name.replace("~", "~0").replace("/", "~1")  # RFC 6901
        raise ValidationFailed(
            f"The arguments have no canonical JSON form (RFC 8785): {error}.", errors=[(pointer, str(error))]
        ) from error


def _canonical(value: object) -> bool:
    try:
        jcs(value)
    except CanonicalValueError:
        return False
    return True


@dataclass(frozen=True, slots=True)
class ToolCall:
    spec: ToolSpec
    principal: Principal
    arguments: Mapping[str, Any]
    derived_key: str | None = None
    """A key derived from the protocol session and the request id, for a retried call without ``idempotency_key``."""
    client: str | None = None
    """The MCP client's name as it introduced itself (``clientInfo.name``), for the agent ``mcp:<host>``."""

    def act_in(self, principal: Principal) -> None:
        """The call acting in the session its tool resolved (``ToolKit.session``): from here on ``principal`` names
        that session and its agent, so every command the tool sends with it journals both. The one change a call
        takes after the dispatcher built it; the tool functions read ``call.principal`` after resolving the session."""
        object.__setattr__(self, "principal", principal)

    def get(self, key: str, default: Any = None) -> Any:
        return self.arguments.get(key, default)

    def text(self, key: str) -> str | None:
        value = self.arguments.get(key)
        return value if isinstance(value, str) else None

    def mapping(self, key: str) -> Mapping[str, Any]:
        value = self.arguments.get(key)
        return cast("Mapping[str, Any]", value) if isinstance(value, Mapping) else {}

    def strings(self, key: str) -> tuple[str, ...]:
        value = self.arguments.get(key)
        return tuple(str(item) for item in cast("Sequence[Any]", value)) if isinstance(value, list) else ()

    def id(self, key: str, prefix: str) -> uuid.UUID | None:
        """The record an argument names by TypeID, or None when the argument is absent."""
        return body_id(self.text(key), prefix, f"/{key}")

    def required_id(self, key: str, prefix: str) -> uuid.UUID:
        found = self.id(key, prefix)
        if found is None:  # the input schema requires it; a schema without the requirement is the contract's bug
            raise KeyError(key)
        return found

    def ids(self, key: str, prefix: str) -> tuple[uuid.UUID, ...]:
        return body_ids(self.strings(key), prefix, f"/{key}")

    def idempotency(self) -> IdempotencyRequest | None:
        """The call's idempotent request: its ``idempotency_key``, else the key derived for a retry, else none."""
        key = self.text(IDEMPOTENCY_ARGUMENT) or self.derived_key
        principal_id = self.principal.token_id or self.principal.console_session_id or self.principal.member_id
        if key is None or principal_id is None:
            return None
        return IdempotencyRequest(
            org_id=self.principal.org_id,
            principal_id=principal_id,
            key=key,
            method=IDEMPOTENCY_METHOD,
            route=route_of(self.spec.name),
            body_sha256=arguments_digest(self.arguments),
        )
