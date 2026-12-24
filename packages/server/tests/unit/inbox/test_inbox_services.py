"""Inbox use cases: requests to members, teams and agents; one inbox; team assignments; mentions; expiry."""

import dataclasses
import datetime as dt
import uuid
from typing import cast

import pytest
from pyfly.container import Provider

from baton_protocol.ids import encode
from baton_server.identity.domain.events import ConnectorTokenExpiring, DeviceRegistered
from baton_server.inbox.application.api import InboxApi
from baton_server.inbox.application.bodies import InboxBodies
from baton_server.inbox.application.ports import StepApprovalFacts
from baton_server.inbox.application.services import InboxDeps, InboxService
from baton_server.inbox.application.step_approvals import StepApprovalService
from baton_server.inbox.application.takes import TakeRequests
from baton_server.inbox.domain.events import TakeAccepted, TeamAssignmentTaken
from baton_server.inbox.domain.inbox import InboxKind
from baton_server.inbox.domain.requests import RequestState
from baton_server.journal.application.api import Entry
from baton_server.ledger.domain.events import ResultRejected
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.portfolio.application.services import PortfolioDeps, PortfolioService, ProjectRegistration
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.confirmations import confirmed
from baton_server.shared.kernel.errors import NotFound, PersonRequired, ValidationFailed
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Surface
from packages.server.tests.unit.inbox.fakes import (
    Directory,
    MemoryInbox,
    MemoryMentions,
    MemoryRequestHistory,
    MemoryRequests,
    StepFacts,
    StepLedger,
)
from packages.server.tests.unit.portfolio.fakes import (
    FixedNoteFacts,
    MemoryBindings,
    MemoryDeliveryPolicies,
    MemoryGrants,
    MemoryInitiatives,
    MemoryNotes,
    MemoryPolicies,
    MemoryProjects,
    MemorySources,
    journal,
)
from packages.server.tests.web.support import FakeReferences


def given[T](value: T) -> Provider[T]:
    """pyfly's ``Provider`` of one ready object, as the services receive it."""

    class Ready:
        def get(self) -> T:
            return value

    return cast("Provider[T]", Ready())


ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
TEAM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000aa")
OTHER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000bb")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")
CARL = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000c0c0")
PROVIDER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1d0000000001")
BENS_AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e170000001")
BENS_DIRECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e170000002")
"""Ben's direct record: his console sign-in and his CLI in a terminal, which are Ben himself, never an agent."""


def principal(member: uuid.UUID, *, agent: uuid.UUID | None = None) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=ALL_SCOPES,
        trust=TrustLevel.DEVICE_CLI,
        surface=Surface.LOCAL,
        member_id=member,
        org_role=OrgRole.MEMBER,
        agent_id=agent,
        # The person's own CLI (a device token) unless an agent acts: the token kind channel_of reads.
        token_kind=SESSION_KIND if agent is not None else DEVICE_KIND,
        token_id=uuid.UUID(int=0xD0) if agent is None else None,
    )


SESSION_KIND = "session"  # the kind of token an agent's session holds, not a secret
DEVICE_KIND = "device"  # the kind of token the person's CLI holds, not a secret
OAUTH_KIND = "oauth"  # the kind of token the chat connector's grant holds, not a secret


def chat(member: uuid.UUID, *, agent: uuid.UUID) -> Principal:
    """The person's own chat through the chat connector's OAuth grant: the one caller a confirmed tool counts as the
    person for (C-BE-36)."""
    return dataclasses.replace(
        principal(member, agent=agent),
        trust=TrustLevel.MCP_CONNECTOR,
        surface=Surface.CLAUDE_CONNECTORS,
        token_kind=OAUTH_KIND,
    )


