"""A call of a chat's session keeps its claims (ADR 0040, R38.24): once the call's own unit commits, execution asks
coordination to renew the session's connector claims, which renews those with less than half their lease left.

Coordination is the boundary here: the fake records each session it was asked to renew and the attribution the
renewal is journaled with.
"""

import dataclasses

from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.execution.domain.sessions import Liveness
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import Principal, Surface
from packages.server.tests.unit.execution.world import PROJECT, World, device_principal


def chat_principal() -> Principal:
    """Ana's Claude chat, through the Claude connector."""
    return dataclasses.replace(device_principal(), surface=Surface.CLAUDE_CONNECTORS, trust=TrustLevel.MCP_CONNECTOR)


async def test_a_chats_call_asks_coordination_to_renew_its_connector_claims() -> None:
    world = World()
    chat = chat_principal()
    request = SessionStartRequest(host_kind="mcp:claude-ai", project_id=PROJECT.project_id)
    session = (await world.sessions.start(chat, request)).session
    assert session.liveness is Liveness.CALLS
    calling = dataclasses.replace(chat, session_id=session.id)
    await world.sessions.heartbeat(calling, session.id, activity=True)
    ((renewed, attribution),) = world.coordination.connector_renewals
    assert renewed == session.id
    assert (attribution.session_id, attribution.trust) == (session.id, TrustLevel.MCP_CONNECTOR)
