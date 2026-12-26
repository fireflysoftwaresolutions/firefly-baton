"""A person's time is theirs (R36.2): what a lead reads of a project's accounting, and what each person reads of their
own, on the ledger's in-memory ports."""

import datetime as dt
import uuid

from baton_protocol.ids import encode
from baton_server.ledger.application.commands import AccountingTime
from baton_server.ledger.domain.accounting import ActiveInterval, Figure, WorkContext
from packages.server.tests.unit.ledger.test_ledger_services import ANA, BEN, CARA, LEA, ORG, TEAM, Harness, principal

BASE = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)
CLAUDE_CODE = {member: uuid.uuid4() for member in (ANA, BEN, CARA)}
CODEX = {member: uuid.uuid4() for member in (ANA, BEN, CARA)}
SUPPRESSED = "fewer than 3 people"


async def worked(harness: Harness, member: uuid.UUID, agent: uuid.UUID, minutes: int) -> None:
    """One session of the member's ``agent`` in the project, active ``minutes`` from 09:00."""
    await harness.intervals.add(
        ActiveInterval(
            uuid.uuid4(),
            ORG,
            uuid.uuid4(),
            agent,
            member,
            WorkContext(harness.project, None, None, None),
            BASE,
            BASE + dt.timedelta(minutes=minutes),
            BASE + dt.timedelta(minutes=minutes - 5),
        )
    )


async def payments(*kinds_of: tuple[uuid.UUID, uuid.UUID, int]) -> Harness:
    """Payments' December, final for December 21, with a session per (member, agent, minutes); every agent of Ana,
    Ben and Cara is registered with its host kind."""
    harness = Harness()
    await harness.setup()
    harness.members.teams[TEAM] = [ANA, BEN, CARA, LEA]
    harness.members.agents.update(dict.fromkeys(CLAUDE_CODE.values(), "claude-code"))
    harness.members.agents.update(dict.fromkeys(CODEX.values(), "codex"))
    for member, agent, minutes in kinds_of:
        await worked(harness, member, agent, minutes)
    harness.clock.current = BASE + dt.timedelta(days=8)  # December 21 ended 7 days ago: no replay can add to it
    return harness


def read(reader: uuid.UUID, scope: str, scope_id: str, group_by: str | None = None) -> AccountingTime:
    return AccountingTime(principal(reader), scope, scope_id, group_by=group_by, month="2026-12")


def numbers(figure: Figure) -> tuple[float | None, float | None, int | None, str | None]:
    return (figure.wall_minutes, figure.agent_minutes, figure.contributors, figure.suppressed)


async def test_a_lead_reads_the_project_team_and_agent_kind_totals_over_three_people_and_nobodys_own_time() -> None:
    """AC-129: Ana, Ben and Cara worked in Payments this week, each with a Claude Code and a Codex agent. Lea reads the
    project's and the team's totals and the totals per agent kind, each covering all three, and no figure of any one
    of them or of their agents; Ana reads her own time and each of her agents' time."""
    harness = await payments(
        *((member, CLAUDE_CODE[member], minutes) for member, minutes in ((ANA, 60), (BEN, 30), (CARA, 20))),
        *((member, CODEX[member], minutes) for member, minutes in ((ANA, 60), (BEN, 30), (CARA, 20))),
    )
    project = encode("prj", harness.project)

    for scope, scope_id in (("project", project), ("team", encode("team", TEAM))):
        total = (await harness.accounting.time(read(LEA, scope, scope_id))).total
        kinds = (await harness.accounting.time(read(LEA, scope, scope_id, "agent_kind"))).groups
        assert numbers(total) == (60.0, 220.0, 3, None), scope
        assert [(group.key, numbers(group.figure)) for group in kinds] == [
            ("claude-code", (60.0, 110.0, 3, None)),
            ("codex", (60.0, 110.0, 3, None)),
        ], scope
    for member in (ANA, BEN, CARA):
        for scope, scope_id in (
            ("member", encode("mbr", member)),
            ("agent", encode("agt", CLAUDE_CODE[member])),
            ("agent", encode("agt", CODEX[member])),
        ):
            seen = (await harness.accounting.time(read(LEA, scope, scope_id))).total
            assert numbers(seen) == (None, None, None, SUPPRESSED), scope
    own = (await harness.accounting.time(read(ANA, "member", "me"))).total
    agents = [
        (await harness.accounting.time(read(ANA, "agent", encode("agt", a[ANA])))).total for a in (CLAUDE_CODE, CODEX)
    ]
    assert (own.wall_minutes, own.agent_minutes) == (60.0, 120.0)
    assert [(agent.wall_minutes, agent.agent_minutes) for agent in agents] == [(60.0, 60.0), (60.0, 60.0)]


async def test_an_agent_kinds_total_is_withheld_where_another_kind_shares_a_cell_with_fewer_than_three_people() -> None:
    """Ana, Ben and Cara worked in Payments with Claude Code, and Ana alone with Codex, in the same cell. Lea sees the
    project's total, which covers all three, and neither kind's total: the total less Claude Code's would be Ana's
    Codex time. Ana sees both, since the Codex part is her own time."""
    harness = await payments(
        (ANA, CLAUDE_CODE[ANA], 60),
        (BEN, CLAUDE_CODE[BEN], 30),
        (CARA, CLAUDE_CODE[CARA], 20),
        (ANA, CODEX[ANA], 45),
    )
    project = encode("prj", harness.project)

    leas = await harness.accounting.time(read(LEA, "project", project, "agent_kind"))
    anas = await harness.accounting.time(read(ANA, "project", project, "agent_kind"))

    assert numbers(leas.total) == (60.0, 155.0, 3, None)
    assert [(group.key, numbers(group.figure)) for group in leas.groups] == [
        ("claude-code", (None, None, None, SUPPRESSED)),
        ("codex", (None, None, None, SUPPRESSED)),
    ]
    assert [(group.key, numbers(group.figure)) for group in anas.groups] == [
        ("claude-code", (60.0, 110.0, 3, None)),
        ("codex", (45.0, 45.0, 1, None)),
    ]


async def test_a_teams_agent_kind_total_is_withheld_where_someone_outside_the_team_worked_in_its_cell() -> None:
    """Ana, Ben and Cara of the team, and Dan outside it, worked in Payments with Claude Code in the same cell. Lea
    sees Claude Code's total over the project, and neither the team's total nor the team's Claude Code total: the
    project's less the team's would be Dan's time."""
    dan, dans_agent = uuid.uuid4(), uuid.uuid4()
    harness = await payments(
        (ANA, CLAUDE_CODE[ANA], 60),
        (BEN, CLAUDE_CODE[BEN], 30),
        (CARA, CLAUDE_CODE[CARA], 20),
        (dan, dans_agent, 40),
    )
    harness.members.agents[dans_agent] = "claude-code"

    projects = await harness.accounting.time(read(LEA, "project", encode("prj", harness.project), "agent_kind"))
    teams = await harness.accounting.time(read(LEA, "team", encode("team", TEAM), "agent_kind"))

    assert [(group.key, numbers(group.figure)) for group in projects.groups] == [
        ("claude-code", (60.0, 150.0, 4, None))
    ]
    assert numbers(teams.total) == (None, None, None, SUPPRESSED)
    assert [(group.key, numbers(group.figure)) for group in teams.groups] == [
        ("claude-code", (None, None, None, SUPPRESSED))
    ]
