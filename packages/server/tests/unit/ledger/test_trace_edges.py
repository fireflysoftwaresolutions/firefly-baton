"""The trace edges of other contexts' facts (ADR 0012): the ledger reads the entries execution, handoffs and runs
journal (a session started, an activity started or ended, a handoff proposed or accepted, a decision opened) and
writes one edge per fact in that entry's transaction, so a walk from a work item, a person or a device reaches the
work that came through an activity. The work here is a market study: Ana's research agent drafts the survey
section on her laptop."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Collection, Mapping
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.journal.domain.entries import ChainHead, Entry, seal
from baton_server.ledger.application.edges import FactEdges
from baton_server.ledger.application.ports import WalkQuery
from baton_server.ledger.domain.refs import Direction, NodeRef, Relation
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.events import EntryDraft
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import ProjectRole
from baton_server.work.application.api import ItemDirectory
from baton_server.work.domain.items import Actor, WorkItem
from packages.server.tests.unit.ledger.fakes import MemoryGraph
from packages.server.tests.unit.work.fakes import MemoryItems, MemoryPlans

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-bbbbbbbbbbbb")
FIELD_PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-cccccccccccc")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")
AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e170000001")
OTHER_AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e170000002")
DEVICE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-de0100000001")
SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-5e5510000001")
BENS_SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-5e5510000002")
CONSOLE_SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-5e5510000003")
SERVICE_ACCOUNT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-5a0000000001")
ACTIVITY = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-ac7100000001")
HANDOFF = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-40ff00000001")
CLAIM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-c1a100000001")
FIELD_CLAIM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-c1a100000002")
ORG_CLAIM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-c1a100000003")
RUN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-2a0000000001")
FIELD_RUN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-2a0000000002")
DECISION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-dec000000001")
ITEM = uuid.UUID(int=99)
HUMAN_ID = "RS-ihu5cyodam75"
FIELD_ITEM = uuid.UUID(int=98)
FIELD_HUMAN_ID = "RS-ihu5cyodam76"
AT = dt.datetime(2026, 12, 22, 9, 30, tzinfo=dt.UTC)


def ref(prefix: str, value: uuid.UUID) -> str:
    return encode(prefix, value)


SESSION_NODE = f"session:{ref('ses', SESSION)}"
AGENT_NODE = f"agent:{ref('agt', AGENT)}"
ACTIVITY_NODE = f"activity:{ref('act', ACTIVITY)}"
HANDOFF_NODE = f"handoff:{ref('hof', HANDOFF)}"
ITEM_NODE = f"item:{HUMAN_ID}"
FIELD_ITEM_NODE = f"item:{FIELD_HUMAN_ID}"


class ActivityAgents:
    """The agent of each activity's session, as execution names it."""

    def __init__(self, agents: Mapping[uuid.UUID, uuid.UUID]) -> None:
        self.agents = dict(agents)
        self.asked: list[set[uuid.UUID]] = []

    async def activity_agents(
        self, org_id: uuid.UUID, activity_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, uuid.UUID]:
        self.asked.append(set(activity_ids))
        return {a: self.agents[a] for a in activity_ids if a in self.agents}


class CarriedProjects:
    """The project of each claim, run and session, as coordination and execution know them; unknown ones are
    absent. Counts the reads of each kind, so a test sees one read per batch."""

    def __init__(
        self,
        claims: Mapping[uuid.UUID, uuid.UUID | None],
        runs: Mapping[uuid.UUID, uuid.UUID | None],
        sessions: Mapping[uuid.UUID, uuid.UUID | None],
    ) -> None:
        self.claims = dict(claims)
        self.runs = dict(runs)
        self.sessions = dict(sessions)
        self.run_reads: list[set[uuid.UUID]] = []
        self.session_reads: list[set[uuid.UUID]] = []

    async def claim_projects(
        self, org_id: uuid.UUID, claim_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, uuid.UUID | None]:
        return {c: self.claims[c] for c in claim_ids if c in self.claims}

    async def run_projects(
        self, org_id: uuid.UUID, run_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, uuid.UUID | None]:
        self.run_reads.append(set(run_ids))
        return {r: self.runs[r] for r in run_ids if r in self.runs}

    async def session_projects(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, uuid.UUID | None]:
        self.session_reads.append(set(session_ids))
        return {s: self.sessions[s] for s in session_ids if s in self.sessions}


