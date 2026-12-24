"""The end-to-end suite's markers, options and the real infrastructure every scenario shares.

Markers (registered here, so ``--strict-markers`` accepts them):

- ``criteria("AC-12", "AB-07")``: the acceptance criteria and abuse cases a test proves; docs/testing/strategy.md
  maps each one to its test, and ``e2e/harness/tests/test_traceability.py`` keeps the two in step.
- ``waits_for("coordination", ...)``: the product slices a scenario needs. Until they land the scenario fails with
  ``FeatureMissingError``, which this marker records as a strict expected failure: any other failure stays red, and
  a pass fails the run until the marker is removed. ``--e2e-ignore-waits`` shows the raw failures instead.
- ``platforms("windows")``: runs only on these client platforms.
- ``e2e_live``: drives the real ``claude`` and ``codex``; skipped unless ``--e2e-live`` (e2e/live/).

Session fixtures start PostgreSQL 17, Keycloak and the server once per run and stop them at the end, and build the
Acme organization once (``build_acme``). Each scenario gets fresh devices (``ana``, ``ben``, ``lea``, ``cara``): their
owners revoke them at the end, which ends their sessions and releases their claims (R17.4), so no scenario inherits
another's claims. A scenario that changes a project's policy does it with ``policy``, which restores the document.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from e2e.harness.errors import FeatureMissingError
from e2e.harness.keycloak import ConsoleRealm, Keycloak, keycloak
from e2e.harness.postgres import BatonDatabase, PostgresEndpoint, postgres_17
from e2e.harness.processes import free_port
from e2e.harness.server import BatonServer, ServerSettings, base_environment
from e2e.harness.world import Acme, Seat, build_acme, revoke, seat

PLATFORM = {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux")


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("baton end-to-end")
    group.addoption("--e2e-live", action="store_true", help="run e2e/live with the real claude and codex (R40)")
    group.addoption(
        "--e2e-ignore-waits",
        action="store_true",
        help="run scenarios that wait for unbuilt slices as plain tests, to see their raw failures",
    )


def pytest_configure(config: pytest.Config) -> None:
    for line in (
        "criteria(*ids): acceptance criteria (AC-n) and abuse cases (AB-n) the test proves",
        "waits_for(*slices): product slices the scenario needs; strict expected failure until they land",
        "platforms(*names): client platforms the test runs on (macos, windows, linux)",
        "e2e_live: drives the real claude and codex on the developer's own plans; needs --e2e-live",
    ):
        config.addinivalue_line("markers", line)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    live = bool(config.getoption("--e2e-live"))
    ignore_waits = bool(config.getoption("--e2e-ignore-waits"))
    for item in items:
        if item.get_closest_marker("e2e_live") and not live:
            item.add_marker(pytest.mark.skip(reason="live acceptance: opt in with --e2e-live (R40)"))
        platforms = item.get_closest_marker("platforms")
        if platforms and PLATFORM not in platforms.args:
            item.add_marker(pytest.mark.skip(reason=f"runs on {', '.join(platforms.args)}, this is {PLATFORM}"))
        waits = item.get_closest_marker("waits_for")
        if waits and not ignore_waits:
            item.add_marker(
                pytest.mark.xfail(
                    raises=FeatureMissingError,
                    strict=True,
                    reason=f"waits for {', '.join(waits.args)}: fails with FeatureMissingError until they land",
                )
            )


@pytest.fixture(scope="session")
def artifacts(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Logs of the server, the migrations and Keycloak, kept for the run (and for the log scan of AB-61)."""
    return tmp_path_factory.mktemp("e2e-artifacts")


@pytest.fixture(scope="session")
def postgres() -> Iterator[PostgresEndpoint]:
    with postgres_17() as endpoint:
        yield endpoint


@pytest.fixture(scope="session")
def keycloak_server(artifacts: Path) -> Iterator[Keycloak]:
    with keycloak(artifacts) as server:
        yield server


@pytest.fixture(scope="session")
def baton_database(postgres: PostgresEndpoint, artifacts: Path) -> Iterator[BatonDatabase]:
    database = BatonDatabase.prepare(postgres, environment=base_environment(), log=artifacts / "migrations.log")
    yield database
    database.drop()


@pytest.fixture(scope="session")
def console_port() -> int:
    """The suite server's port, chosen first so the console realm registers its callback."""
    return free_port()


@pytest.fixture(scope="session")
def console_realm(keycloak_server: Keycloak, console_port: int) -> ConsoleRealm:
    """The deployment provider the suite's people sign in to the console at: a realm of its own, built from the
    operator realm, without its people (the ``baton`` realm holds none and signs only the connectors in)."""
    return keycloak_server.import_console_realm("acme-people", f"http://127.0.0.1:{console_port}")


@pytest.fixture(scope="session")
def baton_settings(
    baton_database: BatonDatabase,
    console_realm: ConsoleRealm,
    console_port: int,
    keycloak_server: Keycloak,
    artifacts: Path,
) -> ServerSettings:
    return ServerSettings(
        database_url=baton_database.app_url,
        port=console_port,
        oidc_issuer=keycloak_server.issuer(console_realm.name),
        oidc_client_id=console_realm.client_id,
        oidc_client_secret=console_realm.client_secret,
        checkpoint_sink=artifacts / "checkpoints",
    )


@pytest.fixture(scope="session")
def baton_server(baton_settings: ServerSettings, artifacts: Path) -> Iterator[BatonServer]:
    with BatonServer(baton_settings, log=artifacts / "server.log") as server:
        yield server


@pytest.fixture(scope="session")
def acme(
    baton_server: BatonServer, baton_settings: ServerSettings, keycloak_server: Keycloak, console_realm: ConsoleRealm
) -> Acme:
    return build_acme(baton_settings, keycloak_server, console_realm.name)


@pytest.fixture
def ana(acme: Acme, tmp_path: Path) -> Iterator[Seat]:
    taken = seat(acme, tmp_path, "ana", "ana-mbp", "macos")
    yield taken
    revoke(taken)


@pytest.fixture
def ben(acme: Acme, tmp_path: Path) -> Iterator[Seat]:
    taken = seat(acme, tmp_path, "ben", "ben-xps", "linux")
    yield taken
    revoke(taken)


@pytest.fixture
def lea(acme: Acme, tmp_path: Path) -> Iterator[Seat]:
    taken = seat(acme, tmp_path, "lea", "lea-mbp", "macos")
    yield taken
    revoke(taken)


@pytest.fixture
def cara(acme: Acme, tmp_path: Path) -> Iterator[Seat]:
    taken = seat(acme, tmp_path, "cara", "cara-tp", "linux")
    yield taken
    revoke(taken)


@pytest.fixture
def policy(acme: Acme) -> Iterator[Any]:
    """Change a project's policy for one scenario; the original document comes back afterwards."""
    changed: list[tuple[str, dict[str, Any]]] = []

    def change(project: str = "acme/payments", **fields: Any) -> dict[str, Any]:
        before = acme.members["lea"].api.call("getProjectPolicy", path={"projectId": acme.project(project).id})
        changed.append((project, before.expect(200).json()["document"]))
        return acme.set_policy(project, reason="the scenario needs this policy for its criterion", **fields)

    yield change
    for project, document in reversed(changed):
        acme.set_policy(project, reason="the scenario's policy change is undone", **document)
