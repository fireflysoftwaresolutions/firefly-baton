"""The devkit importer's portfolio entry points (ADR 0015, D67): upserts keyed by the devkit key in the importer's
unit, journaled with trust ``imported`` and the original time and member, nothing written when nothing changed."""

import dataclasses
import datetime as dt
import uuid
from typing import Any

import pytest

from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import Entry
from baton_server.portfolio.application.api import ImportHistory, PortfolioApi
from baton_server.portfolio.application.milestones import MilestoneService
from baton_server.portfolio.domain.notes import SectionName
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainKind
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope
from packages.server.tests.unit.portfolio.fakes import MemoryMilestones
from packages.server.tests.unit.portfolio.test_portfolio_services import (
    ANA,
    BEN,
    CARL,
    PAYMENTS_TEAM,
    Harness,
    principal,
)

WHEN = dt.datetime(2026, 11, 7, 19, 53, 1, tzinfo=dt.UTC)
WHEN_TEXT = "2026-11-07T19:53:01.000000Z"


def importer(*, scopes: frozenset[Scope] = frozenset({Scope.IMPORT}), member: uuid.UUID = ANA) -> Principal:
    return dataclasses.replace(principal(member, scopes=scopes), trust=TrustLevel.IMPORTED)


@pytest.fixture
def harness() -> Harness:
    return Harness()


@pytest.fixture
def api(harness: Harness) -> PortfolioApi:
    return PortfolioApi(harness.service)


async def project(api: PortfolioApi, by: uuid.UUID = ANA, **changes: Any) -> uuid.UUID:
    fields: dict[str, Any] = {
        "key": "acme/payments",
        "name": "Payments",
        "remote_url": "git@github.com:acme/payments.git",
        "default_branch": "main",
        "stack": ["python"],
        "commands": {"test": "uv run pytest"},
        "tags": ["core"],
        "original_time": WHEN,
        "original_member": BEN,
    }
    fields.update(changes)
    return await api.import_project(importer(member=by), **fields)


# -- projects --------------------------------------------------------------------------------------------------------


async def test_an_imported_project_is_created_in_the_default_team_with_its_provenance(
    harness: Harness, api: PortfolioApi
) -> None:
    project_id = await project(api)
    stored = harness.projects.rows[project_id]
    assert (stored.key, stored.team_id, stored.imported, stored.stack, stored.commands) == (
        "acme/payments",
        PAYMENTS_TEAM,
        True,
        ["python"],
        {"test": "uv run pytest"},
    )
    (entry,) = harness.entries("project.registered")
    assert entry.attribution.trust is TrustLevel.IMPORTED
    assert (entry.payload["original_time"], entry.payload["original_member"]) == (WHEN_TEXT, str(BEN))


async def test_the_member_who_imports_a_project_maintains_it_and_an_import_again_grants_nothing_more(
    harness: Harness, api: PortfolioApi
) -> None:
    """AC-360: the member who runs the import maintains each project it imports."""
    project_id = await project(api, by=CARL)  # Carl leads another team, so the default team gives him nothing
    await project(api, by=CARL)
    own = await project(api, by=ANA, key="acme/ledger", name="Ledger")  # Ana leads the default team already
    roles = await api.roles(principal(CARL))
    assert (roles[project_id], (await api.roles(principal(ANA)))[own]) == (ProjectRole.MAINTAINER,) * 2
    (granted,) = harness.entries("project.grant_set")
    assert (granted.payload["member"], granted.payload["role"], granted.payload["original_member"]) == (
        str(CARL),
        "maintainer",
        str(BEN),
    )
    [stored] = await harness.service.grants(principal(CARL), project_id)
    assert stored.reason is not None
    assert stored.reason.text == "Imported from a devkit handoff repository."


async def test_importing_a_project_again_updates_it_in_place_and_only_when_it_changed(
    harness: Harness, api: PortfolioApi
) -> None:
    first = await project(api)
    second = await project(api, name="Payments core", stack=["python", "postgres"])
    assert second == first
    stored = harness.projects.rows[first]
    assert (stored.name, stored.stack, stored.version) == ("Payments core", ["python", "postgres"], 2)
    (changed,) = harness.entries("project.changed")
    assert changed.payload["changed"] == ["name", "stack"]
    assert changed.payload["original_member"] == str(BEN)
    assert await project(api, name="Payments core", stack=["python", "postgres"]) == first
    assert len(harness.entries("project.changed")) == 1


