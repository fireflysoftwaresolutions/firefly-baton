"""The briefing's sources bound to the contexts that own each list: pending and accepted handoffs (handoffs), other
live sessions and recent decisions (execution), and others' claims in the session's source and branch
(coordination, with the session's project source from the portfolio). The team views' sources: live sessions with
their own claims, and handoffs counted for the member a standup is about."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from typing import Any, cast

from pyfly.container import Provider

from baton_server.coordination.application.api import BriefingClaims, CoordinationApi
from baton_server.execution.application.api import ExecutionApi, OwnSessionFacts
from baton_server.execution.application.ports import UnverifiedStep
from baton_server.execution.domain.work import ProgressRun, Step
from baton_server.handoffs.application.api import HandoffsApi
from baton_server.handoffs.domain.handoffs import HandoffState, Receiver, ReceiverKind
from baton_server.inbox.application.api import InboxApi
from baton_server.knowledge.application.bindings import ContextBriefingSources, ContextTeamViewSources, ContextWorkNow
from baton_server.knowledge.application.ports import StepToResume
from baton_server.knowledge.application.report_bodies import who_body
from baton_server.knowledge.application.reports import WhoReport
from baton_server.ledger.application.api import LedgerApi
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Surface
from baton_server.work.application.api import WorkApi

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-bbbbbbbbbbbb")
SURVEY_TEAM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-7ea300000001")
GUIDE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-17e300000001")
SOURCE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-50c000000001")
SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-5e5510000001")
SINCE = dt.datetime(2026, 12, 14, 10, 0, tzinfo=dt.UTC)
CHECKPOINT = dt.datetime(2026, 12, 23, 10, 10, tzinfo=dt.UTC)
STEP = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-57e900000001")
RUN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-6c0000000001")
ANA_P = Principal(
    org_id=ORG,
    kind=PrincipalKind.MEMBER,
    scopes=ALL_SCOPES,
    trust=TrustLevel.DEVICE_HOOK,
    surface=Surface.LOCAL,
    member_id=ANA,
    org_role=OrgRole.MEMBER,
)


class Fixed[T]:
    """A ``Provider`` of one ready object."""

    def __init__(self, value: T) -> None:
        self._value = value

    def get(self) -> T:
        return self._value


def provided[T](value: T) -> Provider[T]:
    """pyfly's ``Provider`` of one ready object, as the bindings receive it."""
    return cast("Provider[T]", Fixed(value))


class Handoffs:
    def __init__(self, pending: int, accepted: int) -> None:
        self.pending_bodies = [{"id": f"hof_{n}"} for n in range(pending)]
        self.accepted_bodies = [{"id": f"hof_a{n}"} for n in range(accepted)]
        self.asked: list[tuple[str, uuid.UUID | None, int]] = []

    async def pending(self, principal: Principal, project_id: uuid.UUID | None, *, limit: int = 5) -> Any:
        self.asked.append(("pending", project_id, limit))
        return self.pending_bodies[:limit], len(self.pending_bodies) > limit

    async def accepted(self, principal: Principal, project_id: uuid.UUID, *, limit: int = 5) -> Any:
        self.asked.append(("accepted", project_id, limit))
        return self.accepted_bodies[:limit]


class Execution:
    def __init__(self, branch: str | None) -> None:
        self.branch = branch

    async def session_facts(
        self, principal: Principal, session_id: uuid.UUID, *, acting: bool = False
    ) -> OwnSessionFacts:
        return OwnSessionFacts(session_id, ANA, PROJECT, self.branch, True)

    async def live_sessions(self, principal: Principal, project_id: uuid.UUID, exclude: uuid.UUID, limit: int) -> Any:
        return [{"id": "ses_other"}], 3

    async def recent_decisions(
        self, principal: Principal, project_id: uuid.UUID, since: dt.datetime, limit: int
    ) -> Any:
        assert since == SINCE
        return [{"id": "dec_1"}], 1

    async def unverified_steps(self, principal: Principal, project_id: uuid.UUID, *, limit: int) -> Any:
        assert project_id == PROJECT
        return [UnverifiedStep(STEP, RUN, 2, "validate data", CHECKPOINT)][:limit], 4


class Coordination:
    def __init__(self) -> None:
        self.asked: list[tuple[uuid.UUID, uuid.UUID | None, str | None, uuid.UUID | None, int]] = []
        self.bodies_asked: list[list[uuid.UUID]] = []

    async def briefing_claims(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        source_id: uuid.UUID | None,
        branch: str | None,
        besides_session: uuid.UUID | None,
        limit: int,
    ) -> BriefingClaims:
        self.asked.append((project_id, source_id, branch, besides_session, limit))
        others = [{"claim": "clm_1"}] if source_id is not None else []
        return BriefingClaims(others, 7 if source_id is not None else 0, [{"claim": "clm_own"}], 3)

    async def claim_bodies(self, principal: Principal, claim_ids: list[uuid.UUID]) -> Any:
        """The bodies by id, in no particular order, as a batch read answers them."""
        self.bodies_asked.append(list(claim_ids))
        return {claim: {"id": f"clm_{claim.int}"} for claim in reversed(claim_ids)}


