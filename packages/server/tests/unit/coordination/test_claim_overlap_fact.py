"""The fact a grant raises so the other members' live sessions on its place hear of it (R10.3, AC-140): raised for a
member's claim on a source granted at once or from the queue, never for a renewal, a refusal, a claim with no source
or a claim with no member; and the branch rule it carries, the briefing's."""

import uuid

import pytest

from baton_server.coordination.application.claims import ClaimSpec
from baton_server.coordination.domain.claims import ResourceKind
from baton_server.coordination.domain.events import ClaimGranted
from baton_server.coordination.domain.scope import Outcome
from packages.server.tests.unit.coordination.builders import ORG, PROJECT, SOURCE
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, World


def granted(world: World) -> list[ClaimGranted]:
    return [fact for fact in world.seen if isinstance(fact, ClaimGranted)]


def watching() -> World:
    world = World()
    world.facts.subscribe(ClaimGranted, world._seen)
    return world


async def test_a_grant_at_once_raises_one_fact_naming_the_claims_place_and_its_holder() -> None:
    world = watching()
    spec = ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/api/**",), branch_scope="feat/*")
    result = await world.service.request(BEN, spec)
    assert result.outcome is Outcome.GRANT
    assert granted(world) == [
        ClaimGranted(ORG, result.claim.id, PROJECT, SOURCE, BEN.member_id, "src/api/**", ("feat", "*"))  # pyright: ignore[reportArgumentType]
    ]


async def test_a_grant_from_the_queue_raises_the_fact_for_the_promoted_claim() -> None:
    world = watching()
    held = await world.claim(BEN, "src/**")
    waiting = await world.claim(ANA, "src/a.py", wait=True)
    assert waiting.outcome is Outcome.QUEUE
    await world.service.release(BEN, held.claim.id, held.claim.fencing_token)
    assert [(fact.claim_id, fact.holder_member_id, fact.scope) for fact in granted(world)] == [
        (held.claim.id, BEN.member_id, "src/**"),
        (waiting.claim.id, ANA.member_id, "src/a.py"),
    ]


async def test_a_renewal_a_queued_request_and_a_refusal_raise_no_fact() -> None:
    world = watching()
    held = await world.claim(BEN, "src/**")
    renewed = await world.claim(BEN, "src/**")
    queued = await world.claim(ANA, "src/a.py", wait=True)
    denied = await world.claim(ANA, "src/b.py")
    assert (renewed.outcome, queued.outcome, denied.outcome) == (Outcome.RENEWED, Outcome.QUEUE, Outcome.DENY)
    assert [fact.claim_id for fact in granted(world)] == [held.claim.id]


async def test_a_work_item_lock_and_a_named_resource_have_no_source_and_raise_no_fact() -> None:
    world = watching()
    item = await world.service.lock_item(BEN, item_id=uuid.uuid4(), project_id=PROJECT, branch=None)
    named = ClaimSpec(kind=ResourceKind.NAMED, named_kind="deliverable", named_name="q4-report", project_id=PROJECT)
    resource = await world.service.request(BEN, named)
    assert (item.outcome, resource.outcome) == (Outcome.GRANT, Outcome.GRANT)
    assert granted(world) == []


@pytest.mark.parametrize(
    ("scope", "branch", "covered"),
    [
        ("**", "main", True),
        ("**", None, True),
        ("feat/*", "feat/refunds", True),
        ("feat/*", "main", False),
        ("feat/*", "feat/refunds/eu", False),
        ("release/26.12", "release/26.12", True),
        ("release/26.12", "release/26.11", False),
        ("feat/*", None, True),
        ("main", "MAIN", True),
        ("fix/*", "fix/{x}", True),
    ],
)
async def test_the_fact_covers_a_sessions_branch_as_the_briefing_does(
    scope: str, branch: str | None, covered: bool
) -> None:
    """A session with no branch hears of every claim of its source, as its briefing lists them; a branch git allows
    and patterns refuse (``{``) is compared as its literal, never refused."""
    world = watching()
    spec = ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",), branch_scope=scope)
    await world.service.request(BEN, spec)
    (fact,) = granted(world)
    assert fact.covers_branch(branch) is covered
