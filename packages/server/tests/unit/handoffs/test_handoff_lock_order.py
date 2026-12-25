"""A proposal takes its locks in the order every command follows (shared/persistence/locks.py): the park key, then
the claim scopes, then rows. A session's end and a device revocation hold the scopes of the session's claims and then
lock the session row ``FOR UPDATE``; the handoff row names the sending session, so inserting it takes ``FOR KEY
SHARE`` on that row. A proposal that inserted it before locking the scopes of the claims it carries deadlocked with
the revocation of its own session (test_revocation_proposal_race.py)."""

from __future__ import annotations

import uuid
from typing import Any

from baton_server.handoffs.domain.handoffs import HandoffState, ReceiverKind
from packages.server.tests.unit.coordination.builders import PROJECT
from packages.server.tests.unit.handoffs.world import ANA, BEN, World, member

Step = tuple[str, tuple[str, ...]]


def traced(world: World) -> list[Step]:
    """Every lock and every row write of the unit, in the order the service makes them: the park key and the claim
    scopes coordination locks, the context texts and the handoff rows the proposal writes."""
    steps: list[Step] = []
    store, handoffs, texts = world.claims.store, world.handoffs, world.claims.journal_store
    open_scopes, lock_park, add_handoff, add_text = store.open, store.lock_park, handoffs.add, texts.add

    async def open(org_id: uuid.UUID, scopes: Any) -> Any:
        steps.append(("lock", tuple(scopes)))
        return await open_scopes(org_id, scopes)

    async def park(org_id: uuid.UUID, member_id: uuid.UUID, project_id: uuid.UUID) -> None:
        steps.append(("lock", (f"park:{member_id}:{project_id}",)))
        await lock_park(org_id, member_id, project_id)

    async def handoff_row(handoff: Any) -> None:
        steps.append(("write", ("handoff",)))
        await add_handoff(handoff)

    async def text_row(org_id: uuid.UUID, text: Any) -> None:
        steps.append(("write", ("text",)))
        await add_text(org_id, text)

    store.open, store.lock_park, handoffs.add, texts.add = open, park, handoff_row, text_row
    return steps


async def test_a_proposal_locks_the_scopes_of_every_claim_it_carries_before_it_writes_a_row() -> None:
    """The scopes of the claims named and of the sender's item locks, in one call, before the context text and the
    handoff row; the carry that follows locks no scope the proposal did not already hold."""
    world = World()
    item = world.items.add("T-ihu5cyodam75", PROJECT)
    lock = await world.coordination.lock_item(ANA, item_id=item, project_id=PROJECT, branch=None)
    held = await world.claim(ANA, "report/market-sizing/france.md")
    carried = sorted({world.claims.store.rows[claim].scope for claim in (held.claim.id, lock.claim_id)})
    assert len(carried) == 2, "the item lock and the section claim are in two scopes"
    steps = traced(world)

    handoff = await world.hand(ANA, to=BEN, claims=(held.claim.id,), items=("T-ihu5cyodam75",))

    assert set(handoff.claim_ids) == {held.claim.id, lock.claim_id}
    first_write = steps.index(("write", ("text",)))
    assert steps[:first_write] == [("lock", tuple(carried))], "the carried scopes, before any row"
    assert ("write", ("handoff",)) in steps[first_write:]
    later = {scope for kind, names in steps[first_write:] if kind == "lock" for scope in names}
    assert later <= set(carried), "no scope is locked after a row"


async def test_a_proposal_accepted_at_once_takes_the_park_key_before_the_scopes() -> None:
    """A handoff to the sender's next session, accepted at once, may park its claims for her: the park key of (her,
    the project) comes first, as in any acceptance, then the scopes, then the rows."""
    world = World()
    ana_next = type(ANA)(**{**{f: getattr(ANA, f) for f in ANA.__slots__}, "session_id": uuid.uuid4()})
    world.live(ana_next, "claude-code")
    held = await world.claim(ANA, "report/market-sizing/germany.md")
    scope = world.claims.store.rows[held.claim.id].scope
    steps = traced(world)

    handoff = await world.hand(ANA, kind=ReceiverKind.NEXT_SESSION, claims=(held.claim.id,), accept_now=True)

    assert handoff.state is HandoffState.ACCEPTED
    first_write = steps.index(("write", ("text",)))
    assert steps[:first_write] == [("lock", (f"park:{member(ANA)}:{PROJECT}",)), ("lock", (scope,))]
