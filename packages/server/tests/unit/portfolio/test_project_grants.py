"""Project grants with their reason, viewer grants, and a grant whose change takes the right to work (ADR 0048, D200,
D201): the member's open work in the project moves to ``work_to`` as one handoff (the handoffs context reacts to
``ProjectWorkRightLost``), ``previewProjectGrantRevoke`` lists that work first, and ``deleteProjectGrant`` refuses a
removal that would leave it behind."""

import dataclasses
import uuid
from collections.abc import Callable, Collection, Sequence

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.portfolio.application.moves import PersonWork, ProjectMoves
from baton_server.portfolio.application.ports import HeldClaims
from baton_server.portfolio.domain.events import ProjectWorkRightLost
from baton_server.shared.kernel.confirmations import confirmed
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, PersonRequired, ValidationFailed
from baton_server.shared.kernel.principal import Principal, ProjectRole
from packages.server.tests.unit.portfolio.test_portfolio_services import (
    ANA,
    BEN,
    CARL,
    ORG,
    PAYMENTS_TEAM,
    REASON,
    Harness,
    principal,
)

WHY = "Carl moved to the web launch for the quarter"
SESSION_KIND = "session"  # the kind of token an agent's session holds, not a secret
DEVICE_KIND = "device"  # the kind of token the person's CLI holds, not a secret
DANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000dada")  # a viewer of the payments team
ITEM, LOCK = "DOC-ihu5cyodam76", "T-ihu5cyodam77"
CLAIM, PARKED, STEP, TAKE, RUN = (uuid.UUID(int=n) for n in (21, 22, 23, 24, 25))


class Facts:
    def __init__(self) -> None:
        self.published: list[object] = []

    async def publish(self, event: object) -> None:
        self.published.append(event)

    def lost(self) -> list[ProjectWorkRightLost]:
        return [fact for fact in self.published if isinstance(fact, ProjectWorkRightLost)]


