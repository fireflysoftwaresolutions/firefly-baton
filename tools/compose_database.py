"""Prepare the database of the local development stack in one command: install, role passwords, URLs, migrations.

After ``tools/compose_secrets.py`` and ``docker compose -f deploy/compose/compose.yaml up --detach --wait``, this:

1. checks that the stack's PostgreSQL answers;
2. runs ``deploy/postgres/install.sql`` as the stack's superuser: roles, schemas and extensions;
3. gives the login roles ``baton_owner`` (runs the migrations) and ``baton_app`` (what the server connects as) their
   passwords, generated once and kept in ``deploy/compose/.runtime/database.env``, which git ignores;
4. writes that file: ``BATON_OWNER_URL`` and ``PYFLY_DATA_RELATIONAL_URL``, readable by you only;
5. runs the migrations as ``baton_owner`` (``alembic upgrade head`` in ``packages/server``).

Every step is safe to repeat: the installation keeps what exists, the passwords stay those the file holds, and the
migrations do only what is missing. So after a failure, fix what it names and run it again. No password is ever put
on a command line or printed; the passwords reach PostgreSQL on psql's standard input.

Then start the server with the stack's settings:

    set -a; . deploy/compose/.runtime/server.env; . deploy/compose/.runtime/database.env; set +a
    PYFLY_SERVER_HOST=127.0.0.1 uv run baton-server

On Linux with chat connectors on (``PYFLY_BATON_MCP_OAUTH_ENABLED=true``), use ``PYFLY_SERVER_HOST=0.0.0.0``:
Keycloak's container calls the broker at the Docker bridge's gateway there, not at the loopback
(deploy/compose/compose.yaml), so keep the server's port closed to other machines.

Usage: uv run python tools/compose_database.py [--port 5432] [--compose-file deploy/compose/compose.yaml]
                                               [--project-name <compose project>]

Exit codes: 0 the database is ready, 2 a step failed (the message says which and what to do).
"""

from __future__ import annotations

import argparse
import os
import secrets
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import quote, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILE = ROOT / "deploy/compose/compose.yaml"
INSTALL = ROOT / "deploy/postgres/install.sql"
SERVER = ROOT / "packages/server"
DATABASE_ENV = "database.env"
OWNER_URL, APP_URL = "BATON_OWNER_URL", "PYFLY_DATA_RELATIONAL_URL"
AGAIN = "fix the cause, then run this again (every step is safe to repeat)"
LOOPBACK = "127.0.0.1"
LINUX_BROKER_HOST = "0.0.0.0"  # noqa: S104 - only with chat connectors on, and the instructions say to firewall it


class SetupError(Exception):
    """A step failed; the message says which, what went wrong, and what to do."""


@dataclass(frozen=True)
class Result:
    returncode: int
    stdout: str
    stderr: str


class Runner(Protocol):
    def __call__(
        self, argv: Sequence[str], *, input: str | None, env: Mapping[str, str] | None, cwd: Path | None
    ) -> Result: ...


def run_command(argv: Sequence[str], *, input: str | None, env: Mapping[str, str] | None, cwd: Path | None) -> Result:
    done = subprocess.run(
        list(argv), input=input, env=dict(env) if env is not None else None, cwd=cwd, capture_output=True, text=True
    )
    return Result(done.returncode, done.stdout, done.stderr)


@dataclass(frozen=True)
class Stack:
    compose_file: Path = COMPOSE_FILE
    project_name: str | None = None
    port: int = 5432

    @property
    def runtime(self) -> Path:
        """Where compose.yaml's env_file entries point: ``.runtime/`` beside it."""
        return self.compose_file.parent / ".runtime"

    def compose(self) -> list[str]:
        named = ["-p", self.project_name] if self.project_name else []
        return ["docker", "compose", "-f", str(self.compose_file), *named]

    def psql(self) -> list[str]:
        return [
            *self.compose(),
            *("exec", "-T", "postgres", "psql", "--username=baton", "--dbname=baton"),
            *("-v", "ON_ERROR_STOP=1", "--quiet"),
        ]


def _password() -> str:
    return secrets.token_hex(24)


def _last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else "no output"


def _run(
    runner: Runner,
    argv: Sequence[str],
    *,
    input: str | None = None,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
) -> Result:
    try:
        return runner(argv, input=input, env=env, cwd=cwd)
    except FileNotFoundError as error:
        raise SetupError(
            f"{argv[0]} is not on the PATH: install Docker Desktop or Colima and start it, then run this again"
        ) from error


def broker_reach(platform: str | None = None) -> str:
    """What the server needs on Linux once chat connectors are on, as compose_secrets.py says it (the tool runs as a
    script, so it imports no sibling): there ``host.docker.internal`` is the Docker bridge's gateway, which a server on
    the loopback never answers. Nothing on macOS and Windows, where Colima and Docker Desktop forward it to the
    loopback."""
    if not (sys.platform if platform is None else platform).startswith("linux"):
        return ""
    return (
        f" (on Linux, with chat connectors on: PYFLY_SERVER_HOST={LINUX_BROKER_HOST}, since Keycloak's container calls"
        " the broker at the Docker bridge's gateway; keep its port closed to other machines)"
    )