class Harness:
    def __init__(self) -> None:
        self.journal, self.memory, self.clock = journal()
        self.directory = Directory()
        for member, name in ((ANA, "Ana"), (BEN, "Ben"), (CARL, "Carl")):
            self.directory.person(member, name)
        self.directory.join(ANA, TEAM, "lead")
        self.directory.join(BEN, TEAM, "member")
        self.directory.join(CARL, OTHER, "lead")
        self.directory.teams = {TEAM: "payments", OTHER: "web"}
        self.directory.agent_people = {BENS_AGENT: BEN}
        sources = MemorySources()
        self.portfolio = PortfolioService(
            PortfolioDeps(
                projects=MemoryProjects(),
                sources=sources,
                bindings=MemoryBindings(sources),
                grants=MemoryGrants(),
                notes=MemoryNotes(),
                initiatives=MemoryInitiatives(),
                policies=MemoryPolicies(),
                delivery=MemoryDeliveryPolicies(),
                directory=self.directory,
                journal=self.journal,
                clock=self.clock,
                note_facts=FixedNoteFacts(),
            )
        )
        self.inbox = MemoryInbox()
        self.mentions = MemoryMentions()
        self.bus = FactBus()
        self.taken: list[TeamAssignmentTaken] = []

        async def remember(fact: TeamAssignmentTaken) -> None:
            self.taken.append(fact)

        self.bus.subscribe(TeamAssignmentTaken, remember)
        self.requests = MemoryRequests()
        self.history = MemoryRequestHistory(self.requests)
        deps = InboxDeps(
            requests=self.requests,
            inbox=self.inbox,
            mentions=self.mentions,
            directory=self.directory,
            portfolio=PortfolioApi(self.portfolio),
            journal=self.journal,
            clock=self.clock,
            bus=self.bus,
            history=self.history,
        )
        self.service = InboxService(deps)
        self.facts = StepFacts()
        self.ledger = StepLedger(deps.portfolio, self.facts)
        self.steps = StepApprovalService(deps, self.service, given(cast("StepApprovalFacts", self.facts)), self.ledger)
        self.takes = TakeRequests(deps, self.service)
        self.accepted: list[TakeAccepted] = []

        async def accepted(fact: TakeAccepted) -> None:
            self.accepted.append(fact)

        self.bus.subscribe(TakeAccepted, accepted)
        self.references = FakeReferences()
        for member, name in ((ANA, "Ana"), (BEN, "Ben"), (CARL, "Carl")):
            self.references.person(member, name)
        self.bodies = InboxBodies(self.references, self.directory, runs=self.facts)
        self.api = InboxApi(self.service, self.steps, self.takes, self.bodies)
        self.project = uuid.UUID(int=0)

    async def setup(self, visibility: str = "organization") -> None:
        view = await self.portfolio.register_project(
            principal(ANA),
            ProjectRegistration(key="acme/payments", name="Payments", team_id=TEAM, visibility=visibility),
        )
        self.project = view.project.id

    def entries(self, entry_type: str) -> list[Entry]:
        return [e for entries in self.memory.entries_by_chain.values() for e in entries if e.type == entry_type]


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    return built


async def test_a_question_reaches_the_addressees_inbox_due_by_the_policys_default(harness: Harness) -> None:
    view = await harness.service.create_request(
        principal(ANA), kind="question", to_member_id=BEN, project_id=harness.project, text="Which rounding mode?"
    )
    assert view.request.due_at == harness.clock.current + dt.timedelta(hours=24)
    (item,) = harness.inbox.of(BEN)
    assert (item.kind, item.ref_type, item.actions()) == (
        InboxKind.REQUEST,
        "request",
        ["open", "answer", "decline", "done"],
    )
    (sent,) = harness.entries("request.sent")
    assert harness.memory.chain_refs[sent.chain_id].owner_id == harness.project


async def test_answering_closes_the_addressees_copy_and_tells_the_sender(harness: Harness) -> None:
    view = await harness.service.create_request(principal(ANA), kind="question", to_member_id=BEN, text="Which?")
    await harness.service.answer_request(principal(BEN), view.request.id, text="Banker's rounding")
    assert [item.done for item in harness.inbox.of(BEN)] == [True]
    (notice,) = harness.inbox.of(ANA)
    assert notice.kind is InboxKind.NOTICE
    stored = await harness.service.request(principal(ANA), view.request.id)
    assert (stored.request.state, stored.request.answer_text and stored.request.answer_text.text) == (
        RequestState.ANSWERED,
        "Banker's rounding",
    )


