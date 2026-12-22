"""The targets over the context APIs: what devkit wrote becomes the arguments each context's import entry point
takes (ADR 0015 and its amendment): section kinds, an initiative's goal and scope, named commands, dates, the
history per context, and the refusal of a session line that has no project."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from typing import Any, cast

import pytest
from pyfly.container import Provider

from baton_server.execution.application.api import ExecutionApi
from baton_server.identity.application.api import IdentityApi
from baton_server.integration.devkit.appliers import RefusedError
from baton_server.integration.devkit.gateways import ContextImports, sections_of
from baton_server.integration.devkit.ports import History, Scope, Target
from baton_server.knowledge.application.api import ImportHistory as KnowledgeHistory
from baton_server.knowledge.application.api import KnowledgeApi
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.portfolio.domain.projects import validate_commands
from baton_server.work.application.api import ImportHistory as WorkHistory
from baton_server.work.application.api import WorkApi
from packages.server.tests.unit.devkit.fakes import ANA_ID, principal, provider

PROJECT = uuid.UUID("01900000-0000-7000-8000-00000000c001")
WHEN = dt.datetime(2026, 11, 19, 8, 0, tzinfo=dt.UTC)


class Calls:
    """Any API: each call is recorded with its arguments and answers a fixed id (or ``answer``)."""

    def __init__(self, answer: Any = PROJECT) -> None:
        self.calls: dict[str, dict[str, Any]] = {}
        self.answer = answer

    def __getattr__(self, name: str) -> Any:
        async def call(*args: Any, **kwargs: Any) -> Any:
            self.calls[name] = {"args": args, **kwargs}
            return self.answer

        return call


def targets(**apis: Calls) -> ContextImports:
    def lazy(name: str) -> Provider[Any]:
        return provider(apis.get(name, Calls()))

    return ContextImports(
        cast("Provider[IdentityApi]", lazy("identity")),
        cast("Provider[PortfolioApi]", lazy("portfolio")),
        cast("Provider[WorkApi]", lazy("work")),
        cast("Provider[KnowledgeApi]", lazy("knowledge")),
        cast("Provider[ExecutionApi]", lazy("execution")),
    )


def target(**extra: Any) -> Target:
    history = (History(1, WHEN, ANA_ID, "create", "customers ask"),)
    return Target(principal(), uuid.uuid4(), "item:T-iabc00aaaaaa", 3, WHEN, ANA_ID, extra.get("history", history))


def test_sections_keep_their_kind_or_become_other_with_a_slug_of_their_title() -> None:
    sections: Mapping[str, str] = {
        "Purpose": "Why.",
        "Next steps": "Ship it.",
        "Next  steps!": "Again.",
        "Tasks": "- generated",
        "Links": "",
    }
    assert sections_of(sections, {"Purpose": "purpose", "Links": "links"}) == [
        ("purpose", "Purpose", "Why."),
        ("other-next-steps", "Next steps", "Ship it."),
        ("other-next-steps-2", "Next  steps!", "Again."),
    ]


async def test_a_note_sends_its_front_and_sections_with_the_due_date_as_a_date() -> None:
    portfolio = Calls()
    payload = {"front": {"status": "active", "due": "2026-12-31"}, "sections": {"Decisions and gotchas": "- one"}}
    await targets(portfolio=portfolio).note(target(), PROJECT, payload)
    call = portfolio.calls["import_note"]
    assert call["args"][1] == PROJECT
    assert call["front"] == {"status": "active", "due": "2026-12-31"}
    assert call["sections"] == [("decisions_gotchas", "Decisions and gotchas", "- one")]


async def test_an_initiative_s_goal_and_scope_are_its_fields_and_the_rest_its_sections() -> None:
    portfolio = Calls()
    payload = {
        "slug": "checkout-revamp",
        "name": "Checkout",
        "status": "active",
        "sections": {
            "Goal": "One flow.",
            "Scope": "- In: payments\n- Out: mobile",
            "Workstreams": "### a",
            "Risks and open questions": "- provider",
        },
    }
    applied = await targets(portfolio=portfolio).initiative(target(), payload, [PROJECT])
    call = portfolio.calls["import_initiative"]
    assert (call["goal"], call["scope_in"], call["scope_out"]) == ("One flow.", "- In: payments\n- Out: mobile", None)
    assert call["project_ids"] == [PROJECT]
    assert call["sections"] == []
    assert applied.notes == (
        "the initiative section “Workstreams” is not kept yet",
        "the initiative section “Risks and open questions” is not kept yet",
    )


async def test_a_project_s_command_lines_become_named_commands_the_portfolio_accepts() -> None:
    portfolio = Calls()
    payload = {"key": "globex/billing", "name": "billing", "commands": ["uv sync", "", "uv run pytest"]}
    applied = await targets(portfolio=portfolio).project(target(), payload)
    commands = portfolio.calls["import_project"]["commands"]
    assert commands == {"devkit_1": "uv sync", "devkit_2": "uv run pytest"}
    assert validate_commands(commands) == commands
    assert applied.notes == ()


async def test_command_lines_past_the_portfolio_s_limits_are_left_out_and_reported() -> None:
    portfolio = Calls()
    lines = [f"make step{n}" for n in range(1, 32)]
    lines.insert(2, "x" * 1001)
    payload = {"key": "globex/billing", "name": "billing", "commands": lines}
    applied = await targets(portfolio=portfolio).project(target(), payload)
    commands = portfolio.calls["import_project"]["commands"]
    assert validate_commands(commands) == commands
    assert list(commands.values()) == [f"make step{n}" for n in range(1, 31)]
    assert (commands["devkit_1"], commands["devkit_30"]) == ("make step1", "make step30")
    assert applied.notes == (
        "the project's command 3 is longer than 1000 characters and is not kept",
        "the project's commands after the first 30 are not kept",
    )


async def test_an_item_carries_its_dates_and_work_s_own_history() -> None:
    work = Calls()
    payload = {
        "human_id": "T-iabc00aaaaaa",
        "type": "task",
        "title": "t",
        "state": "in_progress",
        "bucket": "now",
        "priority": "high",
        "due": "2026-12-01",
        "version": 3,
        "created": "2026-11-19T08:00:00Z",
        "updated": "2026-11-20T09:00:00Z",
        "links": ["I-checkout"],
        "body": "b",
    }
    await targets(work=work).item(target(), Scope(project_id=PROJECT), payload, ANA_ID)
    call = work.calls["import_item"]
    assert (call["due_date"], call["created_at"], call["assignee_member_id"]) == (dt.date(2026, 12, 1), WHEN, ANA_ID)
    assert call["history"] == [WorkHistory(1, WHEN, ANA_ID, "create", "customers ask")]


async def test_a_lesson_answers_whether_it_was_stored_confirmed() -> None:
    knowledge = Calls(answer=(PROJECT, True))
    payload = {
        "human_id": "L-iabc00hhhhhh",
        "title": "t",
        "kind": "process",
        "severity": "high",
        "status": "retired",
        "archived": True,
        "agent_authored": False,
        "anchors": {"files": ["a/**"]},
        "sections": {"Fix": "x"},
        "first_seen": "2026-10-01",
        "version": 3,
    }
    applied = await targets(knowledge=knowledge).lesson(target(), Scope(), payload, ANA_ID)
    call = knowledge.calls["import_lesson"]
    assert (applied.target_id, applied.confirmed) == (PROJECT, True)
    assert (call["scope_kind"], call["first_seen"], call["archived"]) == ("global", dt.date(2026, 10, 1), True)
    assert call["history"] == [KnowledgeHistory(1, WHEN, ANA_ID, "create", "customers ask")]


async def test_a_policy_with_the_current_document_is_unchanged() -> None:
    portfolio = Calls(answer=(PROJECT, False))
    applied = await targets(portfolio=portfolio).delivery_policy(
        target(), Scope(project_id=PROJECT), {"document": {"versioning": "calver"}}
    )
    assert applied.outcome == "unchanged"


async def test_a_policy_keeps_devkit_s_version_number() -> None:
    portfolio = Calls(answer=(PROJECT, True))
    await targets(portfolio=portfolio).delivery_policy(target(), Scope(project_id=PROJECT), {"document": {}})
    assert portfolio.calls["import_delivery_policy"]["source_version"] == 3


async def test_a_session_line_of_an_initiative_is_refused() -> None:
    with pytest.raises(RefusedError):
        await targets().session_line(target(), Scope(initiative_id=PROJECT), {"text": "kickoff"})


async def test_identities_map_through_the_identity_api() -> None:
    class Found:
        member_id, device_id, placeholder = ANA_ID, PROJECT, False

    identity = Calls(answer={"ana@m-a1b2c3d4": Found()})
    resolved = await targets(identity=identity).identities(
        principal(), ["ana@m-a1b2c3d4"], {"ana@m-a1b2c3d4": {"member": "mbr_x", "device_name": "ana-mbp"}}
    )
    mapping = identity.calls["resolve_import_identities"]["args"][2]["ana@m-a1b2c3d4"]
    assert (mapping.member, mapping.device_name) == ("mbr_x", "ana-mbp")
    assert resolved["ana@m-a1b2c3d4"].member_id == ANA_ID
