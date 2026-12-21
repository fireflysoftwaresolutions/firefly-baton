"""AB-18: a replay that names another device's installation is refused, recorded, and attributed to nothing."""

from __future__ import annotations

import pytest

from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import hook_event, journal, replay_batch


@pytest.mark.criteria("AB-18")
@pytest.mark.waits_for("identity", "execution", "journal", "hooks-endpoint-and-live")
def test_a_replay_with_another_installation_is_refused(acme: Acme, ana: Seat, ben: Seat) -> None:
    event = hook_event("edit.done", host_session_id="ana-claude-offline", seq=1, paths=["src/a.py"], outage=True)
    batch = replay_batch(ben.device.login.install_id_hash, local_key="ana-claude-offline", events=[event])

    answer = ana.api.call("replaySession", body=batch)

    assert answer.status in {403, 422}
    refused = journal(ana.device.owner.api, type="access.refused")
    assert any(entry["payload"]["operation"] == "replaySession" for entry in refused)
    for member in (ana, ben):
        recorded = journal(member.api, project=acme.project().id, path="src/a.py", type="tool.recorded")
        assert [entry for entry in recorded if entry["client"]["outage"]] == []
