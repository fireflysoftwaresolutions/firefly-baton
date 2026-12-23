"""tools/compose_database.py against a recording runner: what it runs, in which order, what it writes, what it never
prints, and the recovery each failure names. A real run against the stack is in the tool's docstring."""

from __future__ import annotations

import os
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from tools.compose_database import ROOT, Result, SetupError, Stack, main, prepare
from tools.compose_secrets import write_secrets


@dataclass
class Call:
    argv: list[str]
    input: str | None
    env: Mapping[str, str] | None
    cwd: Path | None


@dataclass
class Runner:
    """Answers each command by its first distinctive word; records every call."""

    answers: dict[str, Result] = field(default_factory=dict[str, Result])
    calls: list[Call] = field(default_factory=list[Call])

    def __call__(
        self, argv: Sequence[str], *, input: str | None, env: Mapping[str, str] | None, cwd: Path | None
    ) -> Result:
        self.calls.append(Call(list(argv), input, env, cwd))
        for word, answer in self.answers.items():
            if word in argv:
                return answer
        return Result(0, "", "")

    def named(self, word: str) -> list[Call]:
        return [call for call in self.calls if word in call.argv]


def _stack(tmp_path: Path, port: int = 5432) -> Stack:
    compose = tmp_path / "compose" / "compose.yaml"
    compose.parent.mkdir()
    compose.write_text("services: {}\n", encoding="utf-8")
    write_secrets(compose.parent / ".runtime")
    return Stack(compose_file=compose, project_name="baton-sandbox", port=port)


def _database_env(stack: Stack) -> dict[str, str]:
    lines = (stack.runtime / "database.env").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines)


def test_installs_sets_the_role_passwords_writes_the_urls_and_migrates_in_that_order(tmp_path: Path) -> None:
    stack = _stack(tmp_path, port=55432)
    runner = Runner(answers={"alembic": Result(0, "", "INFO  Running upgrade 0043 -> 0044, item templates\n")})
    said: list[str] = []

    prepare(stack, runner, say=said.append)

    compose = ["docker", "compose", "-f", str(stack.compose_file), "-p", "baton-sandbox"]
    psql = [*compose, "exec", "-T", "postgres", "psql", "--username=baton", "--dbname=baton", "-v", "ON_ERROR_STOP=1"]
    assert [call.argv[: len(compose) + 3] for call in runner.calls[:3]] == [[*compose, "exec", "-T", "postgres"]] * 3
    assert runner.calls[0].argv[len(compose) + 3] == "pg_isready"
    install, passwords, migrate = runner.calls[1:]
    assert install.argv == [*psql, "--quiet"]
    assert install.input == (ROOT / "deploy/postgres/install.sql").read_text(encoding="utf-8")
    assert passwords.argv == [*psql, "--quiet"]
    urls = _database_env(stack)
    owner, app = urlsplit(urls["BATON_OWNER_URL"]), urlsplit(urls["PYFLY_DATA_RELATIONAL_URL"])
    assert passwords.input == (
        f"ALTER ROLE baton_owner PASSWORD '{owner.password}';\nALTER ROLE baton_app PASSWORD '{app.password}';\n"
    )
    assert (owner.scheme, owner.username, owner.hostname, owner.port, owner.path) == (
        "postgresql+asyncpg",
        "baton_owner",
        "127.0.0.1",
        55432,
        "/baton",
    )
    assert (app.username, app.port) == ("baton_app", 55432)
    assert owner.password != app.password
    assert all(len(secret or "") == 48 for secret in (owner.password, app.password))
    assert migrate.argv[1:] == ["-m", "alembic", "upgrade", "head"]
    assert migrate.cwd == ROOT / "packages/server"
    assert migrate.env is not None
    assert migrate.env["PYFLY_DATA_RELATIONAL_URL"] == urls["BATON_OWNER_URL"]
    assert said[-2] == "migrated (1 ran): Running upgrade 0043 -> 0044, item templates"
    assert said[-1].startswith("next: set -a; . ")