async def test_a_team_request_fans_out_and_any_member_answers(harness: Harness) -> None:
    view = await harness.service.create_request(principal(CARL), kind="review", to_team_id=TEAM, text="Review?")
    assert sorted(item.member_id for item in harness.inbox.rows.values()) == [ANA, BEN]
    await harness.service.answer_request(principal(BEN), view.request.id, text="Done")
    assert all(item.done for item in harness.inbox.rows.values() if item.member_id in (ANA, BEN))


async def test_a_request_to_an_agent_lands_in_its_members_inbox_and_its_agent_answers(harness: Harness) -> None:
    view = await harness.service.create_request(principal(ANA), kind="question", to_agent_id=BENS_AGENT, text="Status?")
    assert [item.member_id for item in harness.inbox.rows.values()] == [BEN]
    page = await harness.service.list_requests(principal(BEN), direction="received", limit=None, cursor=None)
    assert [r.request.id for r in page.items] == [view.request.id]
    await harness.service.answer_request(principal(BEN, agent=BENS_AGENT), view.request.id, text="Green")


async def test_a_request_to_a_persons_direct_record_answers_422_and_stores_and_tells_nothing(harness: Harness) -> None:
    """Ben's reads skip his direct record (it is no agent of his), so a request to it would wait unread forever."""
    harness.directory.agent_people[BENS_DIRECT] = BEN
    harness.directory.direct_records.add(BENS_DIRECT)

    with pytest.raises(ValidationFailed) as refused:
        await harness.service.create_request(principal(ANA), kind="question", to_agent_id=BENS_DIRECT, text="Status?")

    assert refused.value.detail == "That is the person, not an agent: name the member."
    assert refused.value.extensions["errors"] == [{"pointer": "/to_agent", "message": "the person, not an agent"}]
    assert harness.requests.rows == {}
    assert harness.inbox.rows == {}
    assert harness.entries("request.sent") == []


async def test_an_approval_request_is_answered_only_by_its_person(harness: Harness) -> None:
    view = await harness.service.create_request(principal(ANA), kind="approval", to_member_id=BEN, text="Approve?")
    with pytest.raises(PersonRequired):
        await harness.service.answer_request(principal(BEN, agent=BENS_AGENT), view.request.id, text="ok")
    assert harness.inbox.of(BEN)[0].kind is InboxKind.APPROVAL


async def test_the_device_token_answers_an_approval_only_with_a_used_person_confirmation(harness: Harness) -> None:
    """The red team's device token answered an approval as the person, with no confirmation (ADR 0047)."""
    view = await harness.service.create_request(principal(ANA), kind="approval", to_member_id=BEN, text="Approve?")
    ben = dataclasses.replace(principal(BEN), confirmation_required=True)
    with pytest.raises(PersonRequired):
        await harness.service.answer_request(ben, view.request.id, text="approved")
    with pytest.raises(PersonRequired):
        await harness.service.decline_request(ben, view.request.id, reason="not now")
    with confirmed(ben):
        answered = await harness.service.answer_request(ben, view.request.id, text="approved")
    assert answered.request.state is RequestState.ANSWERED


async def test_a_request_about_an_invisible_project_is_refused() -> None:
    harness = Harness()
    await harness.setup(visibility="team")
    with pytest.raises(NotFound):
        await harness.service.create_request(
            principal(CARL), kind="question", to_member_id=BEN, project_id=harness.project, text="?"
        )


async def test_others_do_not_read_a_request(harness: Harness) -> None:
    view = await harness.service.create_request(principal(ANA), kind="question", to_member_id=BEN, text="?")
    with pytest.raises(NotFound):
        await harness.service.request(principal(CARL), view.request.id)


async def test_the_sweeper_expires_due_requests_and_tells_the_sender(harness: Harness) -> None:
    """AC-133: An unanswered request expires."""
    view = await harness.service.create_request(
        principal(ANA), kind="question", to_member_id=BEN, text="?", due_hours=1
    )
    assert await harness.service.expire_due(ORG) == 0
    harness.clock.advance(hours=1)
    assert await harness.service.expire_due(ORG) == 1
    assert (await harness.service.request(principal(ANA), view.request.id)).request.state is RequestState.EXPIRED
    assert harness.entries("request.expired")[0].attribution.trust is TrustLevel.SYSTEM
    (told,) = harness.inbox.of(ANA)  # the sender hears that nobody answered in time
    assert (told.kind, told.summary) == (InboxKind.NOTICE, "Your question request was not answered in time")


