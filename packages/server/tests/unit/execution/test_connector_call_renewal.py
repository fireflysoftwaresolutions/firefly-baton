"""A call of a chat's session keeps its claims (ADR 0040, R38.24) and the locks of the items it works on (R24.2):
once the call's own unit commits, execution asks coordination to renew the session's connector claims, which renews
those with less than half their lease left, and the locks of its work, as the session's heartbeat does.

Coordination is the boundary here: the fake records each session it was asked to renew, the attribution the
renewal is journaled with, and the work whose locks it was asked to renew. Where the lock's cause is coordination's
own rule (a claim the session holds on one of the item's activities), the call reaches the real claims service.
"""

import dataclasses
import uuid
from typing import Any

from baton_server.coordination.application.api import CoordinationApi, LockCause
from baton_server.coordination.application.claims import ClaimSpec
from baton_server.coordination.domain.claims import ResourceKind
from baton_server.execution.application.commands import TouchSession
from baton_server.execution.application.handlers import TouchSessionHandler
from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.execution.domain.sessions import Liveness
from baton_server.execution.domain.work import RunMode, Step
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import Principal, Surface
from packages.server.tests.unit.coordination.test_claim_service import World as Claims
from packages.server.tests.unit.coordination.test_lock_renewal import renewed
from packages.server.tests.unit.execution.world import PROJECT, World, device_principal
from packages.server.tests.unit.shared.transactions import memory_transactions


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


async def test_a_cowork_sessions_call_renews_the_lock_of_the_item_its_activity_runs_in_once_the_call_commits() -> None:
    """Ana's Cowork session (the Claude connector) researches an item with no branch: each call renews the item's
    lock (cause activity), after the call's unit committed, so no item scope lock is taken inside the call's
    transaction (P4)."""
    world = World()
    cowork = chat_principal()
    request = SessionStartRequest(host_kind="mcp:claude-ai", project_id=PROJECT.project_id)
    session = (await world.sessions.start(cowork, request)).session
    calling = dataclasses.replace(cowork, session_id=session.id)
    item = world.items.add("RS-ihu5cyodam75")
    await world.runs.start_activity(calling, item="RS-ihu5cyodam75", title="Collect sources")
    renew, units = world.coordination.renew_locks_of_session, []

    async def renew_after(principal: Principal, **work: Any) -> int:
        units.append(transactions.log[-1])
        return await renew(principal, **work)

    world.coordination.renew_locks_of_session = renew_after
    with memory_transactions() as transactions:
        await TouchSessionHandler(world.sessions, world.clock).do_handle(TouchSession(calling, session.id))

    assert world.coordination.worked == [{item: LockCause.ACTIVITY}]
    assert [step[0] for step in units] == ["commit"]


async def test_a_cowork_sessions_call_renews_the_lock_of_the_item_whose_run_step_it_runs_with_no_activity() -> None:
    """Ana's Cowork session runs a step of the item's run and has no activity and no branch: its work is that step
    alone, and each call still renews the item's lock (cause step)."""
    world = World()
    cowork = chat_principal()
    request = SessionStartRequest(host_kind="mcp:claude-ai", project_id=PROJECT.project_id)
    session = (await world.sessions.start(cowork, request)).session
    calling = dataclasses.replace(cowork, session_id=session.id)
    run = await world.runs.start_run(
        calling,
        goal="EU pricing readout",
        mode=RunMode.AUTO,
        kind_of_work="market-research",
        estimate_minutes=60,
        project_id=PROJECT.project_id,
        session_id=session.id,
        steps=(Step(uuid.uuid4(), 0, "Collect the sources"),),
    )
    item = world.items.add("RS-ihu5cyodam75")
    world.state.runs[run.id].item_id = item
    await world.runs.transition_step(calling, run.id, run.steps[0].id, "start")

    with memory_transactions():
        await TouchSessionHandler(world.sessions, world.clock).do_handle(TouchSession(calling, session.id))

    assert (session.branch, world.coordination.worked) == (None, [{item: LockCause.STEP}])


async def test_a_call_renews_through_its_claim_the_lock_of_an_item_whose_activity_it_paused() -> None:
    """Ana's Cowork session paused its activity on the item, runs no step and has no branch, so nothing it runs
    renews the lock; it still holds its claim on that activity, and each call renews the item's lock through it
    (cause claim), since the call hands coordination the session's activities with their items."""
    world = World()
    cowork = chat_principal()
    request = SessionStartRequest(host_kind="mcp:claude-ai", project_id=PROJECT.project_id)
    session = (await world.sessions.start(cowork, request)).session
    calling = dataclasses.replace(cowork, session_id=session.id)
    item = world.items.add("RS-ihu5cyodam75")
    activity = await world.runs.start_activity(calling, item="RS-ihu5cyodam75", title="Collect sources")
    await world.runs.transition_activity(calling, activity.id, "pause")
    claims = Claims()
    await claims.service.lock_item(calling, item_id=item, project_id=PROJECT.project_id, branch=None)
    await claims.service.request(calling, ClaimSpec(kind=ResourceKind.ACTIVITY, activity_id=activity.id))
    claims.clock.advance(hours=1)
    world.coordination.renew_locks_of_session = CoordinationApi(  # the real rule behind the call
        claims.service, claims.store, claims.clock
    ).renew_locks_of_session

    with memory_transactions():
        await TouchSessionHandler(world.sessions, world.clock).do_handle(TouchSession(calling, session.id))

    assert [payload["lock_cause"] for payload in renewed(claims)] == [LockCause.CLAIM.value]
