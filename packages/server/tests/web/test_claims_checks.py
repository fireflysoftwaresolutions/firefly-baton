"""``/v1/checks`` that name a session: a check answers as the session it names when the claim holder rule allows it
(the token's own session or, from a token bound to no session, a live session of the caller's own member), and
never as another member's session or an ended one."""

import dataclasses
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import encode
from baton_server.coordination.adapters.web.controller import CheckController
from baton_server.coordination.application.claims import ClaimService, ClaimSpec
from baton_server.coordination.application.handlers import CheckAndClaimHandler, CheckPathsHandler
from baton_server.coordination.application.ports import ClaimReader, Items, Projects
from baton_server.coordination.application.views import ClaimViews
from baton_server.coordination.domain.claims import ResourceKind
from baton_server.coordination.domain.policy import Enforcement
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.coordination.builders import SOURCE
from packages.server.tests.unit.coordination.fakes import MemoryItems
from packages.server.tests.unit.coordination.test_claim_service import ANA, World, delegated, principal
from packages.server.tests.web.support import FakeReferences, answer, bearer, web_client

BEANS = (CheckController, CheckPathsHandler, CheckAndClaimHandler)
BEN_CLAUDE = principal("ben-claude", member="ben")
BEN_CODEX = principal("ben-codex", member="ben")
BEN_DEVICE = principal("ben-device", member="ben", session=False)
BEN_DELEGATED = delegated("ben")
BEN_CLOUD = dataclasses.replace(principal("ben-cloud", member="ben"), trust=TrustLevel.CLOUD_REPORTED)
"""The session token of Ben's Codex cloud task: its session runs on his cloud device, reported (R38.8)."""
CALLERS = {
    "ana": ANA,
    "ben-claude": BEN_CLAUDE,
    "ben-codex": BEN_CODEX,
    "ben-device": BEN_DEVICE,
    "ben-delegated": BEN_DELEGATED,
    "ben-cloud": BEN_CLOUD,
}


@dataclass
class Web:
    client: PyFlyTestClient
    world: World


@pytest.fixture
async def web() -> AsyncIterator[Web]:
    world = World()
    references = FakeReferences()
    for who, name in ((ANA, "Ana"), (BEN_DEVICE, "Ben")):
        assert who.member_id is not None
        references.person(who.member_id, name)
    for who in (ANA, BEN_CLAUDE, BEN_CODEX, BEN_CLOUD):
        world.store.add_session(who, "claude_code")
    items = MemoryItems()
    overrides = {
        ClaimService: world.service,
        ClaimViews: ClaimViews(references, world.store, items, world.clock),
        ClaimReader: world.store,
        Projects: world.store,
        Items: items,
    }
    async with web_client(*BEANS, callers=CALLERS, overrides=overrides) as client:
        yield Web(client, world)


async def claim(world: World, who: Principal, pattern: str) -> None:
    await world.service.request(who, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=(pattern,)))


def check(web: Web, caller: str, session: Principal, *paths: str) -> object:
    assert session.session_id is not None
    body = {"source": encode("src", SOURCE), "paths": list(paths), "session": encode("ses", session.session_id)}
    return web.client.post("/v1/checks", json=body, headers=bearer(caller))


@pytest.mark.parametrize("caller", ["ben-codex", "ben-device"])
async def test_a_check_answers_as_the_session_it_names_its_own_or_another_live_one_of_its_member(
    web: Web, caller: str
) -> None:
    await claim(web.world, BEN_CLAUDE, "src/api/**")
    await claim(web.world, BEN_CODEX, "docs/**")
    checked = answer(check(web, caller, BEN_CODEX, "src/api/users.py", "docs/guide.md"), "checkPaths", 200)
    users, guide = checked["results"]
    assert (users["status"], guide["status"]) == ("conflict", "held")
    assert users["conflicts"][0]["holder"]["your_other_session"] is True  # Ben's two sessions conflict (R5.2)


async def test_a_check_never_names_another_members_session(web: Web) -> None:
    refused = check(web, "ben-device", ANA, "src/api/users.py")
    assert answer(refused, "checkPaths", 404)["slug"] == "not-found"


async def test_a_check_never_names_an_ended_session(web: Web) -> None:
    assert BEN_CODEX.session_id is not None
    web.world.store.ended_sessions.add(BEN_CODEX.session_id)
    refused = check(web, "ben-device", BEN_CODEX, "src/api/users.py")
    assert answer(refused, "checkPaths", 404)["slug"] == "not-found"


async def test_a_token_bound_to_a_session_checks_for_that_session_only(web: Web) -> None:
    refused = check(web, "ben-claude", BEN_CODEX, "src/api/users.py")
    assert answer(refused, "checkPaths", 403)["slug"] == "forbidden"


async def test_a_conflict_names_the_lease_class_of_the_claim_in_the_way(web: Web) -> None:
    """AC-68: the check answer ``baton who`` prints names the claim's holder in its text, in the contract's fields."""
    await claim(web.world, BEN_CLAUDE, "src/api/**")

    checked = answer(check(web, "ana", ANA, "src/api/users.py"), "checkPaths", 200)

    (users,) = checked["results"]
    assert [conflict["lease_class"] for conflict in users["conflicts"]] == ["session"]  # parked reads as reserved
    assert checked["text"].startswith("baton: src/api/users.py is held by Ben")


async def test_a_delegated_tokens_auto_claim_check_naming_its_members_laptop_session_answers_404(web: Web) -> None:
    """D677: the check's session is the claim holder rule's, so a delegated token cannot claim in, or renew the lease
    of, the person's laptop session through ``auto_claim`` either."""
    assert BEN_CLAUDE.session_id is not None
    before = web.world.store.lease_ends[BEN_CLAUDE.session_id]
    web.world.clock.advance(minutes=9)
    body = {
        "source": encode("src", SOURCE),
        "paths": ["src/api/users.py"],
        "session": encode("ses", BEN_CLAUDE.session_id),
        "auto_claim": True,
    }
    refused = web.client.post("/v1/checks", json=body, headers=bearer("ben-delegated"))
    assert answer(refused, "checkPaths", 404)["slug"] == "not-found"
    assert list(web.world.store.rows.values()) == []
    assert web.world.store.lease_ends[BEN_CLAUDE.session_id] == before


async def test_a_cloud_sessions_check_warns_where_a_laptop_sessions_check_is_denied(web: Web) -> None:
    """A check that answers as a cloud session advises, as the session's edit intents do (contracts/hooks.md "Cloud
    sessions", R38.8): Ana's claim in a project that enforces is a warning for Ben's Codex cloud task, and still a
    denial for his laptop session. The answer keeps the project's enforcement, which the git hooks apply."""
    web.world.store.policy = dataclasses.replace(web.world.store.policy, enforcement=Enforcement.ENFORCE)
    await claim(web.world, ANA, "src/api/**")

    cloud = answer(check(web, "ben-cloud", BEN_CLOUD, "src/api/users.py"), "checkPaths", 200)
    laptop = answer(check(web, "ben-claude", BEN_CLAUDE, "src/api/users.py"), "checkPaths", 200)

    assert (cloud["decision"], cloud["enforcement"]) == ("warn", "enforce")
    assert [result["status"] for result in cloud["results"]] == ["conflict"]
    assert cloud["text"].startswith("baton: src/api/users.py is held by Ana")
    assert (laptop["decision"], laptop["enforcement"]) == ("deny", "enforce")
