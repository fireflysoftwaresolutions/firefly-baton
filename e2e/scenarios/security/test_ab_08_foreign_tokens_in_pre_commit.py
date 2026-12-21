"""AB-08: presenting another member's claim and fencing token, or their session as a hint, earns nothing."""

from __future__ import annotations

import pytest

from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import claim, git_event, journal, start_session


@pytest.mark.criteria("AB-08")
@pytest.mark.waits_for("identity", "coordination", "execution", "journal", "hooks-endpoint-and-live", "ledger-handoffs")
def test_a_pre_commit_with_bens_token_and_session_is_still_a_foreign_claim(acme: Acme, ana: Seat, ben: Seat) -> None:
    ben_session = start_session(ben)
    bens = claim(ben.api, acme.project(), ["src/api/users.py"], session=ben_session)["claim"]
    head = ana.checkout.head()
    stolen = [{"claim": bens["id"], "fencing_token": bens["fencing_token"]}]  # readable from the live stream

    intent = ana.api.call(
        "postGitEvent",
        body=git_event(
            "commit.intent", paths=["src/api/users.py"], head=head, session_hint=ben_session, held_tokens=stolen
        ),
    )
    assert intent.expect(200).json()["decision"] == "deny"  # Payments enforces

    done = ana.api.call(
        "postGitEvent",
        body=git_event(
            "commit.done",
            paths=["src/api/users.py"],
            head=head,
            session_hint=ben_session,
            commit={"sha": head, "parents": [], "author_email_sha256": None},
        ),
    )
    done.expect(200)
    commits = [
        entry
        for entry in journal(ana.api, project=acme.project().id, path="src/api/users.py", type="result.recorded")
        if entry["payload"].get("details", {}).get("sha") == head
    ]
    assert commits, "the commit was not recorded"
    for entry in commits:
        session = entry["attribution"]["session"]
        assert session is None or session["id"] != ben_session  # Ana's own session, or "ambiguous"; never Ben's
        assert entry["attribution"]["member"]["id"] == ana.device.owner.id
