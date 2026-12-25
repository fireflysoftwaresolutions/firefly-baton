"""A run with no item starts in a plan over REST (``startRun``'s ``plan``, R26.9), through the running server on
PostgreSQL 17: Ana's desk research for the plan's study is a run of its own, not a playbook's, and it belongs to the
plan from its start, so the plan's work lists its steps and those steps answer to the plan's default accountable
(ADR 0044 decision 3)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import MODERN, connected, http
from packages.server.tests.mcp.test_playbook_runs import body, market_study, session_in
from packages.server.tests.mcp.test_who_does_what import join_team, new_plan, session_of

pytestmark = pytest.mark.asyncio(loop_scope="module")

STEPS = [{"name": "Collect the price lists"}, {"name": "Compare the fees"}]


async def started_in(application: Running, token: str, org: Organization, session: str, plan: str) -> Any:
    """``POST /v1/runs`` with the plan, as ``baton run start --plan P-…`` sends it."""
    async with http(token) as rest:
        return await rest.post(
            f"{application.url}/v1/runs",
            json={
                "goal": "Compare the card fees of the five largest EU markets",
                "plan": plan,
                "project": encode("prj", org.project_id),
                "session": session,
                "steps": STEPS,
            },
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )


async def test_a_run_without_an_item_starts_in_the_plan_named_and_the_plan_lists_its_steps(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    await join_team(baton, organization)
    token = await issue(organization)
    plan = await new_plan(application, token, organization, "EU card fee study")
    async with connected(application.url, token, MODERN) as client:
        session = await session_in(client, organization)
        started = await started_in(application, token, organization, session, plan)
        assert started.status_code == 201, started.text
        run = started.json()
        work = body(await client.call_tool("baton_plan_work", {"plan": plan}))
    assert run["item"] is None
    assert work["runs"] == [run["id"]]
    listed = [(unit["kind"], unit["title"]) for unit in work["units"]]
    assert listed == [("step", "Collect the price lists"), ("step", "Compare the fees")]


async def test_the_steps_of_a_run_started_in_a_plan_over_rest_answer_to_the_plans_default_accountable(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """Ana's plan names Ben its default accountable, so each step of the run she starts in it answers to Ben, not to
    her as the run's owner."""
    await join_team(baton, organization)
    ben = await add_member(baton, organization, "Ben")
    token = await issue(organization)
    plan = await new_plan(application, token, organization, "EU card fee follow-up")
    async with http(token) as rest:
        settings = await rest.patch(
            f"{application.url}/v1/plans/{plan}/settings",
            json={"default_accountable": encode("mbr", ben.member_id), "base_version": 1},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
    assert settings.status_code == 200, settings.text
    async with connected(application.url, token, MODERN) as client:
        session = await session_in(client, organization)
    started = await started_in(application, token, organization, session, plan)
    assert started.status_code == 201, started.text
    accountable = [step["accountable"]["id"] for step in started.json()["steps"]]
    assert accountable == [encode("mbr", ben.member_id)] * 2


NO_PLAN_KEY = "no plan key"


async def plans_read(application: Running, token: str, client: Any, run: dict[str, Any], session: str) -> list[Any]:
    """The run's ``plan`` as each read answers it: the start's own answer, ``getRun``, ``listRuns`` of its session
    and ``baton_run``."""
    async with http(token) as rest:
        read = await rest.get(f"{application.url}/v1/runs/{run['id']}")
        listed = await rest.get(f"{application.url}/v1/runs", params={"session": session})
    assert read.status_code == 200, read.text
    assert listed.status_code == 200, listed.text
    same = [item for item in listed.json()["items"] if item["id"] == run["id"]]
    tool = body(await client.call_tool("baton_run", {"run": run["id"]}))
    return [found.get("plan", NO_PLAN_KEY) for found in (run, read.json(), *same, tool)]


async def test_every_read_of_a_run_started_in_a_plan_names_the_plan(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """Ana's desk research started in her study's plan: its start's answer, the run's read, the session's run list
    and ``baton_run`` each name that plan, as the plan's work lists the run."""
    await join_team(baton, organization)
    token = await issue(organization)
    plan = await new_plan(application, token, organization, "EU card fee survey")
    async with connected(application.url, token, MODERN) as client:
        session = await session_in(client, organization)
        started = await started_in(application, token, organization, session, plan)
        assert started.status_code == 201, started.text
        plans = await plans_read(application, token, client, started.json(), session)
    assert plans == [plan] * 4


async def test_every_read_of_a_playbook_run_names_its_plan_and_a_run_in_no_plan_names_none(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """A market study started in a plan names it wherever the run is read; one started in no plan reads null."""
    await join_team(baton, organization)
    token = await issue(organization)
    plan = await new_plan(application, token, organization, "EU e-bike study")
    async with connected(application.url, token, MODERN) as client:
        session = await session_in(client, organization)
        async with http(token) as rest:
            started = await rest.post(
                f"{application.url}/v1/playbooks/baton/market-research:start",
                json={
                    "project": encode("prj", organization.project_id),
                    "session": session,
                    "plan": plan,
                    "inputs": {"question": "Which EU markets buy the most e-bikes?"},
                },
                headers={"Idempotency-Key": uuid.uuid4().hex},
            )
        assert started.status_code == 201, started.text
        in_plan = await plans_read(application, token, client, started.json(), session)
        other = await session_in(client, organization)
        free = await market_study(client, organization, other)
        in_none = await plans_read(application, token, client, free, other)
    assert in_plan == [plan] * 4
    assert in_none == [None] * 4


async def test_a_run_in_no_project_does_not_start_in_a_plan_and_nothing_is_stored(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """A plan's runs work in its projects: from a session in no project, with no project named, the start answers
    422 at ``/project`` and the session keeps no run."""
    await join_team(baton, organization)
    token = await issue(organization)
    plan = await new_plan(application, token, organization, "EU card fee rerun")
    async with connected(application.url, token, MODERN) as client:
        session = await session_of(client)
    async with http(token) as rest:
        started = await rest.post(
            f"{application.url}/v1/runs",
            json={"goal": "Compare the card fees again", "plan": plan, "session": session},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        runs = await rest.get(f"{application.url}/v1/runs", params={"session": session})
    assert started.status_code == 422, started.text
    assert started.json()["errors"] == [{"pointer": "/project", "message": "required with plan"}]
    assert runs.json()["items"] == []
