"""Check that the committed brand files are exactly what ``brand/tools/build.mjs`` builds from ``brand/tokens.json``.

The build writes the mark, the lockups, the favicons, the banners, ``tokens.css``, the contrast report and the asset
manifest. This copies ``brand/`` to a temporary folder (with ``brand/tools/node_modules`` linked, not copied), runs
the build there, and compares every file of the copy with the repository's: a file the build changed, created or
removed means the committed outputs are stale, so the check fails and names them. The repository is never written.

The build is deterministic across platforms: the same sources give the same bytes on macOS and Linux.

Usage: uv run python tools/ci_brand_check.py [--brand DIR] [--node PROGRAM]
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = Path("tools") / "build.mjs"
DEPENDENCIES = Path("tools") / "node_modules"
BUILD_SECONDS = 300


def snapshot(folder: Path) -> dict[str, str]:
    """The SHA-256 of every file under ``folder`` by its relative POSIX path, without ``node_modules``."""
    hashes: dict[str, str] = {}
    for file in sorted(folder.rglob("*")):
        relative = file.relative_to(folder)
        if "node_modules" in relative.parts or file.is_dir():
            continue
        hashes[relative.as_posix()] = hashlib.sha256(file.read_bytes()).hexdigest()
    return hashes


def drift(committed: dict[str, str], built: dict[str, str]) -> list[str]:
    """How the built files differ from the committed ones, one line per file, in path order."""
    lines: list[str] = []
    for path in sorted(committed.keys() | built.keys()):
        if path not in built:
            lines.append(f"removed by the build: {path}")
        elif path not in committed:
            lines.append(f"created by the build: {path}")
        elif committed[path] != built[path]:
            lines.append(f"changed by the build: {path}")
    return lines


def build_copy(brand: Path, workspace: Path, node: str) -> tuple[Path, subprocess.CompletedProcess[str]]:
    copy = workspace / "brand"
    shutil.copytree(brand, copy, ignore=shutil.ignore_patterns("node_modules"))
    os.symlink(brand / DEPENDENCIES, copy / DEPENDENCIES, target_is_directory=True)
    completed = subprocess.run(
        [node, str(copy / BUILD_SCRIPT)],
        cwd=workspace,
        capture_output=True,
        text=True,
        timeout=BUILD_SECONDS,
        check=False,
    )
    return copy, completed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check that the committed brand files match the brand build.")
    parser.add_argument("--brand", type=Path, default=ROOT / "brand", help="the brand folder (default: brand/)")
    parser.add_argument("--node", default="node", help="the Node.js program that runs the build")
    arguments = parser.parse_args(argv)
    brand: Path = arguments.brand.resolve()

    if not (brand / DEPENDENCIES).is_dir():
        print(f"{brand / DEPENDENCIES} is missing: run `npm ci` in {brand / 'tools'} first", file=sys.stderr)
        return 2
    committed = snapshot(brand)
    with tempfile.TemporaryDirectory(prefix="baton-brand-") as workspace:
        copy, completed = build_copy(brand, Path(workspace), arguments.node)
        if completed.returncode != 0:
            print(completed.stdout + completed.stderr, file=sys.stderr)
            print(f"the brand build failed with exit {completed.returncode}", file=sys.stderr)
            return 1
        built = snapshot(copy)
    found = drift(committed, built)
    if found:
        for line in found:
            print(line)
        print(
            f"{len(found)} brand file(s) differ from what the build makes: run `node brand/tools/build.mjs` and "
            "commit the result.",
            file=sys.stderr,
        )
        return 1
    print(f"{completed.stdout.strip()} The {len(committed)} committed brand files match the build.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
