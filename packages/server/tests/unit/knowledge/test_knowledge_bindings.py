"""The briefing's sources bound to the contexts that own each list: pending and accepted handoffs (handoffs), other
live sessions and recent decisions (execution), and others' claims in the session's source and branch
(coordination, with the session's project source from the portfolio). The team views' sources: live sessions with
their own claims, and handoffs counted for the member a standup is about."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, cast

from pyfly.container import Provider

from baton_server.coordination.application.api import CoordinationApi
from baton_server.execution.application.api import ExecutionApi, OwnSessionFacts
from baton_server.handoffs.application.api import HandoffsApi
from baton_server.knowledge.application.bindings import ContextBriefingSources, ContextTeamViewSources
from baton_server.ledger.application.api import LedgerApi
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Surface

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-bbbbbbbbbbbb")
SOURCE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-50c000000001")
SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-5e5510000001")
SINCE = dt.datetime(2026, 12, 14, 10, 0, tzinfo=dt.UTC)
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

    async def session_facts(self, principal: Principal, session_id: uuid.UUID) -> OwnSessionFacts:
        return OwnSessionFacts(session_id, ANA, PROJECT, self.branch, True)

    async def live_sessions(self, principal: Principal, project_id: uuid.UUID, exclude: uuid.UUID, limit: int) -> Any:
        return [{"id": "ses_other"}], 3

    async def recent_decisions(
        self, principal: Principal, project_id: uuid.UUID, since: dt.datetime, limit: int
    ) -> Any:
        assert since == SINCE
        return [{"id": "dec_1"}], 1


class Coordination:
    def __init__(self) -> None:
        self.asked: list[tuple[uuid.UUID, str | None, int]] = []

    async def claims_by_others(
        self, principal: Principal, *, source_id: uuid.UUID, branch: str | None, limit: int
    ) -> Any:
        self.asked.append((source_id, branch, limit))
        return [{"claim": "clm_1"}], 7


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


async def test_others_claims_are_those_in_the_sessions_source_and_branch() -> None:
    bound, _, coordination = sources(branch="feat/x")
    listing = await bound.claims_by_others(ANA_P, SESSION, 5)
    assert (listing.items, listing.total) == ([{"claim": "clm_1"}], 7)
    assert coordination.asked == [(SOURCE, "feat/x", 5)]


async def test_a_project_without_one_source_has_no_claims_to_show() -> None:
    bound, _, coordination = sources(source=None)
    listing = await bound.claims_by_others(ANA_P, SESSION, 5)
    assert (list(listing.items), listing.total, coordination.asked) == ([], 0, [])


async def test_live_sessions_and_decisions_come_from_execution_with_their_totals() -> None:
    bound, _, _ = sources()
    assert (await bound.live_sessions(ANA_P, PROJECT, SESSION, 5)).total == 3
    decisions = await bound.recent_decisions(ANA_P, PROJECT, SINCE, 5)
    assert (decisions.items, decisions.total) == ([{"id": "dec_1"}], 1)


BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")
OTHER_SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-5e5510000002")


class TeamExecution:
    async def live_session_rows(self, principal: Principal, project_ids: Any, member_ids: Any) -> Any:
        return [({"id": "ses_writer"}, "2. draft the summary", SESSION), ({"id": "ses_analyst"}, None, OTHER_SESSION)]


class TeamCoordination:
    async def claims_of_sessions(self, principal: Principal, session_ids: Any) -> Any:
        return {SESSION: [{"id": "clm_section"}], OTHER_SESSION: []}


class SentHandoff:
    def __init__(self, handoff_id: uuid.UUID, sender: uuid.UUID) -> None:
        self.id = handoff_id
        self.project_id = PROJECT
        self.sender = Attribution(org_id=ORG, member_id=sender, trust=TrustLevel.DEVICE_HOOK)


class TeamHandoffs:
    def __init__(self) -> None:
        self.sent = SentHandoff(uuid.UUID("0193e2a4-5b1c-7d2e-8f00-40ff00000001"), ANA)

    async def since(self, principal: Principal, since: dt.datetime, project_ids: Any, member_id: Any) -> Any:
        return [self.sent]


def team_sources() -> ContextTeamViewSources:
    return ContextTeamViewSources(
        provided(cast("ExecutionApi", TeamExecution())),
        provided(cast("CoordinationApi", TeamCoordination())),
        provided(cast("LedgerApi", object())),
        provided(cast("HandoffsApi", TeamHandoffs())),
    )


async def test_who_lists_each_live_session_with_its_running_step_and_its_own_claims() -> None:
    rows = await team_sources().who(ANA_P, [PROJECT], None)
    assert [(row["session"]["id"], row["step"], row["claims"]) for row in rows] == [
        ("ses_writer", "2. draft the summary", [{"id": "clm_section"}]),
        ("ses_analyst", None, []),
    ]


async def test_a_handoff_counts_for_the_member_the_standup_is_about_else_for_its_sender() -> None:
    bound = team_sources()
    everyone = await bound.handoffs_since(ANA_P, SINCE, [PROJECT], None)
    received = await bound.handoffs_since(ANA_P, SINCE, [PROJECT], BEN)
    assert [(c.member_id, c.project_id) for c in everyone] == [(ANA, PROJECT)]
    assert [c.member_id for c in received] == [BEN]
