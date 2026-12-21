"""Temporary git repositories that look like a team's checkout, with baton's git hooks installed by the real CLI.

Each repository has the remote of a bound project (``https://github.com/acme/payments.git`` by default), a first
commit, and its author's identity. git runs with the client machine's environment, so ``GIT_CONFIG_GLOBAL`` points at
the machine's own file: ``baton hooks install --git`` writes there, never into the developer's configuration.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from e2e.harness import processes
from e2e.harness.cli import ClientMachine

GIT_SECONDS = 60.0


@dataclass
class GitRepository:
    root: Path
    machine: ClientMachine

    @classmethod
    def create(
        cls,
        root: Path,
        machine: ClientMachine,
        *,
        remote: str = "https://github.com/acme/payments.git",
        author: tuple[str, str] = ("Ana", "ana@example.org"),
        files: Mapping[str, str] | None = None,
        branch: str = "main",
    ) -> GitRepository:
        root.mkdir(parents=True, exist_ok=True)
        repository = cls(root, machine)
        repository.git("init", f"--initial-branch={branch}")
        repository.git("config", "user.name", author[0])
        repository.git("config", "user.email", author[1])
        repository.git("config", "commit.gpgsign", "false")
        repository.git("remote", "add", "origin", remote)
        for path, text in (files or {"README.md": "# payments\n"}).items():
            repository.write(path, text)
        repository.git("add", "--all")
        repository.git("commit", "--no-verify", "--message", "chore: first commit")
        return repository

    def git(
        self,
        *arguments: str,
        check: bool = True,
        timeout: float = GIT_SECONDS,
        environment: Mapping[str, str] | None = None,
    ) -> processes.Completed:
        env = dict(environment) if environment is not None else self.machine.environment()
        completed = processes.run(["git", *arguments], cwd=self.root, env=env, timeout=timeout)
        if check and (completed.timed_out or completed.returncode != 0):
            raise AssertionError(f"git {' '.join(arguments)} failed ({completed.returncode}): {completed.stderr_text}")
        return completed

    def write(self, path: str, text: str) -> Path:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        return target

    def read(self, path: str) -> str:
        return (self.root / path).read_text(encoding="utf-8")

    def stage(self, *paths: str) -> None:
        self.git("add", "--", *paths)

    def commit(
        self, message: str, *, no_verify: bool = False, environment: Mapping[str, str] | None = None
    ) -> processes.Completed:
        """``git commit`` with its hooks; returns the result unchecked, because a stopped commit is an outcome.

        ``environment`` is the agent's shell (``SimulatedHost.bash_environment``) when an agent commits.
        """
        arguments = ["commit", "--message", message]
        if no_verify:
            arguments.append("--no-verify")
        return self.git(*arguments, check=False, environment=environment)

    def head(self) -> str:
        return self.git("rev-parse", "HEAD").stdout_text.strip()

    def parents(self, revision: str = "HEAD") -> list[str]:
        return self.git("rev-list", "--parents", "-n", "1", revision).stdout_text.split()[1:]

    def switch(self, branch: str, *, create: bool = True) -> None:
        self.git("switch", *(["--create"] if create else []), branch)

    def install_baton_hooks(self) -> processes.Completed:
        """``baton hooks install --git --repo`` from inside the repository (DevEx engineer)."""
        return self.machine.baton("hooks", "install", "--git", "--repo", cwd=self.root)

    def hook_configuration(self) -> dict[str, str]:
        """The config-defined hooks git sees for this repository: ``hook.<name>.command`` and ``.event``."""
        listed = self.git("config", "--get-regexp", r"^hook\.", check=False)
        entries: dict[str, str] = {}
        for line in listed.stdout_text.splitlines():
            key, _, value = line.partition(" ")
            entries[key] = value
        return entries
