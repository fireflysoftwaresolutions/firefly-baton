"""Fail when pyfly would come from anywhere but the git tag the server declares.

PyPI's ``pyfly`` is an unrelated project (ADR 0002). The server declares pyfly once, as a git source in
packages/server/pyproject.toml. This check reads that declaration and uv.lock, and with ``--installed`` the
current environment, and fails if any of them points at another index, repository or revision.

Usage: uv run python tools/check_pyfly_source.py [--installed]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from importlib import metadata
from pathlib import Path
from typing import Any, Protocol, cast

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/fireflyframework/fireflyframework-pyfly.git"
COMMIT = re.compile(r"[0-9a-f]{40}")


class InstalledDistribution(Protocol):
    """What this check reads from an installed distribution (``importlib.metadata.Distribution``)."""

    @property
    def version(self) -> str: ...

    def read_text(self, filename: str) -> str | None: ...


def declared_tag(server_pyproject: dict[str, Any]) -> tuple[str | None, list[str]]:
    """The tag the server declares for pyfly, or the problem with its declaration."""
    source = server_pyproject.get("tool", {}).get("uv", {}).get("sources", {}).get("pyfly")
    expected = f'pyfly = {{ git = "{REPOSITORY}", tag = "<tag>" }}'
    if not isinstance(source, dict):
        return None, [f"packages/server/pyproject.toml declares no pyfly source; add {expected} to [tool.uv.sources]"]
    source = cast(dict[str, Any], source)
    if source.get("git") != REPOSITORY:
        return None, [f"packages/server/pyproject.toml takes pyfly from {source}; it must be {expected}"]
    tag = source.get("tag")
    if not isinstance(tag, str) or not tag or set(source) != {"git", "tag"}:
        return None, [f"packages/server/pyproject.toml must pin pyfly to a tag and nothing else: {expected}"]
    return tag, []


def locked_commit(lock: dict[str, Any], tag: str | None) -> tuple[str | None, list[str]]:
    """The commit uv.lock resolves pyfly to, or the problems with how it resolves it."""
    packages = [package for package in lock.get("package", []) if package.get("name") == "pyfly"]
    if not packages:
        return None, ["uv.lock holds no pyfly package; run `uv lock`"]
    problems: list[str] = []
    commits: list[str] = []
    for package in packages:
        version = package.get("version", "?")
        source = package.get("source", {})
        git = source.get("git")
        if not isinstance(git, str):
            problems.append(f"uv.lock resolves pyfly {version} from {source}, not from {REPOSITORY}")
            continue
        url, _, commit = git.partition("#")
        repository, _, query = url.partition("?")
        if repository != REPOSITORY:
            problems.append(f"uv.lock resolves pyfly {version} from {repository}, not from {REPOSITORY}")
        if tag is not None and query != f"tag={tag}":
            problems.append(f"uv.lock resolves pyfly at {query or 'no revision'}, not at tag={tag}; run `uv lock`")
        if not COMMIT.fullmatch(commit):
            problems.append(f"uv.lock records no commit for pyfly {version}")
        else:
            commits.append(commit)
    commit = commits[0] if len(commits) == 1 and not problems else None
    return commit, problems


def installed_problems(distribution: InstalledDistribution | None, tag: str | None, commit: str | None) -> list[str]:
    """The problems with the pyfly installed in this environment, compared with the lock."""
    if distribution is None:
        return ["pyfly is not installed in this environment; run `uv sync --locked`"]
    raw = distribution.read_text("direct_url.json")
    if raw is None:
        return [f"the installed pyfly {distribution.version} came from an index, not from {REPOSITORY}"]
    direct_url = json.loads(raw)
    vcs = direct_url.get("vcs_info", {})
    problems: list[str] = []
    if direct_url.get("url") != REPOSITORY or vcs.get("vcs") != "git":
        problems.append(f"the installed pyfly came from {direct_url.get('url')}, not from {REPOSITORY}")
    if commit is not None and vcs.get("commit_id") != commit:
        problems.append(f"the installed pyfly is commit {vcs.get('commit_id')}, the lock says {commit}")
    if tag is not None and vcs.get("requested_revision") != tag:
        problems.append(f"the installed pyfly was requested at {vcs.get('requested_revision')}, not at {tag}")
    return problems


def _installed_distribution() -> InstalledDistribution | None:
    try:
        return metadata.distribution("pyfly")
    except metadata.PackageNotFoundError:
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--installed", action="store_true", help="also check the pyfly installed here")
    arguments = parser.parse_args(argv)

    server = tomllib.loads((ROOT / "packages/server/pyproject.toml").read_text(encoding="utf-8"))
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    tag, problems = declared_tag(server)
    commit, lock_problems = locked_commit(lock, tag)
    problems += lock_problems
    if arguments.installed:
        problems += installed_problems(_installed_distribution(), tag, commit)

    if problems:
        for problem in problems:
            print(f"pyfly source: {problem}", file=sys.stderr)
        return 1
    where = "lock and environment" if arguments.installed else "lock"
    print(f"pyfly source: {REPOSITORY} at tag {tag}, commit {commit} ({where})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
