"""Starting an item takes its lock for the policy's lock time (R24.1, R24.2): linked to the branch when the work is
code, and renewed by the work itself when it is not."""

# ruff: noqa: F811 (the scenarios take the fixtures they import from test_document_handoff)
from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import pytest

from baton_protocol import ids
from e2e.harness.postgres import BatonDatabase
from e2e.harness.world import Acme, DocumentSeat, Seat, document_seat
from e2e.scenarios.steps import session_handle
from e2e.scenarios.test_chat_first import ends_in
from e2e.scenarios.test_document_handoff import claude_connectors, ok, open_session, revoke_connector  # noqa: F401
from e2e.scenarios.test_work_without_git import WITH_LEDGER

BRANCH = "fix/refund-rounding"
LOCK_HOURS = 8
BEAT_EVERY_SECONDS = 15.0
"""A call renews its session, and the item locks the session works on, at most once in this time per replica (the
server's ``BEAT_EVERY_SECONDS``, shared/web/beats.py)."""


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@pytest.mark.criteria("AC-92")
def test_ben_starting_an_item_on_his_branch_holds_its_lock_for_eight_hours_linked_to_the_branch(
    acme: Acme, ben: Seat, policy: Any
) -> None:
    policy(lock_hours=LOCK_HOURS)
    ben.checkout.switch(BRANCH)
    session = session_handle(ben.host("claude-code").start())
    created = ben.api.call(
        "createItem",
        body={"project": acme.project().id, "type": "bug", "title": "Refunds round to the cent", "state": "ready"},
    ).expect(201)
    started = (
        ben.api.call(
            "transitionItem",
            path={"itemId": created.json()["id"]},
            body={"event": "start", "session": session},  # the branch comes from Ben's session, never the body
        )
        .expect(200)
        .json()
    )
    lock = started["lock"]
    assert (started["state"], started["bucket"]) == ("in_progress", "now")
    assert (lock["holder"]["id"], lock["linked_branch"]) == (ben.device.owner.id, BRANCH)
    assert LOCK_HOURS * 3600 - 60 <= lock["lease_end"]["seconds_remaining"] <= LOCK_HOURS * 3600


@pytest.fixture
def ana_cowork(acme: Acme, claude_connectors: None) -> Iterator[DocumentSeat]:
    """Ana's Claude Cowork connector on the EU fee launch, with the ledger scope its activities need."""
    taken = document_seat(acme, "ana", "Claude Cowork", scopes=WITH_LEDGER)
    yield taken
    revoke_connector(taken)


@pytest.mark.criteria("AC-329")
async def test_the_lock_of_a_research_item_with_no_branch_is_renewed_by_the_activities_of_anas_cowork_session(
    acme: Acme, ana_cowork: DocumentSeat, policy: Any, baton_database: BatonDatabase
) -> None:
    """The renewal by the work's own activity, with no source and no branch; the lock's expiry 8 hours after its last
    renewal is proved at the unit level (strategy, AC-329). The lock runs on database time and a call renews only a
    lock that would gain more than five minutes (P4), so the hour Ana spends collecting sources passes by hand: the
    lock's ``lease_end`` is moved to where that hour leaves it (``change_by_hand``), and her next call does the
    rest."""
    project = ana_cowork.project
    policy(project.key, lock_hours=LOCK_HOURS)
    async with ana_cowork.connector() as claude:
        session = await open_session(claude, ana_cowork, "Claude Cowork")
        added = ok(
            await claude.call(
                "baton_task_add",
                {"type": "research", "project": project.id, "title": "RS-12 EU fee benchmarks", "state": "ready"},
            )
        )
        item = str(added["id"])
        started = ok(await claude.call("baton_task_start", {"session": session, "item": item}))
        taken = started["lock"]
        assert (started["state"], taken["linked_branch"]) == ("in_progress", None)

        activity = ok(
            await claude.call("baton_activity_start", {"session": session, "item": item, "title": "Collect sources"})
        )
        last_call = time.monotonic()
        await ends_in(baton_database, ids.decode(taken["claim"], "clm"), timedelta(hours=LOCK_HOURS - 1))
        # Nothing observable says when the throttle lets the session beat again: the calls so far fell in one window,
        # so the renewing call waits it out from the last of them, as Ana's hour of collecting would.
        await asyncio.sleep(max(0.0, last_call + BEAT_EVERY_SECONDS - time.monotonic()))
        ok(
            await claude.call(
                "baton_activity_record",
                {
                    "session": session,
                    "activity": activity["id"],
                    "kind": "document_version",
                    "details": {
                        "uri": "https://acme.sharepoint.com/sites/eu-fee/Shared%20Documents/benchmarks.docx",
                        "document_version_id": "3.0",
                        "content_hash": hashlib.sha256(b"benchmarks 3.0").hexdigest(),
                    },
                },
            )
        )
        renewed = ana_cowork.member.api.call("getItem", path={"itemId": item}).expect(200).json()["lock"]
    assert renewed["renewed_by"] == "activity"
    assert renewed["lease_end"]["seconds_remaining"] >= LOCK_HOURS * 3600 - 60
    assert renewed["claim"] == taken["claim"], "the same lock, renewed"
    assert renewed["last_renewed_at"] is not None, renewed
    # A renewal counts the new lease end from the moment it renews, so the two lie exactly the lock time apart.
    assert _time(renewed["lease_end"]["at"]) - _time(renewed["last_renewed_at"]) == timedelta(hours=LOCK_HOURS), renewed
