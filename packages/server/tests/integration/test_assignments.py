"""My work (``listAssignments``, R26.10, R57.1) against the running server on PostgreSQL 17: the items and plan steps
someone holds a role on, for each role (responsible by default, accountable, consulted, informed) and each holder
(``me``, a person with their agents, an agent alone, a team), by due date with undated units last and, at one date,
items before steps, a run's steps by number, page by page, as of a past moment, and never a unit of a project the
reader may not see.

The work is a market study: desk research, a survey and the report's sections. Rows are written in the server's own
units, so each write has its journal position and an ``as_of`` read finds it.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy import text

from baton_protocol.ids import encode
from baton_server.identity.application.ports import TokenStore
from baton_server.identity.domain.tokens import TokenKind, generate_token, new_token
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_inbox_order_pages import captured
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Member, Running, add_member
from packages.server.tests.mcp.support import http
from packages.server.tests.web.support import schema_named, validate

pytestmark = pytest.mark.asyncio(loop_scope="module")

# The MCP suite's running server and its fixtures: the whole server on this suite's PostgreSQL 17.
port, application, organization = served.port, served.application, served.organization
issue, start_session = served.issue, served.start_session

JAN_5, JAN_10 = dt.date(2027, 1, 5), dt.date(2027, 1, 10)


@dataclass
class Study:
    """Rows of one organization's market study, written in the server's units."""

    application: Running
    org: Organization
    database: Any

    async def sql(self, statement: str, **values: Any) -> None:
        async def work() -> None:
            async with unit_session() as session:
                await session.execute(text(statement), values)

        await self.application.in_unit(self.org.id, self.org.member_id, work)

    async def plan(self, token: str, title: str) -> tuple[str, uuid.UUID]:
        """A plan of the study's project, created through the REST API as the console's plan form sends it."""
        async with http(token) as client:
            response = await client.post(
                f"{self.application.url}/v1/plans",
                json={
                    "kind": "plan",
                    "title": title,
                    "body": "Desk research, then a survey, then the report.",
                    "reason": "The study needs a shared plan.",
                    "project": encode("prj", self.org.project_id),
                },
                headers={"Idempotency-Key": uuid.uuid4().hex},
            )
        assert response.status_code == 201, response.text
        human_id = str(response.json()["id"])
        async with self.database.transaction("baton_app", self.org.id) as connection:
            plan_id = await connection.fetchval(
                "SELECT id FROM baton.plans WHERE org_id = $1 AND human_id = $2", self.org.id, human_id
            )
        return human_id, plan_id

    async def project(self, name: str) -> uuid.UUID:
        """A project only its own team (and the admins) may see."""
        team, project = uuid.uuid4(), uuid.uuid4()
        await self.sql("INSERT INTO baton.teams (org_id, id, name) VALUES (:o, :t, :n)", o=self.org.id, t=team, n=name)
        await self.sql(
            "INSERT INTO baton.projects (org_id, id, key, name, team_id, visibility) "
            "VALUES (:o, :p, :k, :n, :t, 'team')",
            o=self.org.id,
            p=project,
            k=f"{self.org.slug}/{name.lower()}",
            n=name,
            t=team,
        )
        return project

    async def item(
        self,
        human_id: str,
        title: str,
        *,
        project: uuid.UUID | None = None,
        state: str = "ready",
        due: dt.date | None = None,
        member: uuid.UUID | None = None,
        agent: uuid.UUID | None = None,
        team: uuid.UUID | None = None,
        accountable: uuid.UUID | None = None,
        plan: uuid.UUID | None = None,
    ) -> uuid.UUID:
        item = uuid7()
        await self.sql(
            "INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state, due_date, "
            "assignee_member_id, assignee_agent_id, assignee_team_id, accountable_member_id, plan_id, closed_at) "
            "VALUES (:o, :i, :h, 'research', :p, :title, :s, :due, :m, :a, :t, :acc, :plan, "
            "CASE WHEN :s IN ('done', 'canceled') THEN now() END)",
            o=self.org.id,
            i=item,
            h=human_id,
            p=project or self.org.project_id,
            title=title,
            s=state,
            due=due,
            m=member,
            a=agent,
            t=team,
            acc=accountable,
            plan=plan,
        )
        return item

    async def role(self, kind: str, unit: uuid.UUID, role: str, **holder: uuid.UUID) -> None:
        """A consulted or informed holder of an item (``kind`` item) or a step (``kind`` step)."""
        table, key = ("work_item_roles", "item_id") if kind == "item" else ("run_step_roles", "step_id")
        ((column, value),) = holder.items()
        await self.sql(
            f"INSERT INTO baton.{table} (org_id, {key}, role, {column}) VALUES (:o, :u, :r, :h)",  # noqa: S608
            o=self.org.id,
            u=unit,
            r=role,
            h=value,
        )

    async def run(
        self,
        owner: uuid.UUID,
        agent: uuid.UUID,
        *,
        project: uuid.UUID | None = None,
        plan: uuid.UUID | None = None,
        goal_text: str = "Size the EU card market",
        in_no_project: bool = False,
    ) -> uuid.UUID:
        """A run of ``owner``'s agent in ``project`` (the study's project by default, none with ``in_no_project``)."""
        session, goal, run = uuid.uuid4(), uuid.uuid4(), uuid7()
        await self.sql(
            "INSERT INTO baton.sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id) "
            "VALUES (:o, :s, :a, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes', :m)",
            o=self.org.id,
            s=session,
            a=agent,
            m=owner,
        )
        await self.sql(
            "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
            "VALUES (:o, :g, 'goal', :m, :body, :salt, :c)",
            o=self.org.id,
            g=goal,
            m=owner,
            body=goal_text,
            salt=b"s" * 16,
            c=b"c" * 32,
        )
        await self.sql(
            "INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id, "
            "plan_id) VALUES (:o, :r, :s, :m, :p, :g, :plan)",
            o=self.org.id,
            r=run,
            s=session,
            m=owner,
            p=None if in_no_project else project or self.org.project_id,
            g=goal,
            plan=plan,
        )
        return run

    async def step(
        self,
        run: uuid.UUID,
        number: int,
        name: str,
        *,
        state: str = "pending",
        member: uuid.UUID | None = None,
        agent: uuid.UUID | None = None,
        team: uuid.UUID | None = None,
        accountable: uuid.UUID | None = None,
    ) -> uuid.UUID:
        step = uuid7()
        await self.sql(
            "INSERT INTO baton.run_steps (org_id, id, run_id, number, name, state, assignee_member_id, "
            "assignee_agent_id, assignee_team_id, accountable_member_id, evidence) "
            "VALUES (:o, :id, :r, :n, :name, :s, :m, :a, :t, :acc, CAST(:e AS jsonb))",
            o=self.org.id,
            id=step,
            r=run,
            n=number,
            name=name,
            s=state,
            m=member,
            a=agent,
            t=team,
            acc=accountable,
            e='{"glyph": "✓"}' if state == "done" else None,
        )
        return step


def human(tag: str) -> str:
    """An item's human id from a short readable tag (``ben1`` is ``T-ben100000000``), in the tag's order."""
    return f"T-{tag:0<12}"


def unit(tag: str) -> str:
    return f"item:{human(tag)}"


def step_unit(step: uuid.UUID) -> str:
    return f"step:{encode('stp', step)}"


def in_run_order(*steps: tuple[uuid.UUID, int, uuid.UUID]) -> list[str]:
    """Steps of one date as My work orders them, each given as ``(run, number, step)``: by run, then by number."""
    return [step_unit(step) for _, _, step in sorted(steps)]


async def listed(application: Running, token: str, **query: Any) -> tuple[list[str], Mapping[str, Any]]:
    """One page of My work as the contract's ``WorkUnitPage``: its units in order, and the answer."""
    async with http(token) as client:
        response = await client.get(f"{application.url}/v1/assignments", params=query)
    assert response.status_code == 200, response.text
    body = response.json()
    validate(body, schema_named("WorkUnitPage"))
    assert response.headers["Baton-Journal-Position"].isdigit()
    return [unit["unit"] for unit in body["items"]], {**body, "headers": dict(response.headers)}


