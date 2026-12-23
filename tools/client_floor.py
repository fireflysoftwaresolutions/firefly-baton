"""Run client suites on the clients' Python floor, with the versions uv.lock pins.

The workspace lock covers Python 3.13 and later because the server needs 3.13, so ``uv sync`` cannot build an
environment for the clients' floor (3.11, ADR 0002). This exports the locked versions of the given packages'
dependencies and of the ``test`` group, installs them with the packages (editable) into ``.venv-floor`` on the
requested Python, and runs tools/pytest_suites.py there. A locked version that does not install on the floor
fails here, which is the point. Backports that only the floor needs (the lock has no Python 3.11 markers) are
resolved at install time.

Usage: uv run python tools/client_floor.py [--python 3.11] PACKAGE_DIRECTORY [...] [-- PYTEST_ARGUMENTS ...]
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPORT = ["uv", "export", "--locked", "--no-hashes", "--no-header", "--no-emit-workspace"]


def package_name(directory: Path) -> str:
    project = tomllib.loads((directory / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    name: str = project["name"]
    return name


def interpreter(environment: Path) -> Path:
    return environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _run(command: list[str]) -> None:
    print("+ " + " ".join(command), flush=True)
    subprocess.run(command, cwd=ROOT, check=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--python", default="3.11", help="the Python version to run on (default 3.11)")
    parser.add_argument("--environment", default=".venv-floor", help="where to create the environment")
    parser.add_argument("directories", nargs="+", help="package directories, such as packages/protocol")
    raw = sys.argv[1:] if argv is None else argv
    split = raw.index("--") if "--" in raw else len(raw)
    arguments = parser.parse_args(raw[:split])
    pytest_arguments = raw[split:]

    directories = [Path(directory) for directory in arguments.directories]
    environment = ROOT / arguments.environment
    packages = [argument for directory in directories for argument in ("--package", package_name(ROOT / directory))]
    with tempfile.TemporaryDirectory() as scratch:
        dependencies = Path(scratch) / "dependencies.txt"
        tests = Path(scratch) / "test.txt"
        # Every extra of the packages, so the floor runs what their extras add too (the CLI's folder watcher).
        _run([*EXPORT, "--no-dev", "--all-extras", *packages, "--output-file", str(dependencies)])
        _run([*EXPORT, "--only-group", "test", "--output-file", str(tests)])
        _run(["uv", "venv", "--clear", "--python", arguments.python, str(environment)])
        editable = [argument for directory in directories for argument in ("--editable", str(directory))]
        _run(
            [
                "uv", "pip", "install", "--python", str(interpreter(environment)),
                "--requirements", str(dependencies), "--requirements", str(tests), *editable,
            ]
        )  # fmt: skip
    suites = [str(directory) for directory in directories]
    command = [str(interpreter(environment)), "tools/pytest_suites.py", *suites, *pytest_arguments]
    print("+ " + " ".join(command), flush=True)
    return subprocess.call(command, cwd=ROOT)


if __name__ == "__main__":
    sys.exit(main())
