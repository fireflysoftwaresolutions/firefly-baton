"""An initiative's authored sections its fields do not hold (D130, D131): decisions and gotchas, links and those of
kind other, each written against the version read, as a project's note sections are."""

import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.portfolio.domain.notes import MAX_OTHER_SECTIONS
from baton_server.shared.kernel.errors import Forbidden, NotFound, StaleVersion, ValidationFailed
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.unit.portfolio.test_portfolio_services import ANA, BEN, CARL, WEB_TEAM, Harness, principal

WHY = "the team agreed on it"


@pytest.fixture
def harness() -> Harness:
    return Harness()


async def initiative(harness: Harness) -> uuid.UUID:
    project = await harness.register()
    view = await harness.service.create_initiative(
        principal(ANA), slug="checkout", name="Checkout", project_ids=[project]
    )
    return view.initiative.id


async def test_a_section_is_written_then_revised_against_the_version_read(harness: Harness) -> None:
    initiative_id = await initiative(harness)
    write = harness.service.write_initiative_section
    first = await write(principal(BEN), initiative_id, "decisions_gotchas", "Cards first.", reason=WHY, based_on=None)
    second = await write(
        principal(ANA), initiative_id, "decisions_gotchas", "Cards, then wallets.", reason=WHY, based_on=1
    )
    assert (first.version, second.version, second.text.text, second.text.author_member_id) == (
        1,
        2,
        "Cards, then wallets.",
        ANA,
    )
    with pytest.raises(StaleVersion):
        await write(principal(BEN), initiative_id, "decisions_gotchas", "Wallets.", reason=WHY, based_on=1)
    view = await harness.service.initiative(principal(CARL), initiative_id)
    assert [(s.section.value, s.version, s.text.text) for s in view.sections] == [
        ("decisions_gotchas", 2, "Cards, then wallets.")
    ]
    changed = harness.entries("initiative.section_changed")
    assert [(e.subject_type, e.subject_id, e.payload["section"], e.payload["version"]) for e in changed] == [
        ("initiative", str(initiative_id), "decisions_gotchas", 1),
        ("initiative", str(initiative_id), "decisions_gotchas", 2),
    ]
    assert [field for field, _, _ in changed[1].text_refs] == ["text", "reason"]


async def test_a_section_of_kind_other_needs_a_title_and_follows_the_named_ones(harness: Harness) -> None:
    initiative_id = await initiative(harness)
    write = harness.service.write_initiative_section
    with pytest.raises(ValidationFailed) as raised:
        await write(principal(BEN), initiative_id, "other-workstreams", "Two.", reason=WHY, based_on=None)
    assert raised.value.extensions["errors"][0]["pointer"] == "/title"
    await write(
        principal(BEN), initiative_id, "other-workstreams", "Payments and web.", reason=WHY, based_on=None,
        title="Workstreams",
    )  # fmt: skip
    await write(
        principal(BEN), initiative_id, "links", "- [Board](https://example.org/board)", reason=WHY, based_on=None
    )
    view = await harness.service.initiative(principal(BEN), initiative_id)
    assert [(s.section.value, s.title) for s in view.sections] == [
        ("links", None),
        ("other-workstreams", "Workstreams"),
    ]


@pytest.mark.parametrize("key", ["purpose", "current_state", "goal", "other-"])
async def test_an_initiatives_own_fields_and_unknown_keys_are_not_sections(harness: Harness, key: str) -> None:
    initiative_id = await initiative(harness)
    with pytest.raises(ValidationFailed) as raised:
        await harness.service.write_initiative_section(
            principal(BEN), initiative_id, key, "Designing.", reason=WHY, based_on=None
        )
    assert raised.value.extensions["errors"][0]["pointer"] == "/section"


async def test_an_initiative_holds_at_most_thirty_sections_of_kind_other(harness: Harness) -> None:
    initiative_id = await initiative(harness)
    for n in range(MAX_OTHER_SECTIONS):
        await harness.service.write_initiative_section(
            principal(BEN), initiative_id, f"other-s{n}", "x", reason=WHY, based_on=None, title=f"S {n}"
        )
    with pytest.raises(ValidationFailed) as raised:
        await harness.service.write_initiative_section(
            principal(BEN), initiative_id, "other-one-more", "x", reason=WHY, based_on=None, title="One more"
        )
    assert raised.value.extensions["errors"][0]["pointer"] == "/section"
    again = await harness.service.write_initiative_section(
        principal(BEN), initiative_id, "other-s0", "y", reason=WHY, based_on=1
    )
    assert again.version == 2


async def test_only_a_contributor_of_a_member_project_with_the_work_scope_writes_a_section(harness: Harness) -> None:
    """AC-88: Only members change an initiative."""
    initiative_id = await initiative(harness)
    await harness.register("acme/ledger", team=WEB_TEAM, by=CARL)  # Carl contributes to Ledger, not a member project
    write = harness.service.write_initiative_section
    with pytest.raises(Forbidden):
        await write(principal(CARL), initiative_id, "links", "x", reason=WHY, based_on=None)
    with pytest.raises(Forbidden) as scoped:
        await write(
            principal(BEN, scopes=frozenset({Scope.READ})), initiative_id, "links", "x", reason=WHY, based_on=None
        )
    assert scoped.value.slug is ProblemType.INSUFFICIENT_SCOPE
    with pytest.raises(NotFound):
        await write(principal(BEN), uuid.uuid4(), "links", "x", reason=WHY, based_on=None)
    assert harness.entries("initiative.section_changed") == []
