"""An MCP call's idempotency digest is the SHA-256 of its arguments in full RFC 8785 form, as a REST body's is
(ADR 0055, contracts/mcp.md "Answers"): ``1.0`` and ``1`` hash alike, and arguments with no canonical form answer
422 ``validation`` instead of failing the call."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from mcp import types
from pyfly.security import SecurityContextHolder

from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall, arguments_digest
from baton_server.integration.mcp.catalog import Catalog
from baton_server.integration.mcp.dispatch import ToolDispatcher, ToolFunction, ToolSet
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.principal import Scope
from baton_server.shared.web.principal import BatonPermissionEvaluator, security_context_for
from packages.server.tests.mcp.support import caller

CONTRACTS = Path(__file__).resolve().parents[4] / "contracts"
CLAIM = "clm_01jfb0q4z6x8n2m4k6h8g0f2d4"


def test_arguments_written_in_another_order_and_with_1_0_hash_as_their_canonical_form() -> None:
    """The key is left out, members sort by name, and 1.0 is written 1: both calls hash as {"a":1,"b":2}."""
    expected = hashlib.sha256(b'{"a":1,"b":2}').digest()

    assert arguments_digest({"b": 2, "a": 1.0, "idempotency_key": "first"}) == expected
    assert arguments_digest({"a": 1, "b": 2, "idempotency_key": "second"}) == expected


class Release(ToolSet):
    """``baton_release`` as far as its idempotent request: it takes the call's digest, then finds no claim."""

    def tools(self) -> Mapping[str, ToolFunction]:
        return {"baton_release": self.release}

    async def release(self, call: ToolCall) -> ToolAnswer:
        call.idempotency()
        raise NotFound("claim")


async def release(fencing_token: int) -> types.CallToolResult:
    dispatcher = ToolDispatcher(Catalog.load(CONTRACTS), [Release()], BatonPermissionEvaluator())
    arguments: dict[str, Any] = {"claim": CLAIM, "fencing_token": fencing_token, "idempotency_key": "release-1"}
    with SecurityContextHolder.using(security_context_for(caller(Scope.READ, Scope.CLAIMS))):
        return await dispatcher.call("baton_release", arguments)


def problem_of(result: types.CallToolResult) -> Mapping[str, Any]:
    assert result.is_error, result
    return (result.structured_content or {})["problem"]


async def test_a_call_with_an_integer_past_2_to_the_53_answers_422_validation_naming_the_argument() -> None:
    found = problem_of(await release(2**53))

    assert (found["status"], found["slug"]) == (422, "validation")
    assert [error["pointer"] for error in found["errors"]] == ["/fencing_token"]


async def test_a_call_with_the_largest_safe_integer_gets_past_the_digest() -> None:
    assert problem_of(await release(2**53 - 1))["slug"] == "not-found"