async def test_taking_a_team_assignment_closes_the_others_and_publishes_the_fact(harness: Harness) -> None:
    await harness.service.notify(
        ORG,
        member_ids=[ANA, BEN],
        kind="team_assignment",
        ref_type="item",
        ref_id="T-i1jk00abcdef",
        summary="assigned to your team",
        project_id=harness.project,
        group_key="item:x:team:y",
    )
    bens = harness.inbox.of(BEN)[0]
    view = await harness.service.take(principal(BEN), bens.id)
    assert view.item.taken_by_member_id == BEN
    assert harness.inbox.of(ANA)[0].done
    assert [(fact.ref_id, fact.member_id) for fact in harness.taken] == [("T-i1jk00abcdef", BEN)]


async def test_a_member_marks_only_their_own_items_done(harness: Harness) -> None:
    await harness.service.notify(
        ORG,
        member_ids=[BEN],
        kind="notice",
        ref_type="item",
        ref_id="T-i1jk00abcdef",
        summary="changed",
        project_id=None,
    )
    item = harness.inbox.of(BEN)[0]
    with pytest.raises(NotFound):
        await harness.service.mark_done(principal(ANA), item.id)
    await harness.service.mark_done(principal(BEN), item.id)
    assert harness.inbox.of(BEN)[0].done


async def test_the_inbox_leaves_out_items_of_projects_the_member_can_no_longer_see() -> None:
    harness = Harness()
    await harness.setup(visibility="team")
    await harness.service.notify(
        ORG,
        member_ids=[CARL],
        kind="notice",
        ref_type="item",
        ref_id="T-i1jk00abcdef",
        summary="changed",
        project_id=harness.project,
    )
    page = await harness.service.list_inbox(principal(CARL), limit=None, cursor=None)
    assert page.items == []


async def test_a_mention_notifies_the_member_and_every_member_of_a_team_once(harness: Harness) -> None:
    """AC-99 (in part: link and 1-second bound): A mention notifies."""
    source = uuid.uuid4()
    targets = await harness.service.mention(
        principal(CARL),
        source_type="comment",
        source_id=source,
        text="@ben and @payments, see this; @ben",
        project_id=harness.project,
        ref="item:T-i1jk00abcdef",
    )
    assert [(t.member_id, t.team_id) for t in targets] == [(BEN, None), (None, TEAM)]
    assert sorted(item.member_id for item in harness.inbox.rows.values()) == [ANA, BEN]
    await harness.service.mention(
        principal(CARL),
        source_type="comment",
        source_id=source,
        text="@ben edited",
        project_id=harness.project,
        ref="item:T-i1jk00abcdef",
    )
    assert len(harness.inbox.of(BEN)) == 1
    assert harness.mentions.rows[("comment", source)] == [targets[0]]


async def test_a_mention_of_someone_who_cannot_see_the_project_notifies_nobody() -> None:
    harness = Harness()
    await harness.setup(visibility="team")
    await harness.service.mention(
        principal(BEN),
        source_type="comment",
        source_id=uuid.uuid4(),
        text="@carl look",
        project_id=harness.project,
        ref="item:T-i1jk00abcdef",
    )
    assert harness.inbox.of(CARL) == []


async def test_the_author_is_not_notified_of_their_own_mention(harness: Harness) -> None:
    await harness.service.mention(
        principal(BEN),
        source_type="comment",
        source_id=uuid.uuid4(),
        text="@ben note",
        project_id=harness.project,
        ref="item:T-i1jk00abcdef",
    )
    assert harness.inbox.of(BEN) == []