async def test_imports_need_the_import_scope(api: PortfolioApi) -> None:
    with pytest.raises(Forbidden) as raised:
        await api.import_project(
            importer(scopes=frozenset({Scope.WORK})),
            key="acme/payments",
            name="Payments",
            remote_url=None,
            default_branch=None,
            stack=[],
            commands={},
            tags=[],
            original_time=None,
            original_member=None,
        )
    assert raised.value.slug is ProblemType.INSUFFICIENT_SCOPE


async def test_projects_and_initiatives_are_found_by_their_devkit_keys(api: PortfolioApi) -> None:
    project_id = await project(api)
    assert await api.project_ids_by_key(importer(), ["acme/payments", "acme/unknown"]) == {"acme/payments": project_id}
    initiative_id = await api.import_initiative(
        importer(),
        slug="checkout",
        name="Checkout",
        status="active",
        project_ids=[project_id],
        goal=None,
        scope_in=None,
        scope_out=None,
        sections=[],
        original_time=None,
        original_member=None,
    )
    assert await api.initiative_ids_by_slug(importer(), ["checkout", "nope"]) == {"checkout": initiative_id}


# -- notes -----------------------------------------------------------------------------------------------------------


async def test_a_note_import_sets_the_front_matter_and_writes_sections_only_when_they_differ(
    harness: Harness, api: PortfolioApi
) -> None:
    project_id = await project(api)
    front = {"status": "paused", "priority": "high", "milestone": "M2", "due": "2027-01-15"}
    sections = [("purpose", "Purpose", "Take payments."), ("current_state", "Current state", "Stable.")]
    assert (
        await api.import_note(
            importer(), project_id, front=front, sections=sections, original_time=WHEN, original_member=BEN
        )
        == project_id
    )
    stored = harness.projects.rows[project_id]
    assert (stored.status.value, stored.priority.value, stored.milestone, stored.due_date) == (
        "paused",
        "high",
        "M2",
        dt.date(2027, 1, 15),
    )
    written = harness.entries("note.section_changed")
    assert [(e.payload["section"], e.payload["version"], e.payload["original_time"]) for e in written] == [
        ("purpose", 1, WHEN_TEXT),
        ("current_state", 1, WHEN_TEXT),
    ]
    again = [("purpose", "Purpose", "Take payments."), ("current_state", "Current state", "Stable, two PSPs.")]
    await api.import_note(importer(), project_id, front=front, sections=again, original_time=WHEN, original_member=BEN)
    assert [(e.payload["section"], e.payload["version"]) for e in harness.entries("note.section_changed")][2:] == [
        ("current_state", 2)
    ]
    assert len(harness.entries("project.changed")) == 1
    current = harness.notes.rows[(project_id, SectionName.CURRENT_STATE.value)]
    assert (current.text.text, current.updated_by and current.updated_by.trust) == (
        "Stable, two PSPs.",
        TrustLevel.IMPORTED,
    )


async def test_a_note_imports_milestone_finds_or_creates_the_open_milestone_of_that_name(harness: Harness) -> None:
    """ADR 0045 decision 4: the devkit note's ``milestone`` names a milestone record of the project, found again by
    its name on a later import rather than added twice."""
    milestones = MemoryMilestones()
    service = MilestoneService(
        harness.projects, harness.service.access, harness.journal, harness.clock, milestones=milestones
    )
    api = PortfolioApi(harness.service, milestones=service)
    project_id = await project(api)
    for _ in range(2):
        await api.import_note(
            importer(), project_id, front={"milestone": "M2"}, sections=[], original_time=WHEN, original_member=BEN
        )

    assert [(m.project_id, m.name, m.state.value) for m in milestones.rows.values()] == [(project_id, "M2", "open")]
    assert len(harness.entries("milestone.created")) == 1