class Portfolio:
    def __init__(self, source: uuid.UUID | None) -> None:
        self.source = source

    async def single_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        return self.source


def sources(
    *, pending: int = 0, accepted: int = 0, source: uuid.UUID | None = SOURCE, branch: str | None = "main"
) -> tuple[ContextBriefingSources, Handoffs, Coordination]:
    handoffs, coordination = Handoffs(pending, accepted), Coordination()
    bound = ContextBriefingSources(
        provided(cast("HandoffsApi", handoffs)),
        provided(cast("ExecutionApi", Execution(branch))),
        provided(cast("CoordinationApi", coordination)),
        provided(cast("PortfolioApi", Portfolio(source))),
        provided(cast("WorkApi", None)),
    )
    return bound, handoffs, coordination


async def test_pending_handoffs_show_the_first_ones_and_count_every_one() -> None:
    bound, handoffs, _ = sources(pending=8)
    listing = await bound.pending_handoffs(ANA_P, PROJECT, 5)
    assert [item["id"] for item in listing.items] == ["hof_0", "hof_1", "hof_2", "hof_3", "hof_4"]
    assert listing.total == 8
    assert handoffs.asked[0][:2] == ("pending", PROJECT)


async def test_accepted_handoffs_need_a_project_and_count_every_one() -> None:
    bound, _, _ = sources(accepted=6)
    listing = await bound.accepted_handoffs(ANA_P, PROJECT, 5)
    assert (len(listing.items), listing.total) == (5, 6)
    assert (await bound.accepted_handoffs(ANA_P, None, 5)).total == 0


async def test_adopted_claims_are_read_once_for_the_first_ones_in_adoption_order_and_count_every_one() -> None:
    bound, _, coordination = sources()
    adopted = [uuid.UUID(int=n + 1) for n in range(7)]
    listing = await bound.adopted_claims(ANA_P, adopted, 5)
    assert [item["id"] for item in listing.items] == ["clm_1", "clm_2", "clm_3", "clm_4", "clm_5"]
    assert listing.total == 7
    assert coordination.bodies_asked == [adopted[:5]]


async def test_own_claims_are_the_members_in_the_project_besides_the_sessions_own() -> None:
    bound, _, coordination = sources()
    here = await bound.claims_here(ANA_P, SESSION, PROJECT, "main", 5)
    assert (here.own.items, here.own.total) == ([{"claim": "clm_own"}], 3)
    assert [(asked[0], asked[3], asked[4]) for asked in coordination.asked] == [(PROJECT, SESSION, 5)]


async def test_unverified_steps_are_the_executions_with_their_last_checkpoint_and_count() -> None:
    bound, _, _ = sources()
    found = await bound.unverified_steps(ANA_P, PROJECT, 5)
    assert (list(found.items), found.total) == ([StepToResume(STEP, 2, "validate data", CHECKPOINT)], 4)


async def test_others_claims_are_those_in_the_sessions_source_and_branch() -> None:
    bound, _, coordination = sources()
    here = await bound.claims_here(ANA_P, SESSION, PROJECT, "feat/x", 5)
    assert (here.others.items, here.others.total) == ([{"claim": "clm_1"}], 7)
    assert coordination.asked == [(PROJECT, SOURCE, "feat/x", SESSION, 5)], "only the session's project's claims (D185)"


async def test_a_project_without_one_source_has_no_others_claims_to_show() -> None:
    bound, _, coordination = sources(source=None)
    here = await bound.claims_here(ANA_P, SESSION, PROJECT, "main", 5)
    assert (list(here.others.items), here.others.total) == ([], 0)
    assert [asked[1] for asked in coordination.asked] == [None]


async def test_live_sessions_and_decisions_come_from_execution_with_their_totals() -> None:
    bound, _, _ = sources()
    assert (await bound.live_sessions(ANA_P, PROJECT, SESSION, 5)).total == 3
    decisions = await bound.recent_decisions(ANA_P, PROJECT, SINCE, 5)
    assert (decisions.items, decisions.total) == ([{"id": "dec_1"}], 1)


BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")
OTHER_SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-5e5510000002")


DRAFT = {"run": {"id": "run_1", "goal": {"text": "EU pricing readout"}}, "id": "stp_2", "number": 2, "of": 4}


class TeamExecution:
    async def live_session_rows(
        self, principal: Principal, project_ids: Any, member_ids: Any, *, moment: Any = None
    ) -> Any:
        return [
            ({"id": "ses_writer"}, "2. draft the summary", DRAFT, SESSION),
            ({"id": "ses_analyst"}, None, None, OTHER_SESSION),
        ]


