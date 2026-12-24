"""Work item rules as the work service runs them: a title of 1 to 200 characters and an id never given twice (R23.1),
a locked item that refuses changes but takes comments, links and watchers (R24.4), and an item that shows its
estimate beside the time spent on it (R25.3)."""

import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import Conflict, ValidationFailed
from baton_server.work.application.services import ItemUpdate, NewItem, TransitionInput
from packages.server.tests.unit.work.test_work_services import ANA, BEN, Harness, principal


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    return built


async def test_a_title_has_1_to_200_characters_and_an_id_is_never_given_again(harness: Harness) -> None:
    """AC-491: A title has 1 to 200 characters, and an id is never reused."""
    for title in ("", "x" * 201):
        with pytest.raises(ValidationFailed):
            await harness.service.create_item(
                principal(ANA), NewItem(type="task", title=title, project_id=harness.project)
            )
    first = await harness.new("x" * 200, by=ANA)
    assert first.startswith("T-")
    await harness.service.transition_item(principal(ANA), first, TransitionInput("cancel", reason="not needed now"))
    later = {await harness.new(f"Survey wave {number}", by=ANA) for number in range(30)}
    assert first not in later
    assert len(later) == 30


async def test_a_locked_item_refuses_a_change_naming_its_holder_and_takes_comments_links_and_watchers(
    harness: Harness,
) -> None:
    """AC-492: A locked item refuses changes but takes comments, links and watchers."""
    human_id = await harness.new()
    await harness.service.transition_item(principal(BEN), human_id, TransitionInput("start", branch="feat/x"))
    with pytest.raises(Conflict) as refused:
        await harness.service.update_item(
            principal(ANA), human_id, ItemUpdate(priority="high"), based_on=2, reason=None
        )
    assert (refused.value.slug, refused.value.extensions["holder"]) == (ProblemType.ITEM_LOCKED, str(BEN))
    await harness.service.add_comment(principal(ANA), human_id, "The totals need the refund column.")
    linked = await harness.service.update_item(
        principal(ANA),
        human_id,
        ItemUpdate(links=[("url", "https://docs.acme.example/refunds")]),
        based_on=2,
        reason=None,
    )
    await harness.service.watch(principal(ANA), human_id, watching=True)
    assert len(harness.entries("comment.added")) == 1
    assert [link.ref for link in linked.item.links] == ["https://docs.acme.example/refunds"]
    assert len(harness.entries("watch.added")) == 1
    assert linked.item.priority != "high"


async def test_an_item_shows_its_estimate_and_the_minutes_spent_on_it(harness: Harness) -> None:
    """AC-493: An item shows its estimate and the time spent."""
    human_id = await harness.new(estimate_minutes=120)
    item = (await harness.service.item(principal(BEN), human_id)).item
    spent: dict[tuple[uuid.UUID, uuid.UUID | None], int | None] = {(item.id, BEN): 75}
    harness.spent.minutes = spent
    view = await harness.service.item(principal(BEN), human_id)
    assert (view.item.estimate_minutes, view.spent_minutes) == (120, 75)
