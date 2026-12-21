"""AB-13: two rotations from one parent token mean the token was copied: the whole family is revoked."""

from __future__ import annotations

import uuid

import pytest

from e2e.harness.waiting import eventually
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import journal, start_session


@pytest.mark.criteria("AB-13")
@pytest.mark.waits_for("identity", "execution", "journal", "inbox-knowledge-reports")
def test_a_second_rotation_from_the_same_parent_revokes_the_family(acme: Acme, ana: Seat) -> None:
    session = start_session(ana)
    first = ana.api.call("rotateToken", idempotency_key=str(uuid.uuid4())).expect(200).json()
    second = ana.api.call("rotateToken", idempotency_key=str(uuid.uuid4()))
    assert second.status == 401

    successor = ana.api.as_token(first["token"])
    eventually(lambda: True if successor.call("getMe").status == 401 else None, timeout=5, what="family revocation")
    owner = ana.device.owner.api
    assert owner.call("getSession", path={"sessionId": session}).json()["state"] == "ended"
    revoked = journal(owner, type="token.revoked")
    assert any(entry["payload"]["reason"] == "compromised" for entry in revoked)
    inbox = owner.call("listInbox").expect(200).json()["items"]
    assert any("ana-mbp" in str(item) for item in inbox), "Ana was not told her device's tokens were revoked"