def entry(
    type_: str,
    subject: str,
    subject_id: uuid.UUID,
    payload: dict[str, Any],
    attribution: Attribution,
    *,
    project: uuid.UUID | None = PROJECT,
    entry_id: uuid.UUID | None = None,
) -> Entry:
    return seal(
        head=ChainHead(uuid.UUID(int=5), 0, "0" * 64),
        org_id=ORG,
        entry_id=entry_id or uuid.uuid4(),
        event=EntryDraft(type_, subject, subject_id, payload),
        recorded_at=AT,
        project_id=project,
        attribution=attribution,
        text_ids=[],
    )


def anas_agent(**changes: Any) -> Attribution:
    """Ana's research agent in its session on her laptop, as a session token attributes its calls."""
    fields: dict[str, Any] = {
        "org_id": ORG,
        "trust": TrustLevel.DEVICE_HOOK,
        "member_id": ANA,
        "agent_id": AGENT,
        "device_id": DEVICE,
        "session_id": SESSION,
    }
    fields.update(changes)
    return Attribution(**fields)


def session_started(attribution: Attribution | None = None, *, project: uuid.UUID | None = PROJECT) -> Entry:
    payload = {"host_kind": "claude-code", "host_detected": "declared", "liveness": "heartbeat", "hooks_state": "on"}
    return entry("session.started", "session", SESSION, payload, attribution or anas_agent(), project=project)


def activity(type_: str = "activity.started", attribution: Attribution | None = None, item: uuid.UUID = ITEM) -> Entry:
    payload = {"item": item, "step": None, "state": "running", "outcome": None, "active_ms": 0}
    return entry(type_, "activity", ACTIVITY, payload, attribution or anas_agent())


class World:
    def __init__(self, agents: Mapping[uuid.UUID, uuid.UUID] | None = None) -> None:
        self.graph = MemoryGraph()
        self.items = MemoryItems()
        item, _ = WorkItem.create(
            id=ITEM,
            org_id=ORG,
            human_id=HUMAN_ID,
            type="research",
            project_id=PROJECT,
            initiative_id=None,
            title="Survey the heat pump installers",
            actor=Actor(ANA, ProjectRole.MAINTAINER),
            now=AT,
        )
        self.items.rows[item.id] = item
        field_item, _ = WorkItem.create(
            id=FIELD_ITEM,
            org_id=ORG,
            human_id=FIELD_HUMAN_ID,
            type="research",
            project_id=FIELD_PROJECT,
            initiative_id=None,
            title="Field the survey in France",
            actor=Actor(ANA, ProjectRole.MAINTAINER),
            now=AT,
        )
        self.items.rows[field_item.id] = field_item
        self.agents = ActivityAgents(agents or {})
        self.carried = CarriedProjects(
            {CLAIM: PROJECT, FIELD_CLAIM: FIELD_PROJECT, ORG_CLAIM: None},
            {RUN: PROJECT, FIELD_RUN: FIELD_PROJECT},
            {SESSION: PROJECT, BENS_SESSION: FIELD_PROJECT, CONSOLE_SESSION: None},
        )
        self.edges = FactEdges(self.graph, ItemDirectory(self.items, MemoryPlans()), self.carried, self.agents)

    def links(self) -> set[tuple[str, str, str]]:
        return {(str(e.from_ref), e.relation.value, str(e.to_ref)) for e in self.graph.edges}

    def edge(self, from_ref: str, relation: Relation, to_ref: str) -> Any:
        return next(
            e for e in self.graph.edges if (str(e.from_ref), e.relation, str(e.to_ref)) == (from_ref, relation, to_ref)
        )


