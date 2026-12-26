"""The nightly state verification on PostgreSQL 17 (ADR 0035 "Consequences"; the alert catalog's detection of a state
verification that disagrees): on one replica, every organization is verified one family at a time, each a
``verifyState`` within the 20-second budget, journaled as ``journal.state_verified`` by the system; a family past the
budget is verified one project at a time, then over the subjects of no project (on the organization's chain); a
disagreement counts in ``baton_journal_verification_failures_total``.

On a database of its own: the job walks every organization, and other suites change state rows by hand on purpose."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any

import pytest
from pyfly.context import ApplicationContext
from pyfly.observability.metrics import MetricsRegistry

from baton_server.execution.domain.work import RunMode, Step
from baton_server.journal.adapters.persistence import (
    JournalRepository,
    RetentionRepository,
    SqlPositions,
    SqlStateFold,
    SqlVerifiedState,
)
from baton_server.journal.application.api import Journal
from baton_server.journal.application.jobs import StateCheck, StateVerificationJob
from baton_server.journal.application.state_verification import OverBudget, StateVerification, StateVerifier
from baton_server.journal.domain.state import NO_PROJECT, Family
from baton_server.shared.observability.metrics import VERIFICATION_FAILURES, BatonMetrics
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration import test_execution_services as execution
from packages.server.tests.integration.conftest import BatonDatabase, Organization, create_organization
from packages.server.tests.integration.test_state_verification import REPOSITORIES as VERIFYING
from packages.server.tests.integration.test_state_verification import by_hand, planted_entry, worked
from packages.server.tests.integration.units import slice_of
from packages.server.tests.unit.execution import fakes

REPOSITORIES = tuple(dict.fromkeys((*VERIFYING, RetentionRepository)))
FAMILIES = [family.value for family in Family]


@pytest.fixture(scope="module")
def own_database(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    return database_factory("baton_nightly_state")


@pytest.fixture
async def context(own_database: BatonDatabase) -> AsyncIterator[ApplicationContext]:
    async with slice_of(own_database, *REPOSITORIES, pool_size=6) as started:
        yield started


@pytest.fixture
async def org(own_database: BatonDatabase, context: ApplicationContext) -> Organization:
    return await create_organization(own_database)


class OrganizationWalksPastTheBudget(StateVerifier):
    """A verifier whose walks of one family over the whole organization run past the budget, as a large one's do."""

    def __init__(self, family: Family) -> None:
        super().__init__(SqlStateFold(), SqlVerifiedState(), SqlPositions(), Journal(JournalRepository(), clock()))
        self.family = family

    async def compare(
        self,
        org_id: uuid.UUID,
        families: Sequence[Family],
        *,
        project_id: uuid.UUID | None = None,
        up_to_position: int | None = None,
    ) -> StateVerification:
        if project_id is None and self.family in families:
            raise OverBudget()
        return await super().compare(org_id, families, project_id=project_id, up_to_position=up_to_position)


def clock() -> PostgresDatabaseClock:
    return PostgresDatabaseClock()


def job(verifier: StateVerifier | None = None) -> StateVerificationJob:
    verifier = verifier or StateVerifier(
        SqlStateFold(), SqlVerifiedState(), SqlPositions(), Journal(JournalRepository(), clock())
    )
    return StateVerificationJob(verifier, RetentionRepository(), BatonMetrics(MetricsRegistry()))


def failures() -> float:
    """Disagreements counted so far on walks over a whole organization (the counter is process-wide)."""
    return BatonMetrics.sample(VERIFICATION_FAILURES.name, project="") or 0.0


async def journaled(database: BatonDatabase, org: Organization) -> list[dict[str, Any]]:
    """The organization's ``journal.state_verified`` payloads in the order recorded, each with its trust."""
    async with database.connect() as connection:
        rows = await connection.fetch(
            "SELECT payload, trust FROM baton.journal_entries "
            "WHERE org_id = $1 AND type = 'journal.state_verified' ORDER BY chain_id, seq",
            org.id,
        )
    return [{**json.loads(row["payload"]), "trust": row["trust"]} for row in rows]


