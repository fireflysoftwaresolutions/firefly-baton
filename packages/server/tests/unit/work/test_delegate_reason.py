"""A delegated item reaches the teammate's inbox with the delegator's reason beside it (R24.5)."""

from baton_server.work.application.assignments import AssigneeSpec
from baton_server.work.application.services import TransitionInput
from baton_server.work.domain.items import ItemState
from packages.server.tests.unit.work.test_work_services import ANA, BEN, Harness, harness, principal  # noqa: F401


async def test_a_delegated_item_reaches_the_teammates_inbox_with_its_reason(harness: Harness) -> None:  # noqa: F811
    """AC-94: Delegating moves the item to a teammate's inbox: Ben holds T-1 and delegates it to Ana with the reason
    "Ana knows the ledger"; Ana is assignee, the lock is released, T-1 is ready, and Ana's inbox has T-1 with the
    reason, written by Ben."""
    human_id = await harness.new()
    await harness.service.transition_item(
        principal(BEN), human_id, TransitionInput("start", branch="fix/refund-rounding")
    )
    view = await harness.service.delegate_item(
        principal(BEN), human_id, to=AssigneeSpec(member_id=ANA), reason="Ana knows the ledger", based_on=2
    )
    assert (view.item.assignee_member_id, view.item.state, view.lock) == (ANA, ItemState.READY, None)
    assert {"members": [ANA], "kind": "delegated_item", "ref": human_id, "group": None} in harness.inbox.notified
    assert ((ANA,), "Ana knows the ledger", BEN) in harness.inbox.reasons