# -- sessions ----------------------------------------------------------------------------------------------------


async def test_a_started_session_is_associated_with_its_agent_ran_on_its_device_and_its_agent_acts_for_its_person() -> (
    None
):
    world = World()
    started = session_started()
    await world.edges.observe([started])
    assert world.links() == {
        (SESSION_NODE, "wasAssociatedWith", AGENT_NODE),
        (SESSION_NODE, "baton:ranOn", f"device:{ref('dev', DEVICE)}"),
        (AGENT_NODE, "actedOnBehalfOf", f"member:{ref('mbr', ANA)}"),
    }
    on_device = world.edge(SESSION_NODE, Relation.RAN_ON, f"device:{ref('dev', DEVICE)}")
    assert (on_device.entry_id, on_device.created_at, on_device.project_id) == (started.id, AT, PROJECT)
    # Who an agent acts for is not a fact of one project: a reader of any project the agent works in follows it.
    assert world.edge(AGENT_NODE, Relation.ACTED_ON_BEHALF_OF, f"member:{ref('mbr', ANA)}").project_id is None


async def test_a_service_accounts_session_for_a_person_names_the_service_account_and_the_agent_acting_for_them() -> (
    None
):
    world = World()
    robot = Attribution(
        org_id=ORG,
        trust=TrustLevel.SERVICE,
        agent_id=AGENT,
        session_id=SESSION,
        service_account_id=SERVICE_ACCOUNT,
        on_behalf_of=BEN,
    )
    await world.edges.observe([session_started(robot)])
    assert world.links() == {
        (SESSION_NODE, "wasAssociatedWith", AGENT_NODE),
        (AGENT_NODE, "actedOnBehalfOf", f"member:{ref('mbr', BEN)}"),
        (f"service_account:{ref('sva', SERVICE_ACCOUNT)}", "actedOnBehalfOf", f"member:{ref('mbr', BEN)}"),
    }


async def test_a_console_session_without_a_device_records_no_device_edge() -> None:
    world = World()
    await world.edges.observe([session_started(anas_agent(device_id=None), project=None)])
    assert (SESSION_NODE, "wasAssociatedWith", AGENT_NODE) in world.links()
    assert not any(relation == "baton:ranOn" for _, relation, _ in world.links())
    assert world.edge(SESSION_NODE, Relation.WAS_ASSOCIATED_WITH, AGENT_NODE).project_id is None


# -- activities --------------------------------------------------------------------------------------------------


async def test_a_started_activity_used_its_item_and_was_associated_with_its_sessions_agent_for_that_item() -> None:
    world = World()
    await world.edges.observe([activity()])
    assert world.links() == {(ACTIVITY_NODE, "used", ITEM_NODE), (ACTIVITY_NODE, "wasAssociatedWith", AGENT_NODE)}
    assert world.edge(ACTIVITY_NODE, Relation.WAS_ASSOCIATED_WITH, AGENT_NODE).plan_ref == ITEM_NODE
    assert world.edge(ACTIVITY_NODE, Relation.USED, ITEM_NODE).project_id == PROJECT


async def test_an_activity_on_another_projects_item_files_its_edges_under_the_items_project() -> None:
    world = World()
    # The session works in the study's project; the item it works on belongs to the field project.
    await world.edges.observe([activity(item=FIELD_ITEM)])
    assert world.edge(ACTIVITY_NODE, Relation.USED, FIELD_ITEM_NODE).project_id == FIELD_PROJECT
    association = world.edge(ACTIVITY_NODE, Relation.WAS_ASSOCIATED_WITH, AGENT_NODE)
    assert (association.plan_ref, association.project_id) == (FIELD_ITEM_NODE, FIELD_PROJECT)


