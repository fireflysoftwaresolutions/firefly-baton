"""``baton_agent_set``: the calling agent's capabilities and surfaces (contracts/mcp.md, ADR 0042), through
identity's ``updateAgent`` on the caller's own agent only, rendered by the identity controller's ``agent_body``.

The agent is the one the caller's token or session names; a caller without one (a person's own token outside an
agent) answers 404 like an unknown agent. A stale ``base_version`` answers ``stale-version`` with the current agent.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from pyfly.container import component

from baton_server.identity.adapters.web.bodies import agent_body
from baton_server.identity.application.api import IdentityApi
from baton_server.identity.application.messages import UpdateAgent
from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import Lines, name
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.web.commands import Answer


def agent_text(agent: Mapping[str, Any]) -> str:
    capabilities = ", ".join(name(value, 40) for value in cast("list[Any]", agent.get("capabilities") or [])) or "none"
    surfaces = ", ".join(name(value, 60) for value in cast("list[Any]", agent.get("surfaces") or [])) or "none"
    return (
        Lines(1200)
        .add(f"Agent {name(agent.get('id'))} ({name(agent.get('host_kind') or agent.get('label') or '-')}):")
        .add(f"capabilities {capabilities}; surfaces {surfaces}; version {name(agent.get('version'))}.")
        .text()
    )


@component
class AgentTools(ToolSet):
    def __init__(self, kit: ToolKit, identity: IdentityApi) -> None:
        self._kit = kit
        self._identity = identity

    def tools(self) -> Mapping[str, ToolFunction]:
        return {"baton_agent_set": self.set_agent}

    async def set_agent(self, call: ToolCall) -> ToolAnswer:
        await self._kit.session(call)
        if call.get("capabilities") is None and call.get("surfaces") is None:
            raise ValidationFailed("Change capabilities, surfaces or both.", errors=[("/capabilities", "empty")])
        agent_id = call.principal.agent_id
        if agent_id is None:
            raise NotFound("agent")
        command = UpdateAgent(
            call.principal,
            agent_id,
            call.get("base_version"),
            capabilities=call.strings("capabilities") if call.get("capabilities") is not None else None,
            surfaces=call.strings("surfaces") if call.get("surfaces") is not None else None,
        )
        principal = call.principal
        known = await self._identity.references(
            principal.org_id, members=[principal.member_id] if principal.member_id else []
        )
        agent = await self._kit.send(call, command, lambda view: Answer(agent_body(view, dict(known.members))))
        return ToolAnswer(agent, agent_text(agent), position_meta())
