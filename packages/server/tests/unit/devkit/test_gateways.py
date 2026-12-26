"""The targets over the context APIs: what devkit wrote becomes the arguments each context's import entry point
takes (ADR 0015 and its amendment): section kinds, an initiative's goal and scope, named commands, dates, the
history per context, and the refusal of a session line that has no project."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pyfly.container import Provider

from baton_server.execution.application.api import ExecutionApi
from baton_server.identity.application.api import IdentityApi
from baton_server.identity.application.organization import MemberSummary
from baton_server.identity.domain.organization import MemberStatus
from baton_server.integration.devkit.appliers import RefusedError
from baton_server.integration.devkit.gateways import ContextImports, sections_of
from baton_server.integration.devkit.ports import Audience, History, Person, Scope, Target
from baton_server.knowledge.application.api import ImportHistory as KnowledgeHistory
from baton_server.knowledge.application.api import KnowledgeApi
from baton_server.portfolio.application.api import InitiativeAccess, PortfolioApi
from baton_server.portfolio.domain.projects import validate_commands
from baton_server.shared.kernel.principal import OrgRole
from baton_server.work.application.api import ImportedPlan, WorkApi
from baton_server.work.application.api import ImportHistory as WorkHistory
from packages.server.tests.unit.devkit.fakes import ANA_ID, BEN_ID, principal, provider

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
    assert sections_of(sections, {"Purpose": "purpose", "Links": "links"}, "note") == (
        [
            ("purpose", "Purpose", "Why."),
            ("other-next-steps", "Next steps", "Ship it."),
            ("other-next-steps-2", "Next  steps!", "Again."),
        ],
        (),
    )


async def test_sections_past_the_thirty_a_note_or_an_initiative_holds_are_left_out_and_reported() -> None:
    portfolio = Calls()
    sections = {f"Topic {n}": f"Text {n}." for n in range(1, 33)}
    note = await targets(portfolio=portfolio).note(target(), PROJECT, {"front": {}, "sections": sections})
    initiative = await targets(portfolio=portfolio).initiative(
        target(), {"slug": "checkout-revamp", "name": "Checkout", "sections": {"Goal": "Ship.", **sections}}, []
    )
    for call in ("import_note", "import_initiative"):
        kept = portfolio.calls[call]["sections"]
        assert [title for _, title, _ in kept] == [f"Topic {n}" for n in range(1, 31)]
    assert note.notes == ("the note's sections after the first 30 are not kept: Topic 31, Topic 32",)
    assert initiative.notes == ("the initiative's sections after the first 30 are not kept: Topic 31, Topic 32",)


async def test_a_note_sends_its_front_and_sections_with_the_due_date_as_a_date() -> None:
    portfolio = Calls()
    payload = {"front": {"status": "active", "due": "2026-12-31"}, "sections": {"Decisions and gotchas": "- one"}}
    await targets(portfolio=portfolio).note(target(), PROJECT, payload)
    call = portfolio.calls["import_note"]
    assert call["args"][1] == PROJECT
    assert call["front"] == {"status": "active", "due": "2026-12-31"}
    assert call["sections"] == [("decisions_gotchas", "Decisions and gotchas", "- one")]


async def test_an_initiative_s_goal_and_scope_are_its_fields_and_every_other_section_is_kept() -> None:
    portfolio = Calls()
    payload = {
        "slug": "checkout-revamp",
        "name": "Checkout",
        "status": "active",
        "sections": {
            "Goal": "One flow.",
            "Scope": "- In: payments\n- Out: mobile",
            "Current state": "Cards done.",
            "Workstreams": "### a",
            "Decisions and gotchas": "- the ledger wins",
            "Links": "- https://example.org",
            "Risks and open questions": "- provider",
            "Session log": "- generated",
        },
    }
    applied = await targets(portfolio=portfolio).initiative(target(), payload, [PROJECT])
    call = portfolio.calls["import_initiative"]
    assert (call["goal"], call["scope_in"], call["scope_out"]) == ("One flow.", "- In: payments\n- Out: mobile", None)
    assert call["project_ids"] == [PROJECT]
    assert call["sections"] == [
        ("current_state", "Current state", "Cards done."),
        ("other-workstreams", "Workstreams", "### a"),
        ("decisions_gotchas", "Decisions and gotchas", "- the ledger wins"),
        ("links", "Links", "- https://example.org"),
        ("other-risks-and-open-questions", "Risks and open questions", "- provider"),
    ]
    assert applied.notes == ()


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


ITEM: dict[str, Any] = {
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


async def test_an_item_carries_its_dates_and_work_s_own_history() -> None:
    work = Calls()
    await targets(work=work).item(target(), Scope(project_id=PROJECT), dict(ITEM), ANA_ID)
    call = work.calls["import_item"]
    assert (call["due_date"], call["created_at"], call["assignee_member_id"]) == (dt.date(2026, 12, 1), WHEN, ANA_ID)
    assert call["history"] == [WorkHistory(1, WHEN, ANA_ID, "create", "customers ask")]


@pytest.mark.parametrize(
    ("sent", "created"),
    [
        ("2026-11-19t10:00:00.1234567+02:00", WHEN.replace(microsecond=123456)),
        ("0001-01-01T00:00:00+23:59", None),
        ("2026-11-19T08:00:00", None),
    ],
    ids=["as-rfc-3339-allows", "before-year-one", "without-an-offset"],
)
async def test_an_imported_time_is_an_rfc_3339_time_and_one_that_names_no_moment_is_left_out(
    sent: str, created: dt.datetime | None
) -> None:
    work = Calls()
    await targets(work=work).item(target(), Scope(project_id=PROJECT), {**ITEM, "created": sent}, ANA_ID)
    assert work.calls["import_item"]["created_at"] == created


async def test_a_plan_s_approval_is_the_approver_s_and_its_text_the_original_member_s() -> None:
    work = Calls(answer=ImportedPlan(PROJECT))
    payload = {"path": "plans/globex/billing/a.md", "title": "A", "kind": "plan", "status": "approved", "version": 2}
    applied = await targets(work=work).plan(target(), Scope(project_id=PROJECT), payload, BEN_ID)
    call = work.calls["import_plan"]
    assert (call["status"], call["approved_by"], call["original_member"]) == ("approved", BEN_ID, ANA_ID)
    assert (applied.target_id, applied.notes) == (PROJECT, ())


async def test_a_plan_the_importer_may_not_supersede_is_named_in_the_report() -> None:
    work = Calls(answer=ImportedPlan(PROJECT, not_superseded="P-iabc00dddddd"))
    payload = {"path": "plans/globex/billing/b.md", "title": "B", "kind": "plan", "status": "draft", "version": 1}
    applied = await targets(work=work).plan(
        target(), Scope(project_id=PROJECT), {**payload, "supersedes": "P-iabc00dddddd"}, None
    )
    assert work.calls["import_plan"]["supersedes"] == "P-iabc00dddddd"
    assert (applied.target_id, applied.notes) == (
        PROJECT,
        ("P-iabc00dddddd is not superseded: only a maintainer of its project or initiative supersedes it",),
    )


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
    """AC-370 (in part: the session lines only): an initiative's session line is refused."""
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


