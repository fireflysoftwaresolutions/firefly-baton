"""A project with work in flight is not archived (R58.4): held claims and a running run refuse the archive
with 409 naming them and change nothing; once they are gone it archives, and its items are read-only."""

# ruff: noqa: F811  (each test takes the imported ``harness`` fixture as its argument)

import uuid

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.portfolio.application.ports import Blocking
from baton_server.shared.kernel.errors import Conflict
from baton_server.work.application.services import TransitionInput
from packages.server.tests.unit.work.test_work_services import ANA, BEN, Harness, harness, principal  # noqa: F401

STUDY_DELIVERED = "Study delivered"
CLAIMS, U8 = (uuid.uuid4(), uuid.uuid4()), uuid.uuid4()


class InFlight:
    """The project's work in flight, as the coordination and execution contexts answer it."""

    def __init__(self) -> None:
        self.now = Blocking(claims=CLAIMS, runs=(U8,))

    async def blocking(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Blocking:
        return self.now


async def test_held_claims_and_a_running_run_refuse_the_archive_and_once_gone_it_archives_read_only(
    harness: Harness,
) -> None:
    """AC-320, the refusal and the archive (the take request's withdrawal is the inbox's, read by an integration test):
    `acme/payments` has 2 held claims and the running run U-8; Ana's archive with "Study delivered" is refused with 409
    naming the 2 claims and U-8, and nothing changes; after the claims are released and U-8 ends, the archive runs, and
    a change to its item is refused as archived."""
    doc3 = await harness.new("Draft the pricing section")
    in_flight = InFlight()
    harness.portfolio.deps.in_flight = in_flight
    before = await harness.portfolio.project(principal(ANA), harness.project)

    with pytest.raises(Conflict) as busy:
        await harness.portfolio.archive_project(principal(ANA), harness.project, STUDY_DELIVERED)
    after_refusal = await harness.portfolio.project(principal(ANA), harness.project)
    entries_after_refusal = len(harness.entries("project.archived"))
    in_flight.now = Blocking()
    archived = await harness.portfolio.archive_project(principal(ANA), harness.project, STUDY_DELIVERED)
    with pytest.raises(Conflict) as read_only:
        await harness.service.transition_item(
            principal(BEN), doc3, TransitionInput("block", reason="Waiting for the fee table")
        )

    assert (busy.value.slug, busy.value.extensions["blocking"]) == (
        ProblemType.WORK_IN_FLIGHT,
        {"claims": [encode("clm", claim) for claim in CLAIMS], "locks": [], "runs": [encode("run", U8)]},
    )
    assert (after_refusal.project.version, after_refusal.project.archived, entries_after_refusal) == (
        before.project.version,
        False,
        0,
    )
    assert (archived.project.archived, read_only.value.slug) == (True, ProblemType.ARCHIVED_PROJECT)