async def test_a_rejected_result_lands_in_its_producers_inbox(harness: Harness) -> None:
    result_id = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-7e5017000001")
    await harness.api.on_result_rejected(
        ResultRejected(
            org_id=ORG,
            result_id=result_id,
            approval_id=uuid.UUID(int=5),
            producer_member_id=ANA,
            rejected_by_member_id=BEN,
            project_id=None,
            kind="commit",
        )
    )
    page = await harness.service.list_inbox(principal(ANA), limit=None, cursor=None)
    [item] = page.items
    assert (item.item.kind, item.item.ref_type, item.item.ref_id) == (
        InboxKind.NOTICE,
        "result",
        encode("res", result_id),
    )
    assert (await harness.service.list_inbox(principal(BEN), limit=None, cursor=None)).items == []


async def test_closing_a_reference_ends_every_open_copy_and_names_who_took_it(harness: Harness) -> None:
    api = harness.api
    for member in (ANA, BEN):
        await api.notify(
            ORG,
            member_ids=[member],
            kind="handoff",
            ref_type="handoff",
            ref_id="hof_01jfb0q4z6x8n2m4k6h8g0f2d4",
            summary="A handoff waits for you",
            project_id=harness.project,
        )
    closed = await api.close(ORG, ref_type="handoff", ref_id="hof_01jfb0q4z6x8n2m4k6h8g0f2d4", taken_by_member_id=BEN)
    assert closed == 2
    items = harness.inbox.of(ANA) + harness.inbox.of(BEN)
    assert [(item.done_at, item.taken_by_member_id) for item in items] == [(harness.clock.current, BEN)] * 2
    assert await api.close(ORG, ref_type="handoff", ref_id="hof_01jfb0q4z6x8n2m4k6h8g0f2d4") == 0


async def test_a_notice_holder_has_an_open_notice_saying_the_same_about_the_record(harness: Harness) -> None:
    api, ref_id = harness.api, encode("idp", PROVIDER)
    said = "A sign-in provider stays on: check the organization's sign-in settings."
    for member, kind, summary in (
        (ANA, "notice", said),
        (BEN, "notice", said),
        (CARL, "notice", "The provider's certificate ends in 7 days."),
        (CARL, "handoff", said),
    ):
        await api.notify(
            ORG,
            member_ids=[member],
            kind=kind,
            ref_type="identity_provider",
            ref_id=ref_id,
            summary=summary,
            project_id=None,
        )
    await harness.service.mark_done(principal(BEN), harness.inbox.of(BEN)[0].id)

    holders = await api.open_notice_holders(ORG, ref_type="identity_provider", ref_id=ref_id, summary=said)

    assert holders == frozenset({ANA})


async def test_a_new_device_lands_in_its_members_inbox_with_its_host_and_network_sanitized(harness: Harness) -> None:
    device_id = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-de0000000001")
    await harness.api.on_device_registered(
        DeviceRegistered(
            org_id=ORG,
            member_id=ANA,
            device_id=device_id,
            kind="connector",
            host="claude-ai\n",
            network="203.0.113.0/24",
        )
    )
    [item] = (await harness.service.list_inbox(principal(ANA), limit=None, cursor=None)).items
    assert (item.item.kind, item.item.ref_type, item.item.ref_id, item.item.project_id) == (
        InboxKind.NOTICE,
        "device",
        encode("dev", device_id),
        None,
    )
    assert item.item.summary == (
        "A new connector device was registered (claude-ai, from 203.0.113.0/24); revoke it if it is not yours."
    )
    assert (await harness.service.list_inbox(principal(BEN), limit=None, cursor=None)).items == []


async def test_a_connector_token_ending_in_seven_days_lands_in_its_members_inbox(harness: Harness) -> None:
    """AC-182: the announcement of a connector token that ends in a week lands in its member's inbox, with its end."""
    device_id = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-de0000000002")
    ends = dt.datetime(2026, 12, 28, 9, 30, tzinfo=dt.UTC)
    await harness.api.on_connector_token_expiring(
        ConnectorTokenExpiring(org_id=ORG, member_id=BEN, device_id=device_id, token_id=uuid.uuid4(), expires_at=ends)
    )
    [item] = (await harness.service.list_inbox(principal(BEN), limit=None, cursor=None)).items
    assert (item.item.kind, item.item.ref_type, item.item.ref_id) == (
        InboxKind.NOTICE,
        "device",
        encode("dev", device_id),
    )
    assert item.item.summary == "A connector token ends at 2026-12-28 09:30 UTC; issue a new one before then."