async def test_people_are_former_when_deactivated_or_erased_and_unknown_ids_are_left_out() -> None:
    cara = uuid.uuid4()
    found = {
        ANA_ID: MemberSummary(ANA_ID, "Ana Lima", "ana", MemberStatus.ACTIVE),
        BEN_ID: MemberSummary(BEN_ID, "Ben Okafor", "ben", MemberStatus.DEACTIVATED),
        cara: MemberSummary(cara, "former member 1", "former-member-1", MemberStatus.ERASED),
    }
    identity = Calls(answer=found)
    people = await targets(identity=identity).people_named(principal().org_id, [ANA_ID, BEN_ID, cara])
    assert people == {
        ANA_ID: Person("Ana Lima"),
        BEN_ID: Person("Ben Okafor", former=True),
        cara: Person("former member 1", former=True),
    }
    assert identity.calls["members"]["args"] == (principal().org_id, [ANA_ID, BEN_ID, cara])


class Audiences:
    """The portfolio's and identity's reads the lesson reach makes: an initiative with two member projects."""

    def __init__(self) -> None:
        self.initiative, self.ledger = uuid.uuid4(), uuid.uuid4()
        self.asked: dict[str, Any] = {}

    async def initiatives(self, principal: Any) -> dict[uuid.UUID, Any]:
        return {self.initiative: InitiativeAccess(self.initiative, "checkout", True, frozenset({PROJECT, self.ledger}))}

    async def people_roles(self, org_id: uuid.UUID) -> dict[uuid.UUID, OrgRole]:
        return {ANA_ID: OrgRole.MEMBER, BEN_ID: OrgRole.MEMBER}

    async def audience(self, org_id: uuid.UUID, project_ids: Any, people: Any, *, organization: bool) -> Any:
        self.asked = {"projects": set(project_ids), "people": dict(people), "organization": organization}
        return frozenset({BEN_ID})

    async def projects(self, org_id: uuid.UUID, project_ids: Any) -> dict[uuid.UUID, Any]:
        named = {PROJECT: "Payments", self.ledger: "Ledger"}
        return {pid: SimpleNamespace(id=pid, name=named[pid]) for pid in project_ids}


async def test_the_lesson_reach_counts_an_initiatives_projects_and_the_importer() -> None:
    reads = Audiences()
    gateway = targets(portfolio=cast("Calls", reads), identity=cast("Calls", reads))
    audience = await gateway.lesson_audience(principal(), [Scope(initiative_id=reads.initiative), Scope(PROJECT)])
    assert reads.asked == {
        "projects": {PROJECT, reads.ledger},
        "people": {ANA_ID: OrgRole.MEMBER, BEN_ID: OrgRole.MEMBER},
        "organization": False,
    }
    assert audience == Audience(2, ("Ledger", "Payments"), False)  # Ben may see them, and Ana imports them
