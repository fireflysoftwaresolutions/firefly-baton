"""Replay is idempotent and never overwrites newer records (R8.11, R23.4), over HTTP as the CLI and an agent call baton.

The outage buffer holds hook events only: the CLI's replay batch of three buffered edits of Ana's session, sent twice,
journals each edit once. A change to a work item is never buffered; one made against an old version is refused with
412 ``stale-version``, carrying the item as it is now, and the item keeps its version.
"""

from __future__ import annotations

from typing import Any

from baton_cli.hook.buffer import BufferedEvent
from baton_cli.replay import build_batch
from baton_server.coordination.domain.policy import CoordinationPolicy, Enforcement
from packages.server.tests.unit.execution.slices import EXECUTION_BEANS, HOOK_BEANS, INSTALL, Slice
from packages.server.tests.web.support import answer, bearer, web_client
from packages.server.tests.web.test_hooks_web import CALLERS, fixture_event, start
from packages.server.tests.web.test_work import Web, create, web  # noqa: F401 - the work items' served fixture


def buffered_edit(session: str, seq: int, path: str) -> BufferedEvent:
    """One edit of Ana's live session that the hook could not send, as the outage buffer keeps it."""
    event = fixture_event("PostToolUse.Edit", paths=[{"path": path, "op": "modify", "is_dir": False}])
    event["host"]["session_id"] = "ana-host"
    event["host"]["tool_use_id"] = f"toolu_ana{seq:04}"
    event["client"] = {
        "seq": seq,
        "time": f"2026-12-21T10:0{seq}:00.000000Z",
        "idempotency_key": f"{session}:{seq}",
        "outage": True,
    }
    return BufferedEvent(local_key=session, server_session=session, event=event, at=float(seq))


def recorded(world: Slice) -> list[tuple[str, Any]]:
    """The journal's tool entries: each entry's id and its payload."""
    return [
        (str(entry.id), entry.payload)
        for entries in world.journal_store.entries_by_chain.values()
        for entry in entries
        if entry.type == "tool.recorded"
    ]


async def test_a_buffer_of_three_hook_events_replayed_twice_journals_each_event_once() -> None:
    """AC-42: Ana's outage buffer holds 3 hook events of her session; the CLI's replay batch of them is sent twice.
    The first replay accepts the 3 and the journal gains one entry for each; the second finds 3 duplicates and the
    journal gains nothing."""
    world = Slice(policy=CoordinationPolicy(enforcement=Enforcement.ENFORCE))
    async with web_client(*EXECUTION_BEANS, *HOOK_BEANS, callers=CALLERS, overrides=world.overrides()) as client:
        ana = answer(start(client), "startSession", 201)["session"]["id"]
        records = [buffered_edit(ana, seq, path) for seq, path in ((2, "src/a.py"), (3, "src/b.py"), (4, "src/c.py"))]
        batch, taken = build_batch(records, INSTALL, None)
        assert taken == 3

        first = answer(client.post("/v1/replay", json=batch, headers=bearer("ana")), "replaySession", 200)
        once = recorded(world)
        second = answer(client.post("/v1/replay", json=batch, headers=bearer("ana")), "replaySession", 200)

    assert (first["accepted"], first["duplicates"]) == (3, 0)
    assert (second["accepted"], second["duplicates"]) == (0, 3)
    assert len(once) == 3
    assert recorded(world) == once


def test_an_item_change_made_against_version_3_of_an_item_at_version_4_is_refused_with_the_current_item(
    web: Web,  # noqa: F811 - the fixture imported above
) -> None:
    """AC-42: T-1 is at version 4 and Ana's agent sends a change made against version 3: it is refused with 412
    `stale-version` carrying the current item at version 4, and T-1 stays at version 4 with its title."""
    created = answer(create(web), "createItem", 201)
    path = f"/v1/items/{created['id']}"
    for version, priority in ((1, "high"), (2, "low"), (3, "normal")):
        answer(
            web.client.patch(path, headers=bearer("ben", **{"If-Match": f'"{version}"'}), json={"priority": priority}),
            "updateItem",
            200,
        )

    stale = web.client.patch(
        path,
        headers=bearer("ana", **{"If-Match": '"3"'}),
        json={"title": "Export invoices as CSV", "reason": "made offline against version 3"},
    )

    refused = answer(stale, "updateItem", 412)
    now = answer(web.client.get(path, headers=bearer("ana")), "getItem", 200)
    assert refused["slug"] == "stale-version"
    assert refused.get("current") == now
    assert (now["version"], now["title"], now["priority"]) == (4, created["title"], "normal")
