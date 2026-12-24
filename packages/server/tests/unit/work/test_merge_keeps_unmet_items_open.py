"""A merge closes an item only when nothing its template requires is missing (R24.7, R41.4): otherwise the item
stays open, its changelog notes the merge, and its responsible and accountable are told what it still needs, for a
reported merge and for a reconcile apply alike."""

# ruff: noqa: F811  (each test takes the imported ``harness`` fixture as its argument)

import uuid
from collections.abc import Sequence

from baton_server.work.application.services import TransitionInput
from baton_server.work.domain.items import ItemState
from packages.server.tests.unit.work.test_work_services import ANA, BEN, WHY, Harness, harness, principal  # noqa: F401

MERGE = "e" * 40
PEER_REVIEW = "1 peer review by someone other than its producer"


class StillNeeds:
    """The single-step procedure's answer: what the item's template still requires before it is done."""

    def __init__(self, *missing: str) -> None:
        self.missing = list(missing)

    async def missing_for_done(
        self,
        org_id: uuid.UUID,
        item_id: uuid.UUID,
        *,
        project_id: uuid.UUID | None,
        template_ref: str,
        requester: uuid.UUID | None,
    ) -> Sequence[str]:
        return self.missing


async def started(harness: Harness, branch: str) -> str:
    human_id = await harness.new("Round refunds half up")
    harness.items.stored(human_id).accountable_member_id = ANA  # Ana answers for it
    await harness.service.transition_item(principal(BEN), human_id, TransitionInput("start", branch=branch))
    return human_id


async def test_a_merge_leaves_an_item_that_lacks_its_peer_review_open_notes_the_merge_and_tells_its_people(
    harness: Harness,
) -> None:
    """T-1 on fix/refund-rounding still needs its peer review; the merge of fix/refund-rounding is reported: T-1 stays
    in progress, its changelog notes the merge with what is missing, and Ben, who holds it, and Ana, its accountable,
    are told it stays open naming the peer review and the merge commit."""
    harness.service._d.done = StillNeeds(PEER_REVIEW)
    t1 = await started(harness, "fix/refund-rounding")

    result = await harness.service.report_merge(
        principal(ANA),
        project_id=harness.project,
        branch="fix/refund-rounding",
        into="main",
        merge_commit=MERGE,
        pull_request=None,
        reason=None,
    )

    assert result.items_closed == []
    assert (await harness.service.item(principal(BEN), t1)).item.state is ItemState.IN_PROGRESS
    (noted,) = harness.entries("item.merge_noted")
    assert (noted.payload["merge_commit"], noted.payload["missing"]) == (MERGE, [PEER_REVIEW])
    told = [(members, summary) for members, kind, summary in harness.inbox.summaries if kind == "notice"]
    assert told == [
        (
            tuple(sorted((ANA, BEN))),
            f"{t1} stays open after the merge of {MERGE[:12]}: it still needs {PEER_REVIEW}.",
        )
    ]


async def test_a_reconcile_apply_leaves_an_item_that_lacks_its_peer_review_open(harness: Harness) -> None:
    """The same item, found on an already merged branch by reconcile, stays open too, its changelog notes the merge,
    and nobody is told twice."""
    await harness.service.report_merge(
        principal(ANA),
        project_id=harness.project,
        branch="feat/old",
        into="main",
        merge_commit=MERGE,
        pull_request=None,
        reason=None,
    )
    harness.service._d.done = StillNeeds(PEER_REVIEW)
    late = await started(harness, "feat/old")

    await harness.service.apply_reconcile(
        principal(BEN), harness.project, fix_locks=False, close_merged=True, reason=WHY
    )

    assert (await harness.service.item(principal(BEN), late)).item.state is ItemState.IN_PROGRESS
    assert [e.payload["missing"] for e in harness.entries("item.merge_noted")] == [[PEER_REVIEW]]
    assert len([s for s in harness.inbox.summaries if s[1] == "notice"]) == 1


async def test_a_merge_still_closes_an_item_that_lacks_nothing(harness: Harness) -> None:
    harness.service._d.done = StillNeeds()
    t1 = await started(harness, "fix/refund-rounding")

    result = await harness.service.report_merge(
        principal(ANA),
        project_id=harness.project,
        branch="fix/refund-rounding",
        into="main",
        merge_commit=MERGE,
        pull_request=None,
        reason=None,
    )

    assert result.items_closed == [t1]
    assert (await harness.service.item(principal(BEN), t1)).item.state is ItemState.DONE
    assert harness.entries("item.merge_noted") == []
