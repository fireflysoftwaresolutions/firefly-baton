"""A viewer's agent at ``/mcp`` is refused centrally, as at REST (ADR 0048): every call is marked
``viewer_refused`` exactly when the operation it runs refuses viewers (``x-baton-authorization.viewer`` of the tool's
``x-baton.rest_operations`` in contracts/openapi.yaml), so ``ProjectAccess.require`` answers 403 to a viewer whatever
role the handler asks for. A tool with operations of both kinds marks the call by the operation its arguments pick:
accepting a handoff refuses a viewer, declining one does not.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from pyfly.security import SecurityContextHolder

from baton_protocol.ids import encode
from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.catalog import Catalog
from baton_server.integration.mcp.dispatch import ToolDispatcher, ToolFunction, ToolSet
from baton_server.integration.mcp.viewers import CHOSEN_BY_ARGUMENTS, REFUSED_OPERATIONS, operation_of, refuses_viewers
from baton_server.shared.kernel.principal import Scope
from baton_server.shared.web.principal import BatonPermissionEvaluator, security_context_for
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import MODERN, caller, connected, http, problem, text_of

CONTRACTS = Path(__file__).resolve().parents[4] / "contracts"
CATALOG = Catalog.load(CONTRACTS)
HANDOFF = "hof_01jfb0q4z6x8n2m4k6h8g0f2d4"
REQUEST = "req_01jfb0q4z6x8n2m4k6h8g0f2d4"


def viewer_stances() -> dict[str, str]:
    document = cast("dict[str, Any]", yaml.safe_load((CONTRACTS / "openapi.yaml").read_text(encoding="utf-8")))
    return {
        operation["operationId"]: operation.get("x-baton-authorization", {}).get("viewer")
        for item in document["paths"].values()
        for operation in item.values()
        if isinstance(operation, dict) and "operationId" in operation
    }


def test_the_refused_operations_of_the_tools_are_the_contracts() -> None:
    stances = viewer_stances()
    used = {operation for tool in CATALOG.tools for operation in tool.rest_operations if operation in stances}
    assert {operation for operation in used if stances[operation] == "refused"} == REFUSED_OPERATIONS


def test_the_tools_whose_arguments_pick_the_operation_are_those_that_mix_a_refused_one_with_others() -> None:
    stances = viewer_stances()
    mixed = set()
    for tool in CATALOG.tools:
        known = {stances[operation] for operation in tool.rest_operations if operation in stances}
        if "refused" in known and len(known) > 1:
            mixed.add(tool.name)
    assert mixed == set(CHOSEN_BY_ARGUMENTS)


def test_a_tool_no_argument_chooser_knows_is_marked_when_any_of_its_operations_refuses_viewers() -> None:
    plans = CATALOG.tool("baton_plans")
    assert plans is not None
    mixed = dataclasses.replace(plans, name="baton_plans_and_new", rest_operations=("listPlans", "createPlan"))
    reads = dataclasses.replace(plans, name="baton_plans_and_get", rest_operations=("listPlans", "getPlan"))
    assert refuses_viewers(mixed, {}) is True
    assert refuses_viewers(reads, {}) is False


class Recorder(ToolSet):
    """Tool functions that record whether the call reached them marked ``viewer_refused``."""

    def __init__(self) -> None:
        self.marks: list[bool] = []

    def _record(self, call: ToolCall) -> Any:
        self.marks.append(call.principal.viewer_refused)
        return ToolAnswer({}, "recorded")

    def tools(self) -> Mapping[str, ToolFunction]:
        async def record(call: ToolCall) -> ToolAnswer:
            return cast("ToolAnswer", self._record(call))

        return dict.fromkeys(("baton_plan_new", "baton_plans", "baton_handoff_respond", "baton_answer"), record)


@pytest.mark.parametrize(
    ("tool", "arguments", "refused"),
    [
        ("baton_plan_new", {"kind": "plan", "title": "EU phones study", "body": "Desk research first."}, True),
        ("baton_plans", {}, False),
        ("baton_handoff_respond", {"handoff": HANDOFF, "action": "accept"}, True),
        ("baton_handoff_respond", {"handoff": HANDOFF, "action": "acknowledge"}, True),
        ("baton_handoff_respond", {"handoff": HANDOFF, "action": "decline", "reason": "Ana drafts it today."}, False),
        ("baton_handoff_respond", {"handoff": HANDOFF, "action": "withdraw"}, False),
        ("baton_answer", {"request": REQUEST, "text": "Yes, use the 2025 report."}, True),
        ("baton_answer", {"request": REQUEST, "decline": True, "text": "Not mine to answer."}, False),
        ("baton_answer", {"decision": "dec_01jfb0q4z6x8n2m4k6h8g0f2d4", "chosen": "A"}, True),
    ],
)
@pytest.mark.asyncio
async def test_a_call_is_marked_viewer_refused_exactly_when_its_operation_refuses_viewers(
    tool: str, arguments: dict[str, Any], refused: bool
) -> None:
    recorder = Recorder()
    dispatcher = ToolDispatcher(CATALOG, [recorder], BatonPermissionEvaluator())
    every = caller(Scope.READ, Scope.CLAIMS, Scope.WORK, Scope.PLANS, Scope.HANDOFFS, Scope.INBOX, Scope.LEDGER)
    with SecurityContextHolder.using(security_context_for(every)):
        await dispatcher.call(tool, arguments)
    assert recorder.marks == [refused]


def test_take_answer_runs_answer_request_only_when_it_accepts() -> None:
    spec = CATALOG.tool("baton_take_answer")
    assert spec is not None
    assert operation_of(spec, {"request": REQUEST, "accept": True}) == "answerRequest"
    assert operation_of(spec, {"request": REQUEST, "accept": False, "reason": "Ana drafts it."}) == "declineRequest"


async def as_viewer(baton: Any, org: Organization, issue: Callable[..., Any]) -> str:
    """Lea views the project only: her team role is viewer, and she holds no grant (ADR 0048)."""
    lea = await add_member(baton, org, "Lea")
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE team_members SET role = 'viewer' WHERE org_id = $1 AND team_id = $2 AND member_id = $3",
            org.id,
            org.team_id,
            lea.member_id,
        )
    return cast("str", await issue(org, member=lea))


@pytest.mark.asyncio(loop_scope="module")
async def test_a_viewers_agent_reads_the_plans_but_cannot_save_one(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    token = await as_viewer(baton, organization, issue)
    project = encode("prj", organization.project_id)
    async with connected(application.url, token, MODERN, client_name="claude-ai") as chat:
        saved = await chat.call_tool(
            "baton_plan_new", {"kind": "plan", "title": "EU phones study", "body": "Desk research.", "project": project}
        )
        plans = await chat.call_tool("baton_plans", {"project": project})
    assert problem(saved)["slug"] == "forbidden"
    assert not plans.is_error, text_of(plans)
    assert (plans.structured_content or {})["items"] == []


@pytest.mark.asyncio(loop_scope="module")
async def test_a_viewers_agent_is_refused_a_claim_with_403(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-79: Lea views the project only; her agent, with the session token its session start gave it, claims a path
    of the project's source and is refused with 403, and no claim is made."""
    device = await as_viewer(baton, organization, issue)
    start = {
        "host_kind": "claude-code",
        "host_session_id": uuid.uuid4().hex,
        "project": encode("prj", organization.project_id),
        "repo": {"remote": f"github.com/{organization.slug}/repo", "branch": "main"},
    }
    async with http(device, **{"Idempotency-Key": uuid.uuid4().hex}) as rest:
        started = await rest.post(f"{application.url}/v1/sessions", json=start)
    assert started.status_code == 201, started.text
    agent = started.json()["session_token"]["token"]
    source = encode("src", organization.source_id)
    claim = {"resource": {"kind": "path", "source": source, "patterns": ["src/ledger/**"]}}

    async with http(agent, **{"Idempotency-Key": uuid.uuid4().hex}) as rest:
        refused = await rest.post(f"{application.url}/v1/claims", json={**claim, "mode": "exclusive"})

    assert refused.status_code == 403, refused.text
    assert refused.headers["content-type"].startswith("application/problem+json")
    assert (refused.json()["slug"], refused.json()["detail"]) == (
        "forbidden",
        "You view this project, so you cannot claim in it.",
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        assert await connection.fetchval("SELECT count(*) FROM claims WHERE org_id = $1", organization.id) == 0
