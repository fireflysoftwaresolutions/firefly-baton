"""The console's Playwright flows against a real server: PostgreSQL 17, Keycloak, and the server with its built console.

The flows of ``console/e2e`` run by default against the fixture server, which holds Acme at one moment in memory.
This command proves the same flows against the real thing: it starts a server of its own on a database and a Keycloak
realm of its own (``seed.demo_server``), serving the console's production build, builds the demo world there through
the public API only (``seed.seed_demo_world``: the fixture world's people, projects, items, claims, sessions and
inbox, under the same names), and then runs Playwright with ``BATON_E2E_BASE_URL`` pointing at that server.

The browser signs in through Keycloak's real login form, as the person a flow reads as: the people's passwords go to
Playwright in a file of their own (``BATON_E2E_PEOPLE``), readable by the user only, which is removed with the rest of
the run's folder.

    uv run python -m e2e.harness.console_flows [playwright arguments, such as a spec file or --project=desktop]

Build the console first (``npm run build`` in ``console/``). PostgreSQL and Keycloak come from Testcontainers, or
from the native services ``BATON_E2E_POSTGRES_URL`` and ``BATON_E2E_KEYCLOAK_URL`` name, as for the end-to-end suite.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

from e2e.harness.keycloak import Person, keycloak
from e2e.harness.paths import REPO_ROOT
from e2e.harness.postgres import postgres_17
from e2e.harness.seed import REFUNDS_SESSION, STUDY_SESSION, DemoWorld, demo_server, heartbeat, seed_demo_world

CONSOLE = REPO_ROOT / "console"
BUILT_CONSOLE = CONSOLE / "dist" / "console" / "browser"
BASE_URL_VARIABLE = "BATON_E2E_BASE_URL"
PEOPLE_VARIABLE = "BATON_E2E_PEOPLE"


def people_document(people: Mapping[str, Person]) -> dict[str, dict[str, str]]:
    """What the flows need to sign in as each person of the demo world: the person's key, as the fixture world names
    them (``lea``, ``omar``), to the username and password of their Keycloak account."""
    return {key: {"username": person.username, "password": person.password} for key, person in sorted(people.items())}


def write_people(world: DemoWorld, folder: Path) -> Path:
    """The people file of a run, readable and writable by the user only."""
    path = folder / "people.json"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        json.dump(people_document({key: console.person for key, console in world.consoles.items()}), file)
    return path


def write_tokens(world: DemoWorld, folder: Path) -> Path:
    """The tokens the flows act with as an agent, not a person, readable and writable by the user only, beside the
    people file: Ana's refunds session proposes her Refunds API handoff to Lea again after a flow answers it, as that
    session first did, so the next flow finds it as seeded, and Lea's study session does the same with her handoff of
    the study to Ben."""
    path = folder / "tokens.json"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        json.dump(
            {"ana-refunds": world.session_tokens[REFUNDS_SESSION], "lea-study": world.session_tokens[STUDY_SESSION]},
            file,
        )
    return path


# How often the agents of the demo world renew their sessions' leases while the flows run (heartbeatSession asks for
# every 30 s).
HEARTBEAT_SECONDS = 20.0


@contextmanager
def agents_at_work(world: DemoWorld, every: float = HEARTBEAT_SECONDS) -> Iterator[None]:
    """The demo world's agents heartbeat their sessions while the flows run, so the flows read them active, as the
    fixture world's are, however long the run takes."""
    stop = threading.Event()

    def beat() -> None:
        while not stop.wait(every):
            heartbeat(world)

    worker = threading.Thread(target=beat, name="demo-world-heartbeats", daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        worker.join()


def playwright_environment(base: Mapping[str, str], server_url: str, people: Path) -> dict[str, str]:
    """The environment of the Playwright run: the real server instead of the fixture server, and the people file."""
    return {**base, BASE_URL_VARIABLE: server_url, PEOPLE_VARIABLE: str(people)}


def run_flows(arguments: Sequence[str], *, log_dir: Path, console: Path = CONSOLE) -> int:
    with (
        postgres_17() as postgres,
        keycloak(log_dir) as provider,
        demo_server(postgres, provider, log_dir, extra={"PYFLY_BATON_CONSOLE_DIR": str(BUILT_CONSOLE)}) as target,
    ):
        world = seed_demo_world(target)
        sys.stdout.write(world.report.summary() + "\n")
        if world.report.refused:
            sys.stderr.write("the server refused part of the demo world, so the flows would not see the fixture's\n")
            return 1
        people = write_people(world, log_dir)
        write_tokens(world, log_dir)
        npx = shutil.which("npx") or "npx"
        command = [npx, "--no", "playwright", "test", *arguments]
        environment = playwright_environment(os.environ, target.settings.public_url, people)
        with agents_at_work(world):
            return subprocess.run(command, cwd=console, env=environment, check=False).returncode


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not (BUILT_CONSOLE / "index.html").is_file():
        sys.stderr.write(f"no built console at {BUILT_CONSOLE}: run npm run build in console/ first\n")
        return 2
    log_dir = Path(tempfile.mkdtemp(prefix="baton-console-flows-"))
    try:
        return run_flows(arguments, log_dir=log_dir)
    finally:
        kept = os.environ.get("BATON_E2E_KEEP_LOGS")
        if kept:
            shutil.copytree(
                log_dir,
                kept,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("people.json", "tokens.json", "*passwords*"),
            )
        shutil.rmtree(log_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