async def test_an_activity_started_with_a_device_token_is_associated_with_its_sessions_agent() -> None:
    world = World(agents={ACTIVITY: OTHER_AGENT})
    await world.edges.observe([activity(attribution=anas_agent(agent_id=None, session_id=None))])
    assert world.links() == {
        (ACTIVITY_NODE, "used", ITEM_NODE),
        (ACTIVITY_NODE, "wasAssociatedWith", f"agent:{ref('agt', OTHER_AGENT)}"),
    }


async def test_an_activity_whose_entry_names_its_agent_asks_execution_for_nothing() -> None:
    world = World(agents={ACTIVITY: OTHER_AGENT})
    await world.edges.observe([activity()])
    assert (ACTIVITY_NODE, "wasAssociatedWith", AGENT_NODE) in world.links()
    assert world.agents.asked == []


async def test_an_activity_whose_session_execution_cannot_find_still_used_its_item() -> None:
    world = World()
    await world.edges.observe([activity(attribution=anas_agent(agent_id=None, session_id=None))])
    assert world.links() == {(ACTIVITY_NODE, "used", ITEM_NODE)}


async def test_an_activity_on_an_item_the_ledger_cannot_find_writes_no_edge_to_it() -> None:
    world = World()
    await world.edges.observe([activity(item=uuid.UUID(int=12345))])
    assert world.links() == {(ACTIVITY_NODE, "wasAssociatedWith", AGENT_NODE)}


# -- handoffs ----------------------------------------------------------------------------------------------------


async def test_a_proposed_handoff_carries_its_claims_items_and_runs() -> None:
    world = World()
    payload = {
        "receiver_kind": "member",
        "receiver": BEN,
        "claims": [CLAIM],
        "items": [ITEM],
        "runs": [RUN],
        "expires_at": AT,
    }
    await world.edges.observe([entry("handoff.proposed", "handoff", HANDOFF, payload, anas_agent())])
    assert world.links() == {
        (HANDOFF_NODE, "baton:carries", f"claim:{ref('clm', CLAIM)}"),
        (HANDOFF_NODE, "baton:carries", ITEM_NODE),
        (HANDOFF_NODE, "baton:carries", f"run:{ref('run', RUN)}"),
    }


async def test_a_member_handoff_across_projects_files_each_carried_edge_under_the_project_of_the_work_it_carries() -> (
    None
):
    """AC-424 (in part: walks by Lea and Tom): A trace edge across projects belongs to the project of the work it
    points to."""
    world = World()
    payload = {
        "claims": [CLAIM, FIELD_CLAIM, ORG_CLAIM, uuid.UUID(int=4242)],
        "items": [ITEM, FIELD_ITEM],
        "runs": [RUN, FIELD_RUN, uuid.UUID(int=4343)],
    }
    # A member's handoff on removal spans projects, so its entry has none (handoffs journal it on the organization).
    proposed = entry("handoff.proposed", "handoff", HANDOFF, payload, anas_agent(), project=None)
    await world.edges.observe([proposed])
    carried = {str(e.to_ref): e.project_id for e in world.graph.edges}
    assert carried == {
        f"claim:{ref('clm', CLAIM)}": PROJECT,
        f"claim:{ref('clm', FIELD_CLAIM)}": FIELD_PROJECT,
        f"claim:{ref('clm', ORG_CLAIM)}": None,
        ITEM_NODE: PROJECT,
        FIELD_ITEM_NODE: FIELD_PROJECT,
        f"run:{ref('run', RUN)}": PROJECT,
        f"run:{ref('run', FIELD_RUN)}": FIELD_PROJECT,
    }  # the claim and the run nobody knows get no edge


async def test_the_session_that_accepted_a_handoff_was_informed_by_it() -> None:
    world = World()
    # The caller accepts from one session and moves the claims to another: the claims' session was informed.
    bens = anas_agent(member_id=BEN, session_id=SESSION, agent_id=None)
    accepted = entry(
        "handoff.accepted", "handoff", HANDOFF, {"by": BEN, "session": BENS_SESSION, "new_claims": []}, bens
    )
    await world.edges.observe([accepted])
    assert world.links() == {(f"session:{ref('ses', BENS_SESSION)}", "wasInformedBy", HANDOFF_NODE)}


