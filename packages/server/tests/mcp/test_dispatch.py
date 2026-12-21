"""The dispatcher's own checks, behind the ``/mcp`` authentication filter (defense in depth, mcp-auth.md): a call
without the tool's scope, by an admin token or with no caller is refused as a tool error with the REST problem,
whatever let the request through. Tool functions here are the transport tests' probe tools."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import pytest
from mcp import types
from pyfly.security import SecurityContextHolder

from baton_server.integration.mcp.catalog import Catalog
from baton_server.integration.mcp.dispatch import ToolDispatcher, ToolFunction
from baton_server.shared.kernel.principal import Principal, Scope
from baton_server.shared.web.principal import BatonPermissionEvaluator, BatonSecurityContext, security_context_for
from packages.server.tests.mcp.support import caller
from packages.server.tests.mcp.test_transport import ProbeTools

CONTRACTS = Path(__file__).resolve().parents[4] / "contracts"


def dispatcher() -> ToolDispatcher:
    return ToolDispatcher(Catalog.load(CONTRACTS), [ProbeTools()], BatonPermissionEvaluator())


async def call_as(principal: Principal | None, tool: str) -> types.CallToolResult:
    context = security_context_for(principal) if principal is not None else BatonSecurityContext()
    with SecurityContextHolder.using(context):
        return await dispatcher().call(tool, {})


def slug(result: types.CallToolResult) -> str:
    assert result.is_error
    return str((result.structured_content or {})["problem"]["slug"])


async def test_a_call_without_the_tools_scope_is_refused() -> None:
    refused = await call_as(caller(Scope.READ), "baton_session_end")
    allowed = await call_as(caller(Scope.READ, Scope.CLAIMS), "baton_session_end")
    assert slug(refused) == "insufficient-scope"
    assert allowed.structured_content == {"ended": True}


async def test_an_admin_token_is_refused_even_with_every_scope() -> None:
    result = await call_as(caller(Scope.READ, Scope.CLAIMS, kind="admin"), "baton_session_end")
    assert slug(result) == "forbidden"
    assert (result.structured_content or {})["problem"]["detail"] == "Admin tokens are not accepted at /mcp."


async def test_a_call_without_a_caller_is_refused() -> None:
    assert slug(await call_as(None, "baton_session_end")) == "unauthorized"


def test_a_toolset_serving_a_tool_outside_the_contract_stops_the_server() -> None:
    class Stray(ProbeTools):
        def tools(self) -> Mapping[str, ToolFunction]:
            return {"baton_stray": self.fetch}

    with pytest.raises(ValueError, match=r"serves baton_stray, which contracts/mcp-tools\.json lacks"):
        ToolDispatcher(Catalog.load(CONTRACTS), [Stray()], BatonPermissionEvaluator())