async def test_sections_of_kind_other_import_under_keys_from_their_titles(harness: Harness, api: PortfolioApi) -> None:
    project_id = await project(api)
    sections = [
        ("other", "Risks & questions", "Late PSP sandbox."),
        ("other", "Risks: questions", "Rounding."),
        ("purpose", "Purpose", "Take payments."),
    ]
    await api.import_note(importer(), project_id, front={}, sections=sections, original_time=WHEN, original_member=BEN)
    keys = [(key, row.title, row.text.text) for (pid, key), row in harness.notes.rows.items() if pid == project_id]
    assert keys == [
        ("other-risks-questions", "Risks & questions", "Late PSP sandbox."),
        ("other-risks-questions-2", "Risks: questions", "Rounding."),
        ("purpose", None, "Take payments."),
    ]
    titled = [e.payload["title"] for e in harness.entries("note.section_changed")]
    assert titled == ["Risks & questions", "Risks: questions", None]
    again = [
        ("other", "Risks: questions", "Rounding to the cent."),
        ("other", "Risks & questions", "Late PSP sandbox."),
    ]
    await api.import_note(importer(), project_id, front={}, sections=again, original_time=WHEN, original_member=BEN)
    changed = [(e.payload["section"], e.payload["version"]) for e in harness.entries("note.section_changed")][3:]
    assert changed == [("other-risks-questions-2", 2)]


async def test_a_note_section_of_a_kind_the_contract_does_not_list_is_refused(api: PortfolioApi) -> None:
    project_id = await project(api)
    with pytest.raises(ValidationFailed) as raised:
        await api.import_note(
            importer(),
            project_id,
            front={},
            sections=[("purpose", "Purpose", "x"), ("tasks", "Tasks", "- [ ] x")],
            original_time=None,
            original_member=None,
        )
    assert raised.value.extensions["errors"][0]["pointer"] == "/sections/1/kind"


async def test_a_note_of_an_unknown_project_is_not_found(api: PortfolioApi) -> None:
    with pytest.raises(NotFound):
        await api.import_note(importer(), uuid.uuid4(), front={}, sections=[], original_time=None, original_member=None)


# -- initiatives -----------------------------------------------------------------------------------------------------


async def test_an_initiative_import_creates_then_updates_with_its_member_projects(
    harness: Harness, api: PortfolioApi
) -> None:
    payments = await project(api)
    web = await project(api, key="acme/web", name="Web")
    initiative_id = await api.import_initiative(
        importer(),
        slug="checkout",
        name="Checkout",
        status="active",
        project_ids=[payments],
        goal="One checkout.",
        scope_in="Cards",
        scope_out="Wallets",
        sections=[("current_state", "Current state", "Designing.")],
        original_time=WHEN,
        original_member=BEN,
    )
    initiative = harness.initiatives.rows[initiative_id]
    assert (
        initiative.imported,
        initiative.goal and initiative.goal.text,
        initiative.current_state and initiative.current_state.text,
    ) == (
        True,
        "One checkout.",
        "Designing.",
    )
    (created,) = harness.entries("initiative.created")
    assert (created.payload["original_time"], created.attribution.trust) == (WHEN_TEXT, TrustLevel.IMPORTED)
    again = await api.import_initiative(
        importer(),
        slug="checkout",
        name="Checkout v2",
        status="paused",
        project_ids=[payments, web],
        goal="One checkout.",
        scope_in="Cards",
        scope_out="Wallets",
        sections=[("current_state", "Current state", "Designing.")],
        original_time=WHEN,
        original_member=BEN,
    )
    assert again == initiative_id
    (changed,) = harness.entries("initiative.changed")
    assert (changed.payload["changed"], changed.payload["status"], changed.payload["original_member"]) == (
        ["name", "status"],
        "paused",
        str(BEN),
    )
    joined = [e.payload["project"] for e in harness.entries("initiative.project_joined")]
    assert joined == [str(payments), str(web)]
    await api.import_initiative(
        importer(),
        slug="checkout",
        name="Checkout v2",
        status="paused",
        project_ids=[payments, web],
        goal="One checkout.",
        scope_in="Cards",
        scope_out="Wallets",
        sections=[("current_state", "Current state", "Designing.")],
        original_time=WHEN,
        original_member=BEN,
    )
    assert len(harness.entries("initiative.changed")) == 1