@pytest.mark.parametrize(("platform", "on_linux"), [("linux", True), ("darwin", False)])
def test_on_linux_the_next_step_says_where_the_server_listens_once_chat_connectors_are_on(
    platform: str, on_linux: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # On Linux host.docker.internal is the Docker bridge's gateway, which a server on the loopback never answers.
    stack = _stack(tmp_path)
    monkeypatch.setattr("sys.platform", platform)
    said: list[str] = []

    prepare(stack, Runner(), say=said.append)

    linux = (
        " (on Linux, with chat connectors on: PYFLY_SERVER_HOST=0.0.0.0, since Keycloak's container calls the broker"
        " at the Docker bridge's gateway; keep its port closed to other machines)"
    )
    assert said[-1].startswith("next: set -a; . ")
    assert said[-1].endswith(f"; set +a; PYFLY_SERVER_HOST=127.0.0.1 uv run baton-server{linux if on_linux else ''}")


def test_a_second_run_keeps_the_passwords_and_says_the_database_is_current(tmp_path: Path) -> None:
    stack = _stack(tmp_path)
    prepare(stack, Runner(), say=lambda _line: None)
    first = _database_env(stack)
    (stack.runtime / "database.env").write_text(
        (stack.runtime / "database.env").read_text(encoding="utf-8") + "BATON_EXTRA=kept\n", encoding="utf-8"
    )
    said: list[str] = []

    prepare(stack, Runner(), say=said.append)

    second = _database_env(stack)
    assert second == {**first, "BATON_EXTRA": "kept"}
    assert "set the passwords of baton_owner and baton_app (kept from .runtime/database.env)" in said
    assert "migrated: the database already has the newest migration" in said


def test_no_password_reaches_a_command_line_or_the_output(tmp_path: Path) -> None:
    stack = _stack(tmp_path)
    runner = Runner()
    said: list[str] = []

    prepare(stack, runner, say=said.append)

    secrets = [urlsplit(url).password or "" for url in _database_env(stack).values()]
    postgres = (stack.runtime / "postgres.env").read_text(encoding="utf-8").split("=", 1)[1].strip()
    for secret in [*secrets, postgres]:
        assert all(secret not in " ".join(call.argv) for call in runner.calls)
        assert all(secret not in line for line in said)


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_only_the_owner_can_read_the_database_urls(tmp_path: Path) -> None:
    stack = _stack(tmp_path)

    prepare(stack, Runner(), say=lambda _line: None)

    assert stat.S_IMODE((stack.runtime / "database.env").stat().st_mode) == 0o600


def test_without_the_stacks_secrets_it_runs_nothing_and_names_the_first_command(tmp_path: Path) -> None:
    compose = tmp_path / "compose.yaml"
    compose.write_text("services: {}\n", encoding="utf-8")
    runner = Runner()

    with pytest.raises(SetupError, match=r"uv run python tools/compose_secrets\.py"):
        prepare(Stack(compose_file=compose), runner, say=lambda _line: None)

    assert runner.calls == []


def test_a_stopped_stack_is_named_with_the_command_that_starts_it(tmp_path: Path) -> None:
    stack = _stack(tmp_path)
    runner = Runner(answers={"pg_isready": Result(1, "", 'service "postgres" is not running\n')})

    with pytest.raises(SetupError) as raised:
        prepare(stack, runner, say=lambda _line: None)

    assert str(raised.value) == (
        f'PostgreSQL of the stack does not answer (service "postgres" is not running): start the stack with '
        f"docker compose -f {stack.compose_file} -p baton-sandbox up --detach --wait, then run this again"
    )
    assert len(runner.calls) == 1
    assert not (stack.runtime / "database.env").exists()


def test_a_failed_installation_shows_what_postgresql_said_and_writes_no_urls(tmp_path: Path) -> None:
    stack = _stack(tmp_path)
    runner = Runner(answers={"--quiet": Result(3, "", "psql:<stdin>:42: ERROR:  permission denied to create role\n")})

    with pytest.raises(SetupError) as raised:
        prepare(stack, runner, say=lambda _line: None)

    assert str(raised.value) == (
        "deploy/postgres/install.sql failed: psql:<stdin>:42: ERROR:  permission denied to create role. "
        "Nothing after it ran; fix the cause, then run this again (every step is safe to repeat)"
    )
    assert not (stack.runtime / "database.env").exists()


def test_a_failed_migration_keeps_the_urls_and_says_how_to_retry(tmp_path: Path) -> None:
    stack = _stack(tmp_path)
    failure = "sqlalchemy.exc.OperationalError: connection refused\n"
    runner = Runner(answers={"alembic": Result(1, "", f"Traceback (most recent call last):\n{failure}")})

    with pytest.raises(SetupError) as raised:
        prepare(stack, runner, say=lambda _line: None)

    assert str(raised.value) == (
        "the migrations failed: sqlalchemy.exc.OperationalError: connection refused. The roles and "
        ".runtime/database.env are in place; fix the cause, then run this again (every step is safe to repeat)"
    )
    assert (stack.runtime / "database.env").exists()


def test_docker_missing_is_named_with_what_to_install(tmp_path: Path) -> None:
    stack = _stack(tmp_path)

    def no_docker(argv: Sequence[str], *, input: str | None, env: Mapping[str, str] | None, cwd: Path | None) -> Result:
        raise FileNotFoundError(argv[0])

    with pytest.raises(SetupError, match=r"^docker is not on the PATH: install Docker Desktop or Colima"):
        prepare(stack, no_docker, say=lambda _line: None)


def test_main_prints_the_failure_on_stderr_and_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    compose = tmp_path / "compose.yaml"
    compose.write_text("services: {}\n", encoding="utf-8")

    code = main(["--compose-file", str(compose)])

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert captured.err.startswith("compose_database: the stack has no secrets yet")


def test_it_runs_as_the_docs_write_it_a_script_path_from_the_repository_root() -> None:
    import subprocess
    import sys

    plain = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}  # as a person's shell has it
    done = subprocess.run(
        [sys.executable, "tools/compose_database.py", "--help"],
        cwd=ROOT,
        env=plain,
        capture_output=True,
        text=True,
        check=False,
    )

    assert done.returncode == 0, done.stderr
    assert "--project-name" in done.stdout