async def test_a_handoff_accepted_with_every_claim_parked_informs_the_accepting_callers_session() -> None:
    world = World()
    bens = anas_agent(member_id=BEN, session_id=BENS_SESSION)
    accepted = entry("handoff.accepted", "handoff", HANDOFF, {"by": BEN, "session": None, "new_claims": []}, bens)
    await world.edges.observe([accepted])
    assert world.links() == {(f"session:{ref('ses', BENS_SESSION)}", "wasInformedBy", HANDOFF_NODE)}


async def test_a_handoff_of_no_project_files_each_informed_session_under_its_own_project_in_one_read() -> None:
    world = World()
    # Member handoffs across projects, journaled on the organization, accepted from sessions of two projects and
    # from a console session of none; the session nobody knows gets no edge. A handoff of one project files its
    # edge under that project and reads no session.
    of_project = uuid.UUID(int=4646)
    accepted = [
        entry(
            "handoff.accepted",
            "handoff",
            uuid.UUID(int=7004),
            {"by": BEN, "session": of_project, "new_claims": []},
            anas_agent(member_id=BEN, session_id=None, agent_id=None),
            project=PROJECT,
        ),
        *(
            entry(
                "handoff.accepted",
                "handoff",
                handoff,
                {"by": BEN, "session": None, "new_claims": []},
                anas_agent(member_id=BEN, session_id=session, agent_id=None),
                project=None,
            )
            for handoff, session in (
                (HANDOFF, BENS_SESSION),
                (uuid.UUID(int=7001), SESSION),
                (uuid.UUID(int=7002), CONSOLE_SESSION),
                (uuid.UUID(int=7003), uuid.UUID(int=4444)),
            )
        ),
    ]
    await world.edges.observe(accepted)
    filed = {str(e.from_ref): e.project_id for e in world.graph.edges}
    assert filed == {
        f"session:{ref('ses', BENS_SESSION)}": FIELD_PROJECT,
        SESSION_NODE: PROJECT,
        f"session:{ref('ses', CONSOLE_SESSION)}": None,
        f"session:{ref('ses', of_project)}": PROJECT,
    }
    assert world.carried.session_reads == [{BENS_SESSION, SESSION, CONSOLE_SESSION, uuid.UUID(int=4444)}]


# -- decisions ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("run", "project", "decided"),
    [
        (RUN, PROJECT, f"run:{ref('run', RUN)}"),
        (None, PROJECT, f"project:{ref('prj', PROJECT)}"),
        (None, None, None),
    ],
)
async def test_an_opened_decision_decides_its_run_or_else_its_project(
    run: uuid.UUID | None, project: uuid.UUID | None, decided: str | None
) -> None:
    world = World()
    payload = {"run": run, "options": 2, "recommended": "A", "mode": "auto", "addressee": None}
    opened = entry("decision.opened", "decision", DECISION, payload, anas_agent(), project=project)
    taken = entry(
        "decision.taken",
        "decision",
        DECISION,
        {"chosen": "A", "automatic": True, "by": None},
        anas_agent(),
        project=project,
    )
    await world.edges.observe([opened, taken])
    expected = {(f"decision:{ref('dec', DECISION)}", "baton:decides", decided)} if decided else set()
    assert world.links() == expected