def of(checks: Sequence[StateCheck], org: Organization) -> list[tuple[str, uuid.UUID | None, bool | None]]:
    return [(check.family.value, check.project_id, check.agree) for check in checks if check.org_id == org.id]


async def test_every_organization_is_verified_one_family_at_a_time_and_journaled_by_the_system(
    context: ApplicationContext, own_database: BatonDatabase, org: Organization
) -> None:
    await worked(own_database, org)
    idle = await create_organization(own_database)
    before = failures()

    checks = await job().verify_state()

    for verified in (org, idle):
        assert of(checks, verified) == [(family, None, True) for family in FAMILIES]
        entries = await journaled(own_database, verified)
        assert [(entry["families"], entry["agree"], entry["trust"]) for entry in entries] == [
            ([family], True, "system") for family in FAMILIES
        ]
    assert failures() == before + sum(1 for check in checks if check.agree is False)


async def test_a_disagreement_counts_a_verification_failure_and_the_next_families_are_still_verified(
    context: ApplicationContext, own_database: BatonDatabase, org: Organization
) -> None:
    ids = await worked(own_database, org)
    await by_hand(
        own_database, "UPDATE baton.claims SET mode = 'shared' WHERE org_id = $1 AND id = $2", org.id, ids["claim"]
    )
    before = failures()

    checks = await job().verify_state()

    assert of(checks, org) == [("claims", None, False), *((family, None, True) for family in FAMILIES[1:])]
    entries = await journaled(own_database, org)
    assert [(entry["families"], entry["agree"]) for entry in entries] == [
        (["claims"], False),
        *(([family], True) for family in FAMILIES[1:]),
    ]
    assert entries[0]["difference"]["field"] == "mode"
    assert failures() == before + sum(1 for check in checks if check.agree is False)
    assert failures() > before


async def test_a_family_past_its_budget_is_verified_one_project_at_a_time_then_without_a_project(
    context: ApplicationContext, own_database: BatonDatabase, org: Organization
) -> None:
    await worked(own_database, org)

    checks = await job(OrganizationWalksPastTheBudget(Family.CLAIMS)).verify_state()

    assert (
        of(checks, org)
        == [
            ("claims", None, None),  # past the budget: narrowed
            ("claims", org.project_id, True),
            ("claims", NO_PROJECT, True),
            *((family, None, True) for family in FAMILIES[1:]),
        ]
    )
    claims = [entry for entry in await journaled(own_database, org) if entry["families"] == ["claims"]]
    assert [(entry["agree"], entry["checked"]["claims"] >= 3) for entry in claims] == [(True, True), (True, False)]


async def quiet_project(database: BatonDatabase, org: Organization) -> uuid.UUID:
    """A second project of the organization that no journal entry names, so it has no chain either."""
    project_id = uuid.uuid4()
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Archive', $4)",
            org.id,
            project_id,
            f"{org.slug}/archive",
            org.team_id,
        )
    return project_id


def narrowed(checks: Sequence[StateCheck], org: Organization, family: Family) -> list[tuple[Any, bool | None]]:
    """The family's checks of the organization after its whole walk, each project's and then the one of no project."""
    return [(check.project_id, check.agree) for check in checks if check.org_id == org.id and check.family is family]


