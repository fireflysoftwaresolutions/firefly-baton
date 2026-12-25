"""A person's time is theirs (R36.2): what a lead reads of a project's accounting, and what each person reads of their
own, on the ledger's in-memory ports."""

import datetime as dt
import uuid

from baton_protocol.ids import encode
from baton_server.ledger.application.commands import AccountingTime
from baton_server.ledger.domain.accounting import ActiveInterval, WorkContext
from packages.server.tests.unit.ledger.test_ledger_services import ANA, BEN, CARA, LEA, ORG, TEAM, Harness, principal

BASE = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)
AGENTS = {member: uuid.uuid4() for member in (ANA, BEN, CARA)}
SUPPRESSED = "fewer than 3 people"


async def worked(harness: Harness, member: uuid.UUID, sessions: int, minutes: int) -> None:
    """``sessions`` parallel sessions of the member's agent in the project, each active ``minutes`` from 09:00."""
    for _ in range(sessions):
        await harness.intervals.add(
            ActiveInterval(
                uuid.uuid4(),
                ORG,
                uuid.uuid4(),
                AGENTS[member],
                member,
                WorkContext(harness.project, None, None, None),
                BASE,
                BASE + dt.timedelta(minutes=minutes),
                BASE + dt.timedelta(minutes=minutes - 5),
            )
        )


async def test_a_lead_reads_the_project_and_team_totals_over_three_people_and_nobodys_own_time() -> None:
    """AC-129 (in part: accounting has no total per agent kind): Ana, Ben and Cara worked in Payments this week with
    their agents. Lea reads the project's and the team's totals, which cover all three, and no figure of any one of
    them or of their agents; Ana reads her own time and her agent's."""
    harness = Harness()
    await harness.setup()
    harness.members.teams[TEAM] = [ANA, BEN, CARA, LEA]
    await worked(harness, ANA, 2, 60)
    await worked(harness, BEN, 1, 30)
    await worked(harness, CARA, 1, 20)
    project = encode("prj", harness.project)
    harness.clock.current = BASE + dt.timedelta(days=8)  # December 21 ended 7 days ago: no replay can add to it

    def read(reader: uuid.UUID, scope: str, scope_id: str) -> AccountingTime:
        return AccountingTime(principal(reader), scope, scope_id, month="2026-12")

    for scope, scope_id in (("project", project), ("team", encode("team", TEAM))):
        total = (await harness.accounting.time(read(LEA, scope, scope_id))).total
        assert (total.wall_minutes, total.agent_minutes, total.contributors, total.suppressed) == (
            60.0,
            170.0,
            3,
            None,
        ), scope
    for member in (ANA, BEN, CARA):
        for scope, scope_id in (("member", encode("mbr", member)), ("agent", encode("agt", AGENTS[member]))):
            seen = (await harness.accounting.time(read(LEA, scope, scope_id))).total
            assert (seen.wall_minutes, seen.agent_minutes, seen.suppressed) == (None, None, SUPPRESSED), scope
    own = (await harness.accounting.time(read(ANA, "member", "me"))).total
    agent = (await harness.accounting.time(read(ANA, "agent", encode("agt", AGENTS[ANA])))).total
    assert (own.wall_minutes, own.agent_minutes) == (60.0, 120.0)
    assert (agent.wall_minutes, agent.agent_minutes) == (60.0, 120.0)
