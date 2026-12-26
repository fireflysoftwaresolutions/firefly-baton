"""Project settings belong to maintainers, and policy needs a fresh sign-in (R58.2, R16.4): a contributor's change of a
setting is refused, a maintainer's is journaled with the value it replaced, and a policy change saves only after the
maintainer signs in again."""

# ruff: noqa: F811  (each test takes the imported ``harness`` fixture as its argument)

import pytest

from baton_protocol.problems import ProblemType
from baton_server.portfolio.domain.projects import ProjectChanges
from baton_server.shared.kernel.errors import Forbidden
from packages.server.tests.unit.portfolio.test_portfolio_services import (
    ANA,
    BEN,
    REASON,
    Harness,
    harness,  # noqa: F401  (the portfolio fixture)
    principal,
)


async def test_a_contributor_is_refused_a_setting_a_maintainer_changes_it_journaled_and_policy_waits_for_a_sign_in(
    harness: Harness,
) -> None:
    """AC-323 (in part: the console's policy dialog that asks Lea to sign in again and keeps her change is not proved
    by a test): Ben, a contributor, sets the project's priority to high and is refused with 403; Ana, a maintainer
    whose sign-in is old, sets it and the change is journaled with the previous value normal; her policy change is
    refused until she signs in again, and then saved."""
    project = await harness.register()

    with pytest.raises(Forbidden) as contributor:
        await harness.service.update_project(principal(BEN), project, ProjectChanges(priority="high"), based_on=1)
    changed = await harness.service.update_project(principal(ANA), project, ProjectChanges(priority="high"), based_on=1)
    with pytest.raises(Forbidden) as old_sign_in:
        await harness.service.put_project_policy(
            principal(ANA), project, {"enforcement": "enforce"}, reason=REASON, based_on=1
        )
    saved = await harness.service.put_project_policy(
        principal(ANA, step_up=True), project, {"enforcement": "enforce"}, reason=REASON, based_on=1
    )

    assert (contributor.value.status, contributor.value.slug) == (403, ProblemType.FORBIDDEN)
    assert changed.project.priority == "high"
    assert [(e.attribution.member_id, e.payload["previous"]) for e in harness.entries("project.changed")] == [
        (ANA, {"priority": "normal"})
    ]
    assert (old_sign_in.value.status, old_sign_in.value.slug) == (403, ProblemType.RECENT_SIGN_IN_REQUIRED)
    assert (saved.version.version, saved.effective["enforcement"]) == (2, "enforce")
