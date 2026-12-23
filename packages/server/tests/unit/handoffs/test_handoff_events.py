"""The facts a handoff raises for other contexts (``handoffs.domain.events``): an accepted handoff names the call that
accepted it, so no listener (work's items, execution's runs) ever gets one that names nobody."""

import uuid

import pytest

from baton_server.handoffs.domain.events import HandoffAccepted
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.handoffs.world import BEN_CONSOLE, ORG


def _accepted(principal: Principal | None, *, by_baton: bool = False) -> HandoffAccepted:
    return HandoffAccepted(
        org_id=ORG,
        handoff_id=uuid.UUID(int=6),
        project_id=None,
        from_member_id=uuid.uuid5(uuid.NAMESPACE_URL, "member:ana"),
        to_member_id=uuid.uuid5(uuid.NAMESPACE_URL, "member:ben"),
        session_id=None,
        item_ids=(),
        run_ids=(),
        attribution=Attribution.system(ORG),
        principal=principal,
        by_baton=by_baton,
    )


def test_an_accepted_handoff_that_names_no_caller_is_refused_unless_baton_handed_it_over() -> None:
    with pytest.raises(ValueError, match="names the call that accepted it"):
        _accepted(None)

    assert _accepted(None, by_baton=True).principal is None, "baton's own handover of a removed member's work"
    assert _accepted(BEN_CONSOLE).principal == BEN_CONSOLE, "an acceptance names its caller"
