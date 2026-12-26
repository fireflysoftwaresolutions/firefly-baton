"""Run pytest on the suites that have tests, and name the ones that have none yet.

A package skeleton has no tests until its owner writes them, and pytest exits with 5 when it collects nothing.
This runs pytest only on the paths that hold at least one test file (``python_files`` of the root pytest
configuration), so an empty suite is reported and skipped, while a suite whose test files collect nothing still
fails. Arguments after ``--`` go to pytest.

Usage: uv run python tools/pytest_suites.py PATH [PATH ...] [-- PYTEST_ARGUMENTS ...]
"""

from __future__ import annotations

import subprocess
import sys
import tomllib
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIPPED_DIRECTORIES = frozenset({".git", ".venv", "node_modules", "__pycache__"})


def configured_patterns() -> list[str]:
    configuration = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    patterns: list[str] = configuration["tool"]["pytest"]["ini_options"]["python_files"]
    return patterns


def has_test_files(path: Path, patterns: list[str]) -> bool:
    if path.is_file():
        return any(fnmatch(path.name, pattern) for pattern in patterns)
    if not path.is_dir():
        return False
    return any(
        not SKIPPED_DIRECTORIES.intersection(candidate.relative_to(path).parts)
        and any(fnmatch(candidate.name, pattern) for pattern in patterns)
        for candidate in path.rglob("*.py")
    )


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    split = arguments.index("--") if "--" in arguments else len(arguments)
    paths, pytest_arguments = arguments[:split], arguments[split + 1 :]
    if not paths:
        print(__doc__, file=sys.stderr)
        return 2

    patterns = configured_patterns()
    with_tests = [path for path in paths if has_test_files(Path(path), patterns)]
    for path in paths:
        if path not in with_tests:
            print(f"{path}: no tests yet, skipped")
    if not with_tests:
        print("No suite has tests yet.")
        return 0
    return subprocess.call([sys.executable, "-m", "pytest", *with_tests, *pytest_arguments])


if __name__ == "__main__":
    sys.exit(main())