async def test_a_row_inserted_by_hand_in_a_project_no_entry_names_is_compared_past_the_budget(
    context: ApplicationContext, own_database: BatonDatabase, org: Organization
) -> None:
    ids = await worked(own_database, org)
    archive = await quiet_project(own_database, org)
    planted = uuid.uuid4()
    await by_hand(  # Ana's claim copied into the archive with a token of its own: a row the journal never saw
        own_database,
        "INSERT INTO baton.claims SELECT (jsonb_populate_record(c, jsonb_build_object('id', $3::uuid, "
        "'project_id', $4::uuid, 'fencing_token', nextval('baton.fencing_token_seq')))).* "
        "FROM baton.claims c WHERE c.org_id = $1 AND c.id = $2",
        org.id,
        ids["claim"],
        planted,
        archive,
    )

    checks = await job(OrganizationWalksPastTheBudget(Family.CLAIMS)).verify_state()

    assert narrowed(checks, org, Family.CLAIMS) == [
        (None, None),  # past the budget: narrowed
        *sorted([(org.project_id, True), (archive, False)]),
        (NO_PROJECT, True),
    ]
    differences = [entry["difference"] for entry in await journaled(own_database, org) if not entry["agree"]]
    assert [(found["family"], found["subject"]) for found in differences] == [("claims", str(planted))]


async def entry_of_no_chain(database: BatonDatabase, org: Organization, project_id: uuid.UUID) -> uuid.UUID:
    """A claim's entry that names the project, on the organization's chain (an entry's project is recorded apart from
    its chain), for a claim with no row: a claim deleted by hand after its grant."""
    subject = uuid.uuid4()
    after = {"state": "granted", "mode": "exclusive", "resource_key": "named:archive", "version": 1}
    await planted_entry(database, org, "claim", subject, "claim.granted", {"after": after}, project_id=project_id)
    return subject


async def test_an_entry_of_a_project_with_no_chain_is_compared_past_the_budget(
    context: ApplicationContext, own_database: BatonDatabase, org: Organization
) -> None:
    await worked(own_database, org)
    archive = await quiet_project(own_database, org)
    subject = await entry_of_no_chain(own_database, org, archive)

    checks = await job(OrganizationWalksPastTheBudget(Family.CLAIMS)).verify_state()

    assert narrowed(checks, org, Family.CLAIMS) == [
        (None, None),
        *sorted([(org.project_id, True), (archive, False)]),
        (NO_PROJECT, True),
    ]
    differences = [entry["difference"] for entry in await journaled(own_database, org) if not entry["agree"]]
    assert [(found["family"], found["subject"]) for found in differences] == [("claims", str(subject))]


async def nowhere(self: Any, principal: Any, remote_url: str, path: str | None) -> None:
    """A source bound to no project: the session works outside every project."""
    return None


async def run_outside_a_project(org: Organization, monkeypatch: pytest.MonkeyPatch) -> None:
    """A one-step run, its step started, in a session outside every project: the run and its step have no project,
    so their entries are on the organization's chain."""
    monkeypatch.setattr(fakes.Projects, "resolve", nowhere)
    services = execution.services_for(org)
    principal = execution.device_principal(org, await execution.started(services))

    async def run() -> Any:
        return await services.runs.start_run(
            principal,
            goal="tidy the reading list",
            mode=RunMode.AUTO,
            kind_of_work="research",
            estimate_minutes=10,
            project_id=None,
            session_id=None,
            steps=[Step(uuid.uuid4(), 0, "sort the sources", estimate_minutes=10)],
        )

    started = await services.unit(run)
    await services.unit(lambda: services.runs.transition_step(principal, started.id, started.steps[0].id, "start"))


async def test_subjects_of_no_project_are_verified_when_their_family_is_past_its_budget(
    context: ApplicationContext, own_database: BatonDatabase, org: Organization, monkeypatch: pytest.MonkeyPatch
) -> None:
    await worked(own_database, org)  # a run of the organization's project and its step
    await run_outside_a_project(org, monkeypatch)

    checks = await job(OrganizationWalksPastTheBudget(Family.RUNS)).verify_state()

    assert of(checks, org)[-3:] == [("runs", None, None), ("runs", org.project_id, True), ("runs", NO_PROJECT, True)]
    runs = [entry["checked"]["runs"] for entry in await journaled(own_database, org) if entry["families"] == ["runs"]]
    assert runs == [2, 2]  # each walk, the project's and the one without a project, checks its run and its step