class Work:
    """Open work of the members named in ``holders``, as the contexts that hold it answer; the projects asked."""

    def __init__(self, *holders: uuid.UUID) -> None:
        self.holders = set(holders)
        self.asked: set[frozenset[uuid.UUID]] = set()

    async def open_items(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[str]:
        self.asked.add(frozenset(project_ids))
        return [ITEM] if member_id in self.holders else []

    async def held_claims(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> HeldClaims:
        return HeldClaims((LOCK,), (CLAIM,), (PARKED,)) if member_id in self.holders else HeldClaims()

    async def steps_in_others_runs(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[uuid.UUID]:
        return [STEP] if member_id in self.holders else []

    async def take_requests(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[uuid.UUID]:
        return [TAKE] if member_id in self.holders else []

    async def runs_owned(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[uuid.UUID]:
        return [RUN] if member_id in self.holders else []


@pytest.fixture
def harness() -> Harness:
    built = Harness()
    built.directory.person(DANA, "Dana")
    built.directory.join(DANA, PAYMENTS_TEAM, "viewer")
    built.facts_seen = Facts()  # type: ignore[attr-defined]
    built.service.deps.bus = built.facts_seen  # type: ignore[misc, attr-defined]
    return built


def facts(harness: Harness) -> Facts:
    return harness.facts_seen  # type: ignore[attr-defined, no-any-return]


def agent_of(member: uuid.UUID) -> Principal:
    return dataclasses.replace(principal(member), console_session_id=None, token_kind=SESSION_KIND)


async def granted(harness: Harness, role: str = "contributor") -> uuid.UUID:
    project = await harness.register(visibility="team")
    await harness.service.put_grant(principal(ANA), project, CARL, role=role, reason=REASON)
    return project


# Reasons and viewer grants -----------------------------------------------------------------------------------------


async def test_a_grant_keeps_the_reason_of_its_latest_change(harness: Harness) -> None:
    project = await granted(harness)
    changed = await harness.service.put_grant(principal(ANA), project, CARL, role="maintainer", reason=WHY)
    [stored] = await harness.service.grants(principal(ANA), project)
    assert (stored.role, stored.reason.text if stored.reason else None) == (ProjectRole.MAINTAINER, WHY)
    assert stored.reason == changed.reason
    assert harness.entries("project.grant_set")[-1].payload["previous_role"] == "contributor"


# Lowering a grant to viewer -------------------------------------------------------------------------------------------


async def test_lowering_a_grant_to_viewer_hands_the_members_open_work_to_work_to_as_one_handoff(
    harness: Harness,
) -> None:
    project = await granted(harness)
    await harness.service.put_grant(principal(ANA), project, CARL, role="viewer", reason=WHY, work_to=BEN)
    [lost] = facts(harness).lost()
    assert (lost.project_id, lost.member_id, lost.work_to) == (project, CARL, BEN)
    entry = harness.entries("project.grant_set")[-1]
    assert entry.payload == {
        "member": str(CARL),
        "role": "viewer",
        "previous_role": "contributor",
        "handoff": str(lost.handoff_id),
    }
    assert (await harness.service.project(principal(CARL), project)).role is ProjectRole.VIEWER


async def test_a_change_that_keeps_the_right_to_work_moves_nothing(harness: Harness) -> None:
    project = await granted(harness)
    await harness.service.put_grant(principal(ANA), project, CARL, role="maintainer", reason=WHY, work_to=BEN)
    assert facts(harness).lost() == []
    assert "handoff" not in harness.entries("project.grant_set")[-1].payload


async def test_the_lowered_members_work_goes_to_the_caller_by_default(harness: Harness) -> None:
    project = await granted(harness)
    await harness.service.put_grant(principal(ANA), project, CARL, role="viewer", reason=WHY)
    assert [fact.work_to for fact in facts(harness).lost()] == [ANA]


@pytest.mark.parametrize(
    ("work_to", "pointer"),
    [(CARL, "the member"), (DANA, "may not work here"), (uuid.UUID(int=77), "not an active person")],
)
async def test_the_work_goes_to_an_active_person_who_may_work_in_the_project_and_is_not_the_member(
    harness: Harness, work_to: uuid.UUID, pointer: str
) -> None:
    project = await granted(harness)
    with pytest.raises(ValidationFailed) as refused:
        await harness.service.put_grant(principal(ANA), project, CARL, role="viewer", reason=WHY, work_to=work_to)
    assert refused.value.extensions["errors"] == [{"pointer": "/work_to", "message": pointer}]
    assert facts(harness).lost() == []
    [stored] = await harness.service.grants(principal(ANA), project)
    assert stored.role is ProjectRole.CONTRIBUTOR


def device_write(member: uuid.UUID) -> Principal:
    """The person's device token on a mutating request, before a person confirmation is used (ADR 0047)."""
    return dataclasses.replace(
        principal(member), console_session_id=None, token_kind=DEVICE_KIND, token_id=uuid.UUID(int=0xD0),
        confirmation_required=True,
    )  # fmt: skip


@pytest.mark.parametrize("caller", [agent_of, device_write], ids=["agent", "device token"])
async def test_an_agent_never_lowers_a_grant(harness: Harness, caller: Callable[[uuid.UUID], Principal]) -> None:
    project = await granted(harness)
    with pytest.raises(PersonRequired):
        await harness.service.put_grant(caller(ANA), project, CARL, role="viewer", reason=WHY)
    with pytest.raises(PersonRequired):
        await harness.service.delete_grant(caller(ANA), project, CARL)
    [stored] = await harness.service.grants(principal(ANA), project)
    assert stored.role is ProjectRole.CONTRIBUTOR


@pytest.mark.parametrize("caller", [agent_of, device_write], ids=["agent", "device token"])
async def test_an_agent_never_raises_a_grant(harness: Harness, caller: Callable[[uuid.UUID], Principal]) -> None:
    """D306: every grant change is the person's, raised as well as lowered; the red team's agent made a viewer a
    maintainer through putProjectGrant."""
    project = await granted(harness)
    with pytest.raises(PersonRequired) as refused:
        await harness.service.put_grant(caller(ANA), project, CARL, role="maintainer", reason=WHY)
    assert refused.value.slug == ProblemType.PERSON_REQUIRED
    [stored] = await harness.service.grants(principal(ANA), project)
    assert stored.role is ProjectRole.CONTRIBUTOR
    with confirmed(device := device_write(ANA)):
        await harness.service.put_grant(device, project, CARL, role="maintainer", reason=WHY)
    [stored] = await harness.service.grants(principal(ANA), project)
    assert stored.role is ProjectRole.MAINTAINER


# Revoking a grant ---------------------------------------------------------------------------------------------------


async def test_revoking_a_grant_removes_it_and_hands_the_open_work_over_with_the_reason(harness: Harness) -> None:
    """AC-358 (in part: delete answers 409, revoke preview): Revoking a grant hands the work over."""
    project = await granted(harness)
    await harness.service.revoke_grant(principal(ANA), project, CARL, reason=WHY, work_to=BEN, keep_viewer=False)
    [lost] = facts(harness).lost()
    assert (lost.member_id, lost.work_to) == (CARL, BEN)
    [removed] = harness.entries("project.grant_removed")
    assert removed.payload == {
        "member": str(CARL),
        "role": None,
        "previous_role": "contributor",
        "handoff": str(lost.handoff_id),
    }
    texts = await harness.journal.texts(ORG, [text_id for name, text_id, _ in removed.text_refs if name == "reason"])
    assert [text.body for text in texts.values()] == [WHY]
    assert await harness.service.grants(principal(ANA), project) == []
    with pytest.raises(NotFound):
        await harness.service.project(principal(CARL), project)


async def test_revoking_with_keep_viewer_leaves_a_viewer_grant_with_the_revokes_reason(harness: Harness) -> None:
    project = await granted(harness, "maintainer")
    await harness.service.revoke_grant(principal(ANA), project, CARL, reason=WHY, work_to=None, keep_viewer=True)
    [stored] = await harness.service.grants(principal(ANA), project)
    assert (stored.role, stored.reason.text if stored.reason else None) == (ProjectRole.VIEWER, WHY)
    [lost] = facts(harness).lost()
    assert lost.work_to == ANA
    entry = harness.entries("project.grant_set")[-1]
    assert (entry.payload["role"], entry.payload["previous_role"], entry.payload["handoff"]) == (
        "viewer",
        "maintainer",
        str(lost.handoff_id),
    )
    assert harness.entries("project.grant_removed") == []


async def test_revoking_a_grant_that_gave_no_right_to_work_moves_nothing(harness: Harness) -> None:
    project = await granted(harness, "viewer")
    await harness.service.revoke_grant(principal(ANA), project, CARL, reason=WHY, work_to=CARL, keep_viewer=False)
    assert facts(harness).lost() == []
    [removed] = harness.entries("project.grant_removed")
    assert "handoff" not in removed.payload


async def test_a_member_who_works_through_the_owning_team_keeps_their_work_when_the_grant_goes(
    harness: Harness,
) -> None:
    project = await granted(harness)
    harness.directory.join(CARL, PAYMENTS_TEAM, "member")
    await harness.service.revoke_grant(principal(ANA), project, CARL, reason=WHY, work_to=None, keep_viewer=False)
    assert facts(harness).lost() == []


async def test_a_revoke_says_why_in_10_to_500_characters(harness: Harness) -> None:
    project = await granted(harness)
    for reason in ("too short", "x" * 501):
        with pytest.raises(ValidationFailed) as refused:
            await harness.service.revoke_grant(
                principal(ANA), project, CARL, reason=reason, work_to=None, keep_viewer=False
            )
        assert refused.value.slug == ProblemType.REASON_REQUIRED
    assert len(await harness.service.grants(principal(ANA), project)) == 1


async def test_only_a_maintainer_in_person_revokes_a_grant(harness: Harness) -> None:
    project = await granted(harness)
    with pytest.raises(PersonRequired):
        await harness.service.revoke_grant(agent_of(ANA), project, CARL, reason=WHY, work_to=None, keep_viewer=False)
    with pytest.raises(Forbidden):
        await harness.service.revoke_grant(principal(BEN), project, CARL, reason=WHY, work_to=None, keep_viewer=False)
    with pytest.raises(NotFound):
        await harness.service.revoke_grant(principal(ANA), project, BEN, reason=WHY, work_to=None, keep_viewer=False)
    assert facts(harness).lost() == []


# The preview and deleteProjectGrant --------------------------------------------------------------------------------


async def test_the_revoke_preview_lists_the_open_work_that_would_move(harness: Harness) -> None:
    project = await granted(harness)
    work = Work(CARL)
    preview = await ProjectMoves(harness.service, work).preview_revoke(principal(ANA), project, CARL)
    assert preview == [PersonWork(CARL, (ITEM,), (LOCK,), (CLAIM,), (PARKED,), (STEP,), (TAKE,))]
    assert work.asked == {frozenset({project})}


async def test_the_revoke_preview_is_empty_when_nothing_would_move(harness: Harness) -> None:
    project = await granted(harness)
    moves = ProjectMoves(harness.service, Work())
    assert await moves.preview_revoke(principal(ANA), project, CARL) == []  # no open work
    viewer = await harness.register("acme/refunds", visibility="team")
    await harness.service.put_grant(principal(ANA), viewer, CARL, role="viewer", reason=REASON)
    assert await ProjectMoves(harness.service, Work(CARL)).preview_revoke(principal(ANA), viewer, CARL) == []


async def test_only_maintainers_preview_a_revoke(harness: Harness) -> None:
    project = await granted(harness)
    moves = ProjectMoves(harness.service, Work(CARL))
    for reader in (BEN, DANA):
        with pytest.raises(Forbidden):
            await moves.preview_revoke(principal(reader), project, CARL)
    with pytest.raises(NotFound):
        await moves.preview_revoke(principal(ANA), project, BEN)


async def test_deleting_a_grant_that_would_leave_open_work_behind_answers_409_with_that_work(
    harness: Harness,
) -> None:
    project = await granted(harness)
    with pytest.raises(Conflict) as refused:
        await ProjectMoves(harness.service, Work(CARL)).delete_grant(principal(ANA), project, CARL)
    assert refused.value.slug == ProblemType.WORK_IN_FLIGHT
    assert refused.value.extensions["blocking"] == {
        "items": [ITEM],
        "locks": [LOCK],
        "claims": [encode("clm", CLAIM), encode("clm", PARKED)],
        "runs": [encode("run", RUN)],
        "steps": [encode("stp", STEP)],
    }
    assert len(await harness.service.grants(principal(ANA), project)) == 1
    assert harness.entries("project.grant_removed") == []


async def test_deleting_a_grant_that_leaves_no_work_behind_removes_it(harness: Harness) -> None:
    project = await granted(harness)
    await ProjectMoves(harness.service, Work()).delete_grant(principal(ANA), project, CARL)
    assert await harness.service.grants(principal(ANA), project) == []
    viewer = await harness.register("acme/refunds", visibility="team")
    await harness.service.put_grant(principal(ANA), viewer, CARL, role="viewer", reason=REASON)
    await ProjectMoves(harness.service, Work(CARL)).delete_grant(principal(ANA), viewer, CARL)  # a viewer holds none
    assert await harness.service.grants(principal(ANA), viewer) == []
