"""Every baton distribution of a release requires the others at exactly that release's version.

A published CLI that accepted any SDK could install next to an SDK of another release, whose models and operations
differ. So the workspace distributions under packages/ share one version, and each requirement on another of them,
in its dependencies or in an extra, is ``==`` that version. A release bump changes the versions and the pins
together, and this test fails when one of them is left behind.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[2]


def _projects() -> dict[str, dict[str, Any]]:
    """The [project] table of each workspace distribution, by its normalized name."""
    projects: dict[str, dict[str, Any]] = {}
    for path in sorted((ROOT / "packages").glob("*/pyproject.toml")):
        project: dict[str, Any] = tomllib.loads(path.read_text(encoding="utf-8"))["project"]
        projects[canonicalize_name(project["name"])] = project
    return projects


def _requirements(project: dict[str, Any]) -> list[str]:
    """The distribution's requirements: its dependencies, then those of every extra."""
    extras: dict[str, list[str]] = project.get("optional-dependencies", {})
    dependencies: list[str] = project.get("dependencies", [])
    return [*dependencies, *(line for lines in extras.values() for line in lines)]


def test_a_baton_distribution_requires_the_others_at_exactly_the_release_version() -> None:
    projects = _projects()
    versions = {project["name"]: project["version"] for project in projects.values()}
    assert len(versions) >= 2, f"expected the workspace distributions under packages/, found {sorted(versions)}"
    assert len(set(versions.values())) == 1, f"one release, one version: {versions}"
    release = next(iter(versions.values()))
    loose: list[str] = []
    for project in projects.values():
        for line in _requirements(project):
            requirement = Requirement(line)
            if canonicalize_name(requirement.name) in projects and str(requirement.specifier) != f"=={release}":
                loose.append(f"{project['name']} requires {line!r}; pin it: {requirement.name}=={release}")
    assert loose == []
