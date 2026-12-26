"""The ledger's bindings: the shared ``References`` over identity's references and execution's sessions and lanes
(one batch read per kind, agent and device filled from a kept session), and the ledger's ports over ``ExecutionApi``
and ``IdentityApi``."""

import datetime as dt
import uuid
from collections.abc import Collection
from types import SimpleNamespace
from typing import Any, cast

from pyfly.container import Provider

from baton_protocol.ids import encode
from baton_server.coordination.application.api import CoordinationApi
from baton_server.execution.application.api import ExecutionApi, NodeView, OwnSession, PlannedWork, SessionRefFacts
from baton_server.identity.application.api import IdentityApi
from baton_server.identity.application.references import References as People
from baton_server.identity.domain.devices import Agent, Device, DeviceKind
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus
from baton_server.ledger.application.bindings import (
    CarriedWorkProjects,
    ExecutionActivityAgents,
    ExecutionGateway,
    ExecutionNodeFacts,
    IdentityDirectory,
    ReferenceBodies,
)
from baton_server.ledger.domain.refs import NodeRef, NodeType
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Surface

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e170000001")
LAPTOP = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-de7100000001")
SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-5e5510000001")
LANE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a4e00000001")
STEP = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-57e900000001")
ACTIVITY = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-ac7100000001")
RUN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-2a0000000001")
CLAIM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-c1a100000001")
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-bbbbbbbbbbbb")
AT = dt.datetime(2026, 12, 21, 17, 0, tzinfo=dt.UTC)
SESSION_REF = {"id": encode("ses", SESSION), "host_kind": "claude-code", "started_at": "2026-12-21T16:00:00.000000Z"}