class TeamCoordination:
    async def claims_of_sessions(self, principal: Principal, session_ids: Any, *, moment: Any = None) -> Any:
        return {SESSION: [{"id": "clm_section"}], OTHER_SESSION: []}


class SentHandoff:
    def __init__(self, handoff_id: uuid.UUID, sender: uuid.UUID) -> None:
        self.id = handoff_id
        self.project_id = PROJECT
        self.sender = Attribution(org_id=ORG, member_id=sender, trust=TrustLevel.DEVICE_HOOK)
        self.state = HandoffState.ACKNOWLEDGED
        self.receiver = Receiver(ReceiverKind.TEAM, team_id=SURVEY_TEAM)
        self.item_ids = (GUIDE,)


class TeamHandoffs:
    def __init__(self) -> None:
        self.sent = SentHandoff(uuid.UUID("0193e2a4-5b1c-7d2e-8f00-40ff00000001"), ANA)

    async def since(
        self, principal: Principal, since: dt.datetime, project_ids: Any, member_id: Any, *, moment: Any = None
    ) -> Any:
        return [self.sent]


def team_sources() -> ContextTeamViewSources:
    return ContextTeamViewSources(
        provided(cast("ExecutionApi", TeamExecution())),
        provided(cast("CoordinationApi", TeamCoordination())),
        provided(cast("LedgerApi", object())),
        provided(cast("HandoffsApi", TeamHandoffs())),
    )


async def test_who_lists_each_live_session_with_its_running_step_and_its_own_claims() -> None:
    """R16.24 (D547): each row names the run step its session runs (``run_step``), beside the deprecated words."""
    rows = await team_sources().who(ANA_P, [PROJECT], None)
    assert [(row["session"]["id"], row["step"], row["run_step"], row["claims"]) for row in rows] == [
        ("ses_writer", "2. draft the summary", DRAFT, [{"id": "clm_section"}]),
        ("ses_analyst", None, None, []),
    ]


async def test_a_handoff_counts_for_the_member_the_standup_is_about_else_for_its_sender() -> None:
    bound = team_sources()
    everyone = await bound.handoffs_since(ANA_P, SINCE, [PROJECT], None)
    received = await bound.handoffs_since(ANA_P, SINCE, [PROJECT], BEN)
    assert [(c.member_id, c.project_id) for c in everyone] == [(ANA, PROJECT)]
    assert [c.member_id for c in received] == [BEN]


async def test_a_handoff_of_the_standup_carries_what_its_title_shows() -> None:
    """Its state, its sending member, its receiving member or team, and its items, for the standup's titles."""
    (handoff,) = await team_sources().handoffs_since(ANA_P, SINCE, [PROJECT], None)
    assert (handoff.state, handoff.sender_id, handoff.receiver_id, handoff.receiver_team_id, handoff.item_ids) == (
        "acknowledged",
        ANA,
        None,
        SURVEY_TEAM,
        (GUIDE,),
    )


def test_the_who_body_names_each_sessions_run_step_and_none_for_a_session_that_runs_none() -> None:
    report = WhoReport(
        SINCE,
        [
            {"session": {"id": "ses_writer"}, "step": "2. draft the summary", "run_step": DRAFT, "claims": []},
            {"session": {"id": "ses_analyst"}, "step": None, "run_step": None, "claims": []},
        ],
    )
    assert [row["run_step"] for row in who_body(report)["sessions"]] == [DRAFT, None]


class FlightRuns:
    """Execution's runs in flight in a project, and each run as the reader reads it."""

    def __init__(self, run: ProgressRun) -> None:
        self._run = run
        self.runs = self

    async def runs_in_flight(self, org_id: uuid.UUID, project_id: uuid.UUID) -> list[uuid.UUID]:
        return [self._run.id]

    async def run(self, principal: Principal, run_id: uuid.UUID) -> ProgressRun:
        return self._run


async def test_an_open_step_carries_its_runs_item_goal_and_the_step_it_waits_for() -> None:
    goal = TextField("goal", "Size the EU card market", ANA)
    run, _ = ProgressRun.start(org_id=ORG, run_id=RUN, session_id=SESSION, owner_member_id=ANA, goal=goal, now=SINCE)
    run.add_steps([Step(uuid.uuid4(), 0, "Fact check"), Step(uuid.uuid4(), 0, "Write the report", depends_on=(1,))])
    served = uuid.uuid4()
    run = dataclasses.replace(run, item_id=served, project_id=PROJECT)
    execution = cast("ExecutionApi", FlightRuns(run))
    sources = ContextWorkNow(
        provided(execution), provided(cast("CoordinationApi", None)), provided(cast("InboxApi", None))
    )

    found = await sources.open_steps(ANA_P, PROJECT)

    assert [(step.number, step.item_id, step.goal, step.waits_for) for step in found] == [
        (1, served, goal, None),
        (2, served, goal, (1, "Fact check")),
    ]
