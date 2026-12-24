"""``claim.met`` (contracts/events.md, contention; the holder's notice is next release, R6.5; D830): a check that meets
another session's claim journals it on the claim, as the checker, in a unit of its own once the check's unit commits,
and a session meets one claim at most once every 5 minutes on a replica, however often its hooks check."""

from typing import Any

from pyfly.data.transaction import TransactionTemplate

from baton_server.coordination.domain.scope import PathAnswer
from packages.server.tests.unit.coordination.builders import SOURCE
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, World
from packages.server.tests.unit.shared.transactions import memory_transactions


class Seconds:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def met(world: World) -> list[Any]:
    return [
        entry
        for entries in world.journal_store.entries_by_chain.values()
        for entry in entries
        if entry.type == "claim.met"
    ]


async def test_a_check_that_meets_another_sessions_claim_journals_it_as_the_checker() -> None:
    world = World()
    held = (await world.claim(BEN, "src/api/**")).claim

    async def check() -> Any:
        return await world.service.check(ANA, source_id=SOURCE, branch=None, paths=["src/api/users.py"])

    with memory_transactions() as units:
        result = await TransactionTemplate(read_only=True).execute(check)  # as checkPaths runs it
    assert [answer.answer for answer in result.paths] == [PathAnswer.CONFLICT]
    (entry,) = met(world)
    assert (entry.subject_type, entry.subject_id) == ("claim", str(held.id))
    assert (entry.payload["by_session"], entry.payload["path"]) == (str(ANA.session_id), "src/api/users.py")
    assert entry.attribution.session_id == ANA.session_id
    check_unit, own_unit = (step[1] for step in units.log if step[0] == "begin")
    assert units.log == [
        ("begin", check_unit, True),
        ("commit", check_unit),
        ("begin", own_unit, False),
        ("commit", own_unit),
    ]


async def test_a_session_meets_one_claim_at_most_once_every_five_minutes() -> None:
    world = World()
    await world.claim(BEN, "src/api/**")
    seconds = Seconds()
    world.service.meetings = type(world.service.meetings)(clock=seconds)  # the replica's throttle, on a clock we move
    with memory_transactions():
        await world.service.check(ANA, source_id=SOURCE, branch=None, paths=["src/api/users.py"])
        seconds.now += 299
        await world.service.check(ANA, source_id=SOURCE, branch=None, paths=["src/api/users.py"])
        assert len(met(world)) == 1
        seconds.now += 1
        await world.service.check(ANA, source_id=SOURCE, branch=None, paths=["src/api/orders.py"])
    assert [entry.payload["path"] for entry in met(world)] == ["src/api/users.py", "src/api/orders.py"]