async def every_page(application: Running, token: str, **query: Any) -> list[str]:
    """Every unit of My work, read one unit per page by following ``next_cursor`` (at most 20 pages)."""
    units, page = await listed(application, token, limit=1, **query)
    for _ in range(20):
        if page["next_cursor"] is None:
            return units
        more, page = await listed(application, token, limit=1, cursor=page["next_cursor"], **query)
        units += more
    pytest.fail(f"the cursor did not reach the last page in 20 pages: {units}")


async def test_my_work_lists_what_i_and_my_agents_are_responsible_for_by_due_date_items_before_steps(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    study = Study(application, organization, baton)
    ana, ben = organization.member_id, await add_member(baton, organization, "Ben")
    await study.item(human("ben1"), "Draft the market sizing section", due=JAN_10, member=ben.member_id)
    await study.item(human("ben2"), "Collect EU card fee filings", due=JAN_5, member=ben.member_id, agent=ben.agent_id)
    await study.item(human("ben3"), "Review the survey's sample", member=ben.member_id)
    await study.item(human("ben0"), "Archive the 2025 dataset", state="done", member=ben.member_id)
    await study.item(human("ana1"), "Outline the report", member=ana)
    run = await study.run(ana, organization.agent_id)
    research = await study.step(run, 1, "Desk research on interchange caps", member=ben.member_id, agent=ben.agent_id)
    interviews = await study.step(run, 2, "Summarize regulator interviews", state="done", member=ben.member_id)
    await study.step(run, 3, "Check the figures", member=ana, agent=organization.agent_id)
    token = await issue(organization, member=ben)

    units, page = await listed(application, token)
    everything, _ = await listed(application, token, open="false")
    paged = await every_page(application, token)

    assert units == [unit("ben2"), unit("ben1"), unit("ben3"), step_unit(research)]
    assert everything == [
        unit("ben2"),
        unit("ben1"),
        unit("ben0"),
        unit("ben3"),
        *in_run_order((run, 1, research), (run, 2, interviews)),
    ]
    assert paged == units
    assert page["next_cursor"] is None
    step = page["items"][3]
    assert (step["kind"], step["number"], step["title"], step["run"]) == (
        "step",
        1,
        "Desk research on interchange caps",
        encode("run", run),
    )
    assert step["responsible"]["kind"] == "agent"
    assert step["responsible"]["member"]["id"] == encode("mbr", ben.member_id)  # the person first on an agent
    assert step["accountable"]["id"] == encode("mbr", ana)  # the run's owner, as steps without their own
    assert (page["items"][0]["due_date"], page["items"][2]["due_date"]) == ("2027-01-05", None)


async def test_a_holder_is_a_person_with_their_agents_an_agent_alone_a_team_or_the_calling_agent_itself(
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    study = Study(application, organization, baton)
    ana, ben, core = organization.member_id, await add_member(baton, organization, "Ben"), organization.team_id
    await study.item(human("1"), "Interview three acquirers", member=ben.member_id)
    await study.item(human("2"), "Scrape the fee schedules", member=ben.member_id, agent=ben.agent_id)
    await study.item(human("3"), "Agree the survey questions", team=core)
    await study.item(human("4"), "Tabulate the survey answers", member=ana, agent=organization.agent_id)
    run = await study.run(ana, organization.agent_id)
    by_bens_agent = await study.step(run, 1, "Desk research on scheme fees", member=ben.member_id, agent=ben.agent_id)
    by_the_team = await study.step(run, 2, "Review the draft chapter", team=core)
    by_anas_agent = await study.step(run, 3, "Chart the fee trends", member=ana, agent=organization.agent_id)
    bens = await issue(organization, member=ben)
    as_anas_agent = await issue(
        organization, kind=TokenKind.SESSION, session_id=await start_session(await issue(organization), organization)
    )

    person, _ = await listed(application, bens, holder=encode("mbr", ben.member_id))
    agent, _ = await listed(application, bens, holder=encode("agt", ben.agent_id))
    team, _ = await listed(application, bens, holder=encode("team", core))
    itself, _ = await listed(application, as_anas_agent)

    assert person == [unit("1"), unit("2"), step_unit(by_bens_agent)]
    assert agent == [unit("2"), step_unit(by_bens_agent)]
    assert team == [unit("3"), step_unit(by_the_team)]
    assert itself == [unit("4"), step_unit(by_anas_agent)]


async def test_accountable_consulted_and_informed_list_the_units_where_the_holder_has_that_role(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    study = Study(application, organization, baton)
    ana, ben, core = organization.member_id, await add_member(baton, organization, "Ben"), organization.team_id
    await study.item(human("1"), "Approve the market model", accountable=ben.member_id)
    await study.item(human("2"), "Approve the survey design", accountable=ana)
    consulted = await study.item(human("3"), "Choose the interview panel")
    await study.role("item", consulted, "consulted", agent_id=ben.agent_id)
    other = await study.item(human("4"), "Pick the chart style")
    await study.role("item", other, "consulted", member_id=ana)
    informed = await study.item(human("5"), "Publish the summary")
    await study.role("item", informed, "informed", team_id=core)
    bens_run = await study.run(ben.member_id, ben.agent_id)
    owned = await study.step(bens_run, 1, "Compile the desk research")  # answers to the run's owner
    handed = await study.step(bens_run, 2, "Proofread the appendix", accountable=ana)
    anas_run = await study.run(ana, organization.agent_id)
    named = await study.step(anas_run, 1, "Validate the fee model", accountable=ben.member_id)
    asked = await study.step(anas_run, 2, "Weigh the survey responses")
    await study.role("step", asked, "consulted", member_id=ben.member_id)
    told = await study.step(anas_run, 3, "Send the draft to the sponsor")
    await study.role("step", told, "informed", agent_id=ben.agent_id)
    token = await issue(organization, member=ben)

    accountable, _ = await listed(application, token, role="accountable")
    consulting, _ = await listed(application, token, role="consulted")
    kept_informed, _ = await listed(application, token, role="informed")
    team_informed, _ = await listed(application, token, role="informed", holder=encode("team", core))

    assert accountable == [unit("1"), *in_run_order((bens_run, 1, owned), (anas_run, 1, named))]
    assert step_unit(handed) not in accountable
    assert consulting == [unit("3"), step_unit(asked)]
    assert kept_informed == [step_unit(told)]
    assert team_informed == [unit("5")]


async def test_a_unit_of_a_project_the_reader_cannot_see_never_appears(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    study = Study(application, organization, baton)
    ana, ben = organization.member_id, await add_member(baton, organization, "Ben")
    finance = await study.project("Finance")
    await study.item(human("1"), "Benchmark acquirer margins", member=ben.member_id)
    await study.item(human("2"), "Reconcile the finance ledger", project=finance, member=ben.member_id)
    hidden_run = await study.run(ana, organization.agent_id, project=finance)
    hidden = await study.step(hidden_run, 1, "Audit the cost model", member=ben.member_id)
    visible_run = await study.run(ana, organization.agent_id)
    visible = await study.step(visible_run, 1, "Desk research on processing costs", member=ben.member_id)
    bens, anas = await issue(organization, member=ben), await issue(organization)

    seen_by_ben, _ = await listed(application, bens, open="false")
    in_finance, _ = await listed(application, bens, project=encode("prj", finance))
    seen_by_admin, _ = await listed(application, anas, holder=encode("mbr", ben.member_id))

    assert seen_by_ben == [unit("1"), step_unit(visible)]
    assert in_finance == []
    assert seen_by_admin == [unit("1"), unit("2"), *in_run_order((hidden_run, 1, hidden), (visible_run, 1, visible))]


async def test_the_plan_and_project_filters_narrow_my_work(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    study = Study(application, organization, baton)
    ana, ben = organization.member_id, await add_member(baton, organization, "Ben")
    human_id, plan = await study.plan(await issue(organization), "EU card fee study")
    await study.item(human("1"), "Desk research on caps", member=ben.member_id, plan=plan)
    await study.item(human("2"), "Write the executive summary", member=ben.member_id)
    surveys = await study.run(ana, organization.agent_id, plan=plan)
    planned = await study.step(surveys, 1, "Survey acquirers", member=ben.member_id)
    await study.step(await study.run(ana, organization.agent_id), 1, "Survey issuers", member=ben.member_id)
    token = await issue(organization, member=ben)

    in_plan, _ = await listed(application, token, plan=human_id)
    in_project, _ = await listed(application, token, project=encode("prj", organization.project_id))

    assert in_plan == [unit("1"), step_unit(planned)]
    assert in_project[:2] == [unit("1"), unit("2")]
    assert len(in_project) == 4


async def test_my_work_as_of_a_past_moment_lists_what_i_held_then(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    study = Study(application, organization, baton)
    ana, ben = organization.member_id, await add_member(baton, organization, "Ben")
    item = await study.item(human("1"), "Estimate the market size", member=ben.member_id)
    then = await position(baton, organization)
    await study.sql(
        "UPDATE baton.work_items SET assignee_member_id = :a, version = version + 1 WHERE org_id = :o AND id = :i",
        a=ana,
        o=organization.id,
        i=item,
    )
    token = await issue(organization, member=ben)

    now, _ = await listed(application, token)
    past, answer = await listed(application, token, as_of=str(then))

    assert now == []
    assert past == [unit("1")]
    assert answer["headers"]["baton-journal-position"] == str(then)
    assert "baton-as-of" in answer["headers"]


async def limited_token(
    application: Running, org: Organization, project_id: uuid.UUID, *, member: Member | None = None
) -> str:
    """A device token limited to one project (``Token.project_ids``): ``member``'s, else the organization admin's."""
    secret = generate_token(TokenKind.DEVICE)
    member_id = member.member_id if member is not None else org.member_id
    device_id = member.device_id if member is not None else org.device_id

    async def add() -> None:
        now = await application.bean(DatabaseClock).now()
        token = new_token(
            org_id=org.id,
            token_id=uuid7(),
            secret=secret,
            scopes=served.AGENT_SCOPES,
            now=now,
            subject_member_id=member_id,
            device_id=device_id,
            project_ids=frozenset({project_id}),
        )
        await application.bean(TokenStore).add(token)

    await application.in_unit(org.id, member_id, add)
    return secret.plaintext


async def test_an_admin_token_limited_to_a_project_lists_that_projects_steps_only_as_it_lists_items(
    application: Running, organization: Organization, baton: Any
) -> None:
    study = Study(application, organization, baton)
    ana, pricing = organization.member_id, await study.project("Pricing")
    await study.item(human("here"), "Outline the report", member=ana)
    await study.item(human("there"), "Model the price points", member=ana, project=pricing)
    here = await study.step(await study.run(ana, organization.agent_id), 1, "Desk research", member=ana)
    elsewhere = await study.run(ana, organization.agent_id, project=pricing)
    await study.step(elsewhere, 1, "Chart the competitors' prices", member=ana)  # her own run, outside the limit
    token = await limited_token(application, organization, organization.project_id)

    units, _ = await listed(application, token)

    assert units == [unit("here"), step_unit(here)]


PLANS = re.compile(r"\bbaton\.plans(_history)?\b")
REQUESTS = re.compile(r"\bbaton\.requests(_history)?\b")


async def test_a_page_of_steps_reads_their_plans_and_open_take_requests_in_one_statement_each(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    study = Study(application, organization, baton)
    ana, ben = organization.member_id, await add_member(baton, organization, "Ben")
    token = await issue(organization)
    plans = [await study.plan(token, title) for title in ("Survey of card acquirers", "The fee report")]
    steps: dict[uuid.UUID, str] = {}
    for human_id, plan_id in plans:
        run = await study.run(ana, organization.agent_id, plan=plan_id)
        for number in (1, 2, 3):
            steps[await study.step(run, number, f"Section {number}", member=ben.member_id)] = human_id
    then = await position(baton, organization)
    cara, asked = await add_member(baton, organization, "Cara"), sorted(steps)[1]
    for kind, take_for, basis in (("take", "person", "accountable"), ("approval", None, None)):  # only the take counts
        await study.sql(
            "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
            "VALUES (:o, :t, 'note', :m, 'I know these sources', :salt, :c)",
            o=organization.id,
            t=(text_id := uuid7()),
            m=cara.member_id,
            salt=b"s" * 16,
            c=b"c" * 32,
        )
        await study.sql(
            "INSERT INTO baton.requests (org_id, id, kind, project_id, subject_ref, from_member_id, to_member_id, "
            "text_id, due_at, take_for, decider_basis, from_trust) VALUES (:o, :r, :k, :p, :s, :f, :a, :t, "
            "now() + interval '2 days', :take_for, :basis, 'console')",
            o=organization.id,
            r=uuid7(),
            k=kind,
            p=organization.project_id,
            s=step_unit(asked),
            f=cara.member_id,
            a=ana,
            t=text_id,
            take_for=take_for,
            basis=basis,
        )
    bens = await issue(organization, member=ben)

    with captured() as now:
        units, page = await listed(application, bens)
    with captured() as past:
        _, earlier = await listed(application, bens, as_of=str(then))

    assert units == [step_unit(step) for step in sorted(steps)]
    for answer in (page, earlier):
        assert [unit["plan"] for unit in answer["items"]] == [steps[step] for step in sorted(steps)]
    assert [unit["take_requests_open"] for unit in page["items"]] == [1 if s == asked else 0 for s in sorted(steps)]
    assert {unit["take_requests_open"] for unit in earlier["items"]} == {0}  # asked after that moment
    for sent in (now, past):
        assert len([sql for sql, _ in sent if PLANS.search(sql)]) == 1, [sql for sql, _ in sent if PLANS.search(sql)]
        assert len([sql for sql, _ in sent if REQUESTS.search(sql)]) == 1


async def test_an_unknown_holder_is_not_found_and_a_malformed_holder_or_role_is_refused(
    application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    token = await issue(organization)
    async with http(token) as client:
        unknown = await client.get(f"{application.url}/v1/assignments", params={"holder": encode("mbr", uuid7())})
        malformed = await client.get(f"{application.url}/v1/assignments", params={"holder": "everyone"})
        role = await client.get(f"{application.url}/v1/assignments", params={"role": "owner"})
    assert (unknown.status_code, unknown.json()["slug"]) == (404, "not-found")
    assert (malformed.status_code, malformed.json()["errors"][0]["pointer"]) == (422, "/query/holder")
    assert (role.status_code, role.json()["errors"][0]["pointer"]) == (422, "/query/role")


async def position(baton: Any, org: Organization) -> int:
    async with baton.connect() as connection:
        found = await connection.fetchval(
            "SELECT max(position) FROM baton.journal_transactions WHERE org_id = $1", org.id
        )
    return int(found)