async def test_an_initiative_section_of_a_kind_only_a_note_has_is_refused(api: PortfolioApi) -> None:
    payments = await project(api)
    with pytest.raises(ValidationFailed) as raised:
        await api.import_initiative(
            importer(),
            slug="checkout",
            name="Checkout",
            status="active",
            project_ids=[payments],
            goal=None,
            scope_in=None,
            scope_out=None,
            sections=[("current_state", "Current state", "x"), ("purpose", "Purpose", "Take payments.")],
            original_time=None,
            original_member=None,
        )
    assert raised.value.extensions["errors"][0]["pointer"] == "/sections/1/kind"


async def test_an_initiatives_other_sections_import_as_its_sections_as_their_original_member_wrote_them(
    harness: Harness, api: PortfolioApi
) -> None:
    payments = await project(api)
    sections = [
        ("current_state", "Current state", "Designing."),
        ("decisions_gotchas", "Decisions and gotchas", "Cards first."),
        ("links", "Links", "- [Board](https://example.org/board)"),
        ("other-workstreams", "Workstreams", "Payments and web."),
    ]

    async def imported(kept: list[tuple[str, str, str]]) -> uuid.UUID:
        return await api.import_initiative(
            importer(), slug="checkout", name="Checkout", status="active", project_ids=[payments], goal=None,
            scope_in=None, scope_out=None, sections=kept, original_time=WHEN, original_member=BEN,
        )  # fmt: skip

    initiative_id = await imported(sections)
    initiative = harness.initiatives.rows[initiative_id]
    assert initiative.current_state is not None
    assert initiative.current_state.text == "Designing."
    kept = await harness.initiatives.sections(initiative.org_id, initiative_id)
    assert [(s.section.value, s.title, s.text.text, s.text.author_member_id, s.version) for s in kept] == [
        ("decisions_gotchas", None, "Cards first.", BEN, 1),
        ("links", None, "- [Board](https://example.org/board)", BEN, 1),
        ("other-workstreams", "Workstreams", "Payments and web.", BEN, 1),
    ]
    assert {s.updated_by.trust if s.updated_by else None for s in kept} == {TrustLevel.IMPORTED}
    written = harness.entries("initiative.section_changed")
    assert [(e.payload["section"], e.payload["original_member"], e.attribution.member_id) for e in written] == [
        ("decisions_gotchas", str(BEN), ANA),
        ("links", str(BEN), ANA),
        ("other-workstreams", str(BEN), ANA),
    ]
    assert await imported(sections) == initiative_id
    assert len(harness.entries("initiative.section_changed")) == 3
    await imported(
        [*sections[:1], ("decisions_gotchas", "Decisions and gotchas", "Cards, then wallets."), *sections[2:]]
    )
    assert [(e.payload["section"], e.payload["version"]) for e in harness.entries("initiative.section_changed")][
        3:
    ] == [("decisions_gotchas", 2)]


async def test_a_note_section_of_kind_other_as_the_importer_sends_it_keeps_the_key_of_its_title(
    harness: Harness, api: PortfolioApi
) -> None:
    project_id = await project(api)
    sections = [("other-risks-and-questions", "Risks & questions", "Late PSP sandbox.")]
    await api.import_note(importer(), project_id, front={}, sections=sections, original_time=WHEN, original_member=BEN)
    keys = [(key, row.title) for (pid, key), row in harness.notes.rows.items() if pid == project_id]
    assert keys == [("other-risks-questions", "Risks & questions")]


# -- delivery policies -----------------------------------------------------------------------------------------------


async def test_a_delivery_policy_is_a_new_version_only_when_its_document_changed(
    harness: Harness, api: PortfolioApi
) -> None:
    project_id = await project(api)
    history = [ImportHistory(1, WHEN, BEN, "created", "Release from main every Friday.")]
    first, written = await api.import_delivery_policy(
        importer(),
        {"versioning": "calver"},
        project_id=project_id,
        original_time=WHEN,
        original_member=BEN,
        history=history,
    )
    assert written is True
    same, again = await api.import_delivery_policy(
        importer(),
        {"versioning": "calver"},
        project_id=project_id,
        original_time=WHEN,
        original_member=BEN,
        history=history,
    )
    assert (same, again) == (first, False)
    revised = [*history, ImportHistory(2, WHEN, BEN, "changed versioning", "SemVer for the SDK consumers.")]
    second, changed = await api.import_delivery_policy(
        importer(),
        {"versioning": "semver"},
        project_id=project_id,
        original_time=WHEN,
        original_member=BEN,
        history=revised,
    )
    assert changed is True
    assert second != first
    entries = harness.entries("delivery_policy.revised")
    assert [(e.payload["version"], e.payload["original_member"]) for e in entries] == [(1, str(BEN)), (2, str(BEN))]
    latest = harness.delivery.rows[-1]
    assert (latest.imported, latest.reason and latest.reason.text) == (True, "SemVer for the SDK consumers.")