class Identity:
    """``IdentityApi``'s reads over fixed people; records each batch it was asked for."""

    def __init__(self) -> None:
        self.asked: list[dict[str, set[uuid.UUID]]] = []
        self.people = People(
            members={ANA: Member(ORG, ANA, MemberKind.PERSON, MemberStatus.ACTIVE, OrgRole.MEMBER, "Ana", AT)},
            agents={AGENT: Agent(ORG, AGENT, "claude-code", "main", AT, member_id=ANA)},
            devices={LAPTOP: Device(ORG, LAPTOP, DeviceKind.LOCAL, "ana-mbp", AT, member_id=ANA, platform="macos")},
        )

    async def references(self, org_id: uuid.UUID, **kinds: Collection[uuid.UUID]) -> People:
        self.asked.append({kind: set(ids) for kind, ids in kinds.items()})
        return self.people

    async def active_member_count(self, org_id: uuid.UUID) -> int:
        return 1

    async def organization(self, org_id: uuid.UUID) -> SimpleNamespace:
        return SimpleNamespace(time_zone="Europe/Madrid")

    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID) -> list[uuid.UUID]:
        return [ANA]

    async def agent_members(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
        return {agent: ANA for agent in agent_ids if agent == AGENT}


class Execution:
    def __init__(self) -> None:
        self.session_reads = 0
        self.run_reads: list[set[uuid.UUID]] = []
        self.session_project_reads: list[set[uuid.UUID]] = []

    async def run_projects(self, org_id: uuid.UUID, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID | None]:
        self.run_reads.append(set(ids))
        return {RUN: PROJECT} if RUN in ids else {}

    async def session_projects(
        self, org_id: uuid.UUID, ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, uuid.UUID | None]:
        self.session_project_reads.append(set(ids))
        return {SESSION: PROJECT} if SESSION in ids else {}

    async def session_refs(self, org_id: uuid.UUID, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, SessionRefFacts]:
        self.session_reads += 1
        return {SESSION: SessionRefFacts(SESSION_REF, ANA, AGENT, LAPTOP)} if SESSION in ids else {}

    async def activity_sessions(
        self, org_id: uuid.UUID, ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, SessionRefFacts]:
        self.session_reads += 1
        return {ACTIVITY: SessionRefFacts(SESSION_REF, ANA, AGENT, LAPTOP)} if ACTIVITY in ids else {}

    async def lane_refs(self, org_id: uuid.UUID, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
        return {LANE: {"id": encode("lan", LANE), "label": "backend"}} if LANE in ids else {}

    async def own_session(self, principal: Principal, session_id: uuid.UUID) -> OwnSession | None:
        return OwnSession(SESSION, ANA, AGENT, LAPTOP, None) if session_id == SESSION else None

    async def planned(self, principal: Principal, **_: object) -> list[PlannedWork]:
        return [
            PlannedWork(
                "step", STEP, 30, "backend", frozenset({STEP}), calibrates=False, closed_at=AT, project_id=PROJECT
            )
        ]

    async def describe(self, principal: Principal, kind: str, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, NodeView]:
        if kind != "session" or SESSION not in ids:
            return {}
        return {SESSION: NodeView("claude-code session", "ended", None, ANA, AGENT, AT, AT)}


class Fixed[T]:
    """A ``Provider`` of one ready object."""

    def __init__(self, value: T) -> None:
        self._value = value

    def get(self) -> T:
        return self._value


def provided[T](value: T) -> Provider[T]:
    """pyfly's ``Provider`` of one ready object, as the bindings receive it."""
    return cast("Provider[T]", Fixed(value))


def caller() -> Principal:
    return Principal(
        ORG,
        PrincipalKind.MEMBER,
        ALL_SCOPES,
        TrustLevel.DEVICE_CLI,
        Surface.LOCAL,
        member_id=ANA,
        org_role=OrgRole.MEMBER,
    )


def bindings() -> tuple[Identity, Execution]:
    return Identity(), Execution()


async def test_an_attribution_that_kept_only_its_session_names_the_sessions_agent_and_device() -> None:
    identity, execution = bindings()
    references = ReferenceBodies(cast("IdentityApi", identity), provided(cast("ExecutionApi", execution)))
    kept = Attribution(ORG, TrustLevel.DEVICE_HOOK, member_id=ANA, session_id=SESSION, lane_id=LANE)
    book = await references.book(ORG, attributions=[kept])
    body = book.attribution(kept, AT)
    assert {key: body["agent"][key] for key in ("id", "host_kind", "label", "service_account")} == {
        "id": encode("agt", AGENT),
        "host_kind": "claude-code",
        "label": "main",
        "service_account": None,
    }
    assert body["agent"]["member"]["id"] == encode("mbr", ANA)  # the agent's person, named with it (R46.5)
    assert body["device"] == {"id": encode("dev", LAPTOP), "name": "ana-mbp", "kind": "local", "platform": "macos"}
    assert (body["session"], body["lane"]["label"], body["trust"]) == (SESSION_REF, "backend", "device_hook")
    assert identity.asked == [{"members": {ANA}, "agents": {AGENT}, "devices": {LAPTOP}, "service_accounts": set()}]


async def test_a_console_write_names_the_console_and_a_page_reads_each_kind_once() -> None:
    identity, execution = bindings()
    references = ReferenceBodies(cast("IdentityApi", identity), provided(cast("ExecutionApi", execution)))
    console = Attribution(ORG, TrustLevel.CONSOLE, member_id=ANA, device_label=DeviceLabel.WEB_CONSOLE)
    book = await references.book(ORG, attributions=[console, console], members=[ANA])
    body = book.attribution(console, AT)
    assert body["device"] == {"id": None, "name": "Web console", "kind": "web_console", "platform": None}
    assert (body["session"], body["agent"], body["trust"]) == (None, None, "console")
    assert (len(identity.asked), execution.session_reads) == (1, 1)
    assert book.member(ANA) == {"id": encode("mbr", ANA), "display_name": "Ana", "former": False}


async def test_the_execution_gateway_maps_executions_reads_onto_the_ledgers_ports() -> None:
    _, execution = bindings()
    gateway = ExecutionGateway(provided(cast("ExecutionApi", execution)))
    produced = await gateway.session(caller(), SESSION)
    assert produced is not None
    assert (produced.member_id, produced.agent_id, produced.device_id) == (ANA, AGENT, LAPTOP)
    assert await gateway.session(caller(), uuid.uuid4()) is None
    (planned,) = await gateway.planned(caller(), project_ids=[], run_id=None, kind_of_work=None, start=AT, end=AT)
    assert (planned.ref, planned.estimate_minutes, planned.step_ids, planned.calibrates) == (
        NodeRef.of(NodeType.STEP, STEP),
        30,
        frozenset({STEP}),
        False,
    )
    assert (planned.closed_at, planned.project_id) == (AT, PROJECT)  # the month it counts in, and its project


async def test_each_activity_is_answered_with_its_sessions_agent_and_no_ids_read_nothing() -> None:
    _, execution = bindings()
    agents = ExecutionActivityAgents(provided(cast("ExecutionApi", execution)))
    assert await agents.activity_agents(ORG, [ACTIVITY, uuid.uuid4()]) == {ACTIVITY: AGENT}
    assert await agents.activity_agents(ORG, []) == {}
    assert execution.session_reads == 1


class Coordination:
    def __init__(self) -> None:
        self.claim_reads: list[set[uuid.UUID]] = []

    async def claim_project_ids(
        self, org_id: uuid.UUID, ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, uuid.UUID | None]:
        self.claim_reads.append(set(ids))
        return {CLAIM: None} if CLAIM in ids else {}


async def test_carried_claims_runs_and_sessions_are_placed_by_coordination_and_execution_and_no_ids_read_nothing() -> (
    None
):
    _, execution = bindings()
    coordination = Coordination()
    carried = CarriedWorkProjects(
        provided(cast("CoordinationApi", coordination)), provided(cast("ExecutionApi", execution))
    )
    unknown = uuid.uuid4()
    assert await carried.claim_projects(ORG, [CLAIM, unknown]) == {CLAIM: None}
    assert await carried.run_projects(ORG, [RUN, unknown]) == {RUN: PROJECT}
    assert await carried.claim_projects(ORG, []) == {}
    assert await carried.session_projects(ORG, [SESSION, unknown]) == {SESSION: PROJECT}
    assert await carried.run_projects(ORG, []) == {}
    assert await carried.session_projects(ORG, []) == {}
    assert (coordination.claim_reads, execution.run_reads) == ([{CLAIM, unknown}], [{RUN, unknown}])
    assert execution.session_project_reads == [{SESSION, unknown}]


async def test_nodes_are_described_by_execution_and_identity_and_unknown_ones_are_absent() -> None:
    identity, execution = bindings()
    nodes = ExecutionNodeFacts(cast("IdentityApi", identity), provided(cast("ExecutionApi", execution)))
    session, agent = NodeRef.of(NodeType.SESSION, SESSION), NodeRef.of(NodeType.AGENT, AGENT)
    unknown = NodeRef.of(NodeType.SESSION, uuid.uuid4())
    facts = await nodes.describe(caller(), [session, agent, unknown, NodeRef(NodeType.SESSION, "ses_bad")])
    assert set(facts) == {session, agent}
    assert (facts[session].label, facts[session].member_id, facts[session].ended_at) == ("claude-code session", ANA, AT)
    assert facts[agent].label == "main"


async def test_the_directory_counts_members_and_finds_an_agents_member() -> None:
    identity, _ = bindings()
    directory = IdentityDirectory(cast("IdentityApi", identity))
    assert await directory.active_members(ORG) == 1
    assert await directory.agent_member(ORG, AGENT) == ANA
    assert await directory.agent_member(ORG, uuid.uuid4()) is None
    assert await directory.time_zone(ORG) == "Europe/Madrid"  # the accounting months follow it
