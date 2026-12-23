"""``baton_distribute_apply`` changes no step of a run in a project the person only views (D425, R55.4, ADR 0048).

The person applies a distribution of their initiative's plan from their own chat, the one place a distribution counts
as theirs. The dispatcher marks the call viewer-refused by its operation (``applyDistribution``), the tool sends the
person's confirmed apply, and the plan's step units reach execution, which reads each step's run as a write. Ana owns
a run in the web team's project, which answers for its steps, and was lowered to viewer there: its step stays as it
was (403), and the same apply passes once she works in that project again.

The tool, the dispatcher and the handler are the server's own; the buses are the boundary, as in the eligibility
tests: the kit answers the session read and hands the apply to the real handler, over the plan services of the REST
tests (work on in-memory ports, execution's real API on its in-memory world).
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pyfly.security import SecurityContextHolder

from baton_protocol.ids import encode
from baton_server.execution.application.commands import GetSession
from baton_server.identity.application.connectors import TOKEN_KIND as OAUTH_TOKEN_KIND
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.catalog import Catalog
from baton_server.integration.mcp.dispatch import ToolDispatcher
from baton_server.integration.mcp.tools.assignments import AssignmentTools
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import Principal, Surface
from baton_server.shared.web.principal import BatonPermissionEvaluator, security_context_for
from baton_server.work.application.bodies import WorkBodies
from baton_server.work.application.commands import ApplyDistribution
from baton_server.work.application.handlers import ApplyDistributionHandler
from packages.server.tests.mcp.support import problem
from packages.server.tests.unit.shared.transactions import MemoryTransactionManager, memory_transactions
from packages.server.tests.unit.work.test_work_services import ANA, CARL, principal
from packages.server.tests.web.support import FakeReferences
from packages.server.tests.web.test_plan_work_runs import Launch, eu_fee_launch

CONTRACTS = Path(__file__).resolve().parents[4] / "contracts"
CATALOG = Catalog.load(CONTRACTS)
SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-5e5510000c4a")
REASON = "Spread the fee benchmarks by load."


@pytest.fixture(autouse=True)
def transactions() -> Iterator[MemoryTransactionManager]:
    with memory_transactions() as manager:
        yield manager


class OwnChat:
    """The person's own claude.ai session; an apply goes to the real handler."""

    def __init__(self, handler: ApplyDistributionHandler) -> None:
        self.handler = handler

    async def optional_session(self, call: ToolCall) -> uuid.UUID:
        return SESSION

    async def session(self, call: ToolCall) -> uuid.UUID:
        return SESSION

    async def ask(self, query: Any) -> dict[str, Any]:
        assert isinstance(query, GetSession)
        return {"id": encode("ses", SESSION), "host_kind": "mcp:claude-ai"}

    async def send(self, call: ToolCall, command: Any) -> Any:
        assert isinstance(command, ApplyDistribution)
        return await self.handler.do_handle(command)


def chat_of_ana() -> Principal:
    """Ana through the Claude connector: the chat connector's OAuth grant, on a chat surface."""
    return dataclasses.replace(
        principal(ANA), surface=Surface.CLAUDE_CONNECTORS, token_kind=OAUTH_TOKEN_KIND, trust=TrustLevel.MCP_CONNECTOR
    )


def dispatcher_of(launch: Launch) -> ToolDispatcher:
    references = FakeReferences()
    references.person(ANA, "Ana")
    references.person(CARL, "Carl")
    bodies = WorkBodies(references, launch.harness.clock, launch.harness.items)
    handler = ApplyDistributionHandler(launch.services.distribution, bodies)
    return ToolDispatcher(CATALOG, [AssignmentTools(OwnChat(handler))], BatonPermissionEvaluator())  # pyright: ignore[reportArgumentType]


async def apply_arguments(launch: Launch, caller: Principal) -> dict[str, Any]:
    """The preview's basis, and Carl, who works in the web team's project, for the plan's one step it offers (an
    initiative's plan proposes nobody, R55.2)."""
    preview = await launch.services.distribution.preview(caller, launch.plan, by=("load",), reassign_not_started=False)
    [proposal] = [p for p in preview.proposals if p.offered and p.unit.step is not None]
    assert proposal.unit.step is not None
    return {
        "session": encode("ses", SESSION),
        "plan": launch.plan,
        "basis": {
            "position": preview.position,
            "by": ["load"],
            "reassign_not_started": False,
            "inputs_sha256": preview.inputs_sha256,
        },
        "changes": [
            {
                "unit": f"step:{encode('stp', proposal.unit.step.step_id)}",
                "responsible": {"member": encode("mbr", CARL)},
            }
        ],
        "reason": REASON,
    }


async def test_a_distribution_from_the_persons_chat_assigns_no_step_of_a_project_they_only_view() -> None:
    launch = await eu_fee_launch()
    world = launch.world
    assert world.projects.project is not None
    # execution's project is the web team's, so Carl may take its steps as the assignment rule reads it
    world.projects.project = dataclasses.replace(world.projects.project, project_id=launch.viewed, key="acme/web")
    world.identity.names.update({ANA: "Ana", CARL: "Carl"})
    run = launch.run(launch.viewed, launch.plan_id, owner=ANA)  # her own run, from before she was lowered to viewer
    [step] = run.steps
    caller = chat_of_ana()
    dispatcher = dispatcher_of(launch)
    arguments = await apply_arguments(launch, caller)

    with SecurityContextHolder.using(security_context_for(caller)):
        refused = await dispatcher.call("baton_distribute_apply", arguments)

    assert (problem(refused)["slug"], problem(refused)["role"]) == ("forbidden", "viewer")
    assert run.step(step.id).responsible is None
    world.projects.viewers_in[launch.viewed] = set()  # Ana works in the web team's project again
    with SecurityContextHolder.using(security_context_for(caller)):
        applied = await dispatcher.call("baton_distribute_apply", await apply_arguments(launch, caller))
    assert not applied.is_error, applied.structured_content
    assert (applied.structured_content or {})["applied"] == 1
    assert run.step(step.id).responsible is not None