async def test_an_imported_delivery_policy_keeps_its_devkit_version_and_never_goes_back(
    harness: Harness, api: PortfolioApi
) -> None:
    project_id = await project(api)

    async def imported(document: dict[str, str], version: int) -> None:
        await api.import_delivery_policy(
            importer(), document, project_id=project_id, original_time=WHEN, original_member=BEN, source_version=version
        )

    await imported({"versioning": "calver"}, 2)
    await imported({"versioning": "semver"}, 5)
    await imported({"versioning": "calver", "test_gate": "full"}, 3)  # an older devkit version comes after
    assert [policy.version for policy in harness.delivery.rows] == [2, 5, 6]
    entries = harness.entries("delivery_policy.revised")
    assert [entry.payload["version"] for entry in entries] == [2, 5, 6]


# -- authors of imported texts --------------------------------------------------------------------------------------


def text_authors(harness: Harness, entry: Entry) -> dict[str, uuid.UUID | None]:
    return {field: harness.memory.texts[text_id].author_member_id for field, text_id, _ in entry.text_refs}


async def test_imported_note_and_initiative_texts_name_who_wrote_them_or_nobody(
    harness: Harness, api: PortfolioApi
) -> None:
    project_id = await project(api)
    for text, member in (("Take payments.", BEN), ("Take card payments.", None)):
        await api.import_note(
            importer(), project_id, front={}, sections=[("purpose", "Purpose", text)], original_time=WHEN,
            original_member=member,
        )  # fmt: skip
    assert [text_authors(harness, e) for e in harness.entries("note.section_changed")] == [
        {"text": BEN},
        {"text": None},
    ]
    for goal, member in (("One checkout.", BEN), ("One checkout for every shop.", None)):
        await api.import_initiative(
            importer(), slug="checkout", name="Checkout", status="active", project_ids=[project_id], goal=goal,
            scope_in=None, scope_out=None, sections=[], original_time=WHEN, original_member=member,
        )  # fmt: skip
    (created,) = harness.entries("initiative.created")
    (changed,) = harness.entries("initiative.changed")
    assert text_authors(harness, created) == {"goal": BEN}
    assert text_authors(harness, changed) == {"reason": None, "goal": None}  # baton composed the reason (D372)
    assert (changed.attribution.member_id, changed.attribution.trust) == (ANA, TrustLevel.IMPORTED)


async def test_an_imported_delivery_policys_reason_names_its_changelog_entrys_member(
    harness: Harness, api: PortfolioApi
) -> None:
    project_id = await project(api)
    history = [ImportHistory(1, WHEN, CARL, "created", "Release from main every Friday.")]
    await api.import_delivery_policy(
        importer(), {"versioning": "calver"}, project_id=project_id, original_time=WHEN, original_member=BEN,
        history=history,
    )  # fmt: skip
    await api.import_delivery_policy(
        importer(), {"versioning": "semver"}, project_id=project_id, original_time=WHEN, original_member=BEN
    )
    entries = harness.entries("delivery_policy.revised")
    assert [text_authors(harness, e) for e in entries] == [{"reason": CARL}, {"reason": None}]


# -- operations ------------------------------------------------------------------------------------------------------


async def test_a_reported_operation_answers_its_entry_and_names_the_original_member(
    harness: Harness, api: PortfolioApi
) -> None:
    entry_id = await api.report_operation(
        importer(), kind="worktree_removed", target="feat/x", project_id=None, at=WHEN, original_member=BEN
    )
    (entry,) = harness.entries("operation.reported")
    assert entry.id == entry_id
    assert harness.memory.chain_refs[entry.chain_id].kind is ChainKind.ORGANIZATION
    assert entry.payload == {"kind": "worktree_removed", "target": "feat/x", "original_member": str(BEN)}