async def test_a_decision_on_a_run_files_its_edge_under_the_runs_project_whatever_its_entry_names() -> None:
    world = World()
    payload = {"run": FIELD_RUN, "options": 2, "recommended": "A", "mode": "auto", "addressee": None}
    # Asked from Ana's session in the first project, about a run of the field study, in the batch of a second
    # decision on the same run: one read of the runs.
    opened = [
        entry("decision.opened", "decision", decision, payload, anas_agent(), project=PROJECT)
        for decision in (DECISION, uuid.UUID(int=7101))
    ]
    unknown = entry(
        "decision.opened", "decision", uuid.UUID(int=7102), {**payload, "run": uuid.UUID(int=4545)}, anas_agent()
    )
    await world.edges.observe([*opened, unknown])
    assert {(str(e.from_ref), str(e.to_ref), e.project_id) for e in world.graph.edges} == {
        (f"decision:{ref('dec', DECISION)}", f"run:{ref('run', FIELD_RUN)}", FIELD_PROJECT),
        (f"decision:{ref('dec', uuid.UUID(int=7101))}", f"run:{ref('run', FIELD_RUN)}", FIELD_PROJECT),
    }  # the run nobody knows gets no edge
    assert world.carried.run_reads == [{FIELD_RUN, uuid.UUID(int=4545)}]


# -- idempotency and other entries --------------------------------------------------------------------------------


async def test_a_fact_delivered_twice_and_an_activitys_end_write_each_edge_once() -> None:
    world = World()
    started, ended = session_started(), activity("activity.ended")
    await world.edges.observe([started, activity()])
    first = list(world.graph.edges)
    await world.edges.observe([started, ended])
    assert world.graph.edges == first
    assert len(first) == 5


async def test_an_ended_activity_whose_start_the_ledger_never_saw_gets_its_edges() -> None:
    world = World()
    await world.edges.observe([activity("activity.ended")])
    assert world.links() == {(ACTIVITY_NODE, "used", ITEM_NODE), (ACTIVITY_NODE, "wasAssociatedWith", AGENT_NODE)}


async def test_entries_of_other_facts_write_no_edge() -> None:
    world = World()
    paused = activity("activity.paused")
    ended_session = entry("session.ended", "session", SESSION, {"reason": "user"}, anas_agent())
    await world.edges.observe([paused, ended_session])
    assert world.graph.edges == []


async def test_a_reader_of_another_project_reaches_the_agents_person_but_none_of_the_work_in_this_project() -> None:
    world = World()
    await world.edges.observe([session_started(), activity()])
    elsewhere = frozenset({uuid.UUID(int=7)})
    query = WalkQuery((NodeRef.parse(f"member:{ref('mbr', ANA)}"),), Direction.BOTH, 5, visible_projects=elsewhere)
    walked = await world.graph.walk(ORG, query, PageRequest.of(50, None))
    assert {(str(s.edge.from_ref), s.edge.relation.value, str(s.edge.to_ref)) for s in walked.items} == {
        (AGENT_NODE, "actedOnBehalfOf", f"member:{ref('mbr', ANA)}")
    }


async def test_a_fact_whose_node_cannot_be_named_loses_only_its_own_edges_and_never_fails_the_write_it_observes() -> (
    None
):
    world = World()
    world.items.rows[ITEM].human_id = "not an item id"  # a row the ledger cannot name as a node
    proposed = entry(
        "handoff.proposed", "handoff", HANDOFF, {"claims": [CLAIM], "items": [ITEM], "runs": []}, anas_agent()
    )
    await world.edges.observe([activity(), proposed, session_started()])
    assert world.links() == {
        (ACTIVITY_NODE, "wasAssociatedWith", AGENT_NODE),
        (HANDOFF_NODE, "baton:carries", f"claim:{ref('clm', CLAIM)}"),
        (SESSION_NODE, "wasAssociatedWith", AGENT_NODE),
        (SESSION_NODE, "baton:ranOn", f"device:{ref('dev', DEVICE)}"),
        (AGENT_NODE, "actedOnBehalfOf", f"member:{ref('mbr', ANA)}"),
    }


async def test_an_entry_whose_subject_is_not_an_id_writes_nothing_and_the_others_are_written() -> None:
    world = World()
    odd = dataclasses.replace(session_started(), subject_id="session-of-a-replay")
    await world.edges.observe([odd, activity()])
    assert world.links() == {(ACTIVITY_NODE, "used", ITEM_NODE), (ACTIVITY_NODE, "wasAssociatedWith", AGENT_NODE)}
