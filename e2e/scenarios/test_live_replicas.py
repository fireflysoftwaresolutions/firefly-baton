"""Live events reach the listeners of every replica (R10.4): a grant made on one replica reaches a console that
streams from another within 1 second, through PostgreSQL's notifications rather than the replica's own memory."""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from e2e.harness import processes
from e2e.harness.server import BatonServer, ServerSettings
from e2e.harness.sse import EventStream
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import claim, start_session

BOUND_SECONDS = 1.0


@pytest.fixture
def second_replica(baton_settings: ServerSettings, artifacts: Path) -> Iterator[BatonServer]:
    """Another server process on the same database: a replica of the same deployment."""
    settings = replace(baton_settings, port=processes.free_port())
    with BatonServer(settings, log=artifacts / "replica-live-events.log") as replica:
        yield replica


@pytest.mark.criteria("AC-479")
def test_a_grant_on_one_replica_reaches_a_console_on_another_within_a_second(
    acme: Acme, ben: Seat, lea: Seat, second_replica: BatonServer
) -> None:
    project = acme.project()
    session = start_session(ben, project=project)
    with EventStream(second_replica.url, token=lea.device.login.token, params={"project": project.id}) as stream:
        granted = claim(ben.api, project, ["src/b.py"], session=session)["claim"]
        answered = time.monotonic()
        event = stream.wait_for(
            lambda event: event.type == "claim.granted" and event.json()["subject"] == f"claim:{granted['id']}",
            timeout=BOUND_SECONDS,
            what="Ben's grant on the second replica's stream",
        )
        waited = time.monotonic() - answered
    assert event.json()["subject"] == f"claim:{granted['id']}"
    assert waited <= BOUND_SECONDS
    assert second_replica.url != acme.server_url, "the console streams from another replica than Ben's"
