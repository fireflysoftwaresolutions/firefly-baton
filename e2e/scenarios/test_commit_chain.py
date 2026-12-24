"""A commit made through the git hooks is a result baton observed itself, linked to the activity it was made in and
through it to the work item, the session, the agent, the device and the person (R33.2, R33.5).

The hooks are installed by the real ``baton hooks install --git --repo`` into Ben's checkout, and git runs them; the
commit is made from Ben's Codex session on his laptop ``ben-xps``, while his activity on the item runs.
"""

from __future__ import annotations

import pytest

from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import journal, only, session_handle


@pytest.mark.criteria("AC-120")
def test_a_commit_through_the_git_hook_is_an_observed_result_of_its_activity_with_the_whole_chain(
    acme: Acme, ben: Seat
) -> None:
    codex = ben.host("codex")
    session = session_handle(codex.start())
    item = (
        ben.api.call(
            "createItem",
            body={"project": acme.project().id, "type": "bug", "title": "Refunds round to the cent", "state": "ready"},
        )
        .expect(201)
        .json()
    )
    activity = (
        ben.api.call("startActivity", body={"session": session, "item": item["id"], "title": "Round refunds"})
        .expect(201)
        .json()
    )
    repository = ben.checkout
    installed = repository.install_baton_hooks()
    assert installed.returncode == 0, installed.stderr_text
    repository.write("src/refunds.py", "ROUNDING = 'cent'\n")
    repository.stage("src/refunds.py")
    committed = repository.commit("fix: round refunds to the cent", environment=codex.bash_environment())
    assert committed.returncode == 0, committed.stderr_text
    sha = repository.head()

    recorded = only(
        [
            entry
            for entry in journal(ben.api, project=acme.project().id, path="src/refunds.py", type="result.recorded")
            if entry["payload"].get("details", {}).get("sha") == sha
        ],
        "the commit's result",
    )
    result = ben.api.call("getResult", path={"resultId": recorded["subject"]["id"]}).expect(200).json()

    assert (result["kind"], result["source"], result["unattributed"]) == ("commit", "observed", False)
    attribution = result["attribution"]
    assert attribution["session"]["id"] == session
    assert attribution["agent"]["host_kind"] == "codex", attribution["agent"]
    assert attribution["device"]["name"] == "ben-xps", attribution["device"]
    assert attribution["member"]["id"] == ben.device.owner.id
    assert result["activity"] == activity["id"], result
    assert result["item"] == item["id"], result