def _url(role: str, password: str, port: int) -> str:
    return f"postgresql+asyncpg://{role}:{quote(password, safe='')}@127.0.0.1:{port}/baton"


def prepare(
    stack: Stack,
    runner: Runner = run_command,
    *,
    password: Callable[[], str] = _password,
    say: Callable[[str], None] = print,
) -> None:
    """Make the stack's database ready for the server; raise :class:`SetupError` with what to do when a step fails."""
    shown = stack.runtime.relative_to(ROOT) if stack.runtime.is_relative_to(ROOT) else stack.runtime
    if not (stack.runtime / "postgres.env").is_file():
        raise SetupError(
            f"the stack has no secrets yet ({shown}/postgres.env is missing): run uv run python "
            f"tools/compose_secrets.py, then {' '.join(stack.compose())} up --detach --wait, then this again"
        )
    ready = _run(
        runner, [*stack.compose(), "exec", "-T", "postgres", "pg_isready", "--username=baton", "--dbname=baton"]
    )
    if ready.returncode != 0:
        raise SetupError(
            f"PostgreSQL of the stack does not answer ({_last_line(ready.stderr or ready.stdout)}): start the stack "
            f"with {' '.join(stack.compose())} up --detach --wait, then run this again"
        )

    installed = _run(runner, stack.psql(), input=INSTALL.read_text(encoding="utf-8"))
    if installed.returncode != 0:
        raise SetupError(
            f"deploy/postgres/install.sql failed: {_last_line(installed.stderr or installed.stdout)}. Nothing after "
            f"it ran; {AGAIN}"
        )
    say("installed the roles, schemas and extensions (deploy/postgres/install.sql)")

    path = stack.runtime / DATABASE_ENV
    existing = read_environment(path) if path.is_file() else {}
    held = {
        name: unquote(urlsplit(existing[name]).password or "") for name in (OWNER_URL, APP_URL) if existing.get(name)
    }
    owner, app = held.get(OWNER_URL) or password(), held.get(APP_URL) or password()
    statements = f"ALTER ROLE baton_owner PASSWORD '{owner}';\nALTER ROLE baton_app PASSWORD '{app}';\n"
    if "'" in owner + app:
        raise SetupError(f"{shown}/{DATABASE_ENV} holds a password with a quote: remove the file, then run this again")
    changed = _run(runner, stack.psql(), input=statements)
    if changed.returncode != 0:
        raise SetupError(f"setting the role passwords failed: {_last_line(changed.stderr or changed.stdout)}; {AGAIN}")
    kept = f"kept from .runtime/{DATABASE_ENV}" if len(held) == 2 else "new"
    say(f"set the passwords of baton_owner and baton_app ({kept})")

    urls = {**existing, OWNER_URL: _url("baton_owner", owner, stack.port), APP_URL: _url("baton_app", app, stack.port)}
    _write(path, urls)
    say(f"wrote {shown}/{DATABASE_ENV}")

    migrated = _run(
        runner,
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        env={**os.environ, APP_URL: urls[OWNER_URL]},
        cwd=SERVER,
    )
    output = migrated.stderr + migrated.stdout
    if migrated.returncode != 0:
        raise SetupError(
            f"the migrations failed: {_last_line(output)}. The roles and .runtime/{DATABASE_ENV} are in place; {AGAIN}"
        )
    upgrades = [line.split("]", 1)[-1].strip() for line in output.splitlines() if "Running upgrade" in line]
    if upgrades:
        say(f"migrated ({len(upgrades)} ran): {upgrades[-1].removeprefix('INFO').strip()}")
    else:
        say("migrated: the database already has the newest migration")
    say(
        f"next: set -a; . {shown}/server.env; . {shown}/{DATABASE_ENV}; set +a; "
        f"PYFLY_SERVER_HOST={LOOPBACK} uv run baton-server{broker_reach()}"
    )


def read_environment(path: Path) -> dict[str, str]:
    """``NAME=value`` lines, as compose_secrets.py writes them (the tool runs as a script, so it imports no sibling)."""
    variables: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        name, separator, value = line.partition("=")
        if separator and name.strip() and not name.lstrip().startswith("#"):
            variables[name.strip()] = value
    return variables


def _write(path: Path, variables: Mapping[str, str]) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("".join(f"{key}={value}\n" for key, value in variables.items()))
    path.chmod(0o600)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("BATON_POSTGRES_PORT") or 5432),
        help="the host port the stack publishes PostgreSQL on (default: BATON_POSTGRES_PORT, else 5432)",
    )
    parser.add_argument("--compose-file", type=Path, default=COMPOSE_FILE, help="the stack's compose file")
    parser.add_argument("--project-name", help="the compose project, when you started the stack with -p")
    arguments = parser.parse_args(argv)
    stack = Stack(
        compose_file=arguments.compose_file.resolve(), project_name=arguments.project_name, port=arguments.port
    )
    try:
        prepare(stack)
    except SetupError as error:
        print(f"compose_database: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
