"""The devkit handoff repository on disk, read only: its files, its HEAD commit, and the history of a file.

The importer never writes to the repository. git is optional: without it (a copied folder), every record carries
no commit, earlier versions of plans and policies are not found, and an unversioned file's version is its
modification time.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

_SHA = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
GIT_TIMEOUT = 120
# The folders whose files carry versions the importer reads from git history.
HISTORY_FOLDERS = ("projects", "initiatives", "plans", "policies", "registry.json")


@dataclass(frozen=True, slots=True)
class Revision:
    commit: str
    time: int
    text: str


class HandoffRepository:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        if not self.root.is_dir():
            raise FileNotFoundError(f"{root} is not a folder")
        self._git = shutil.which("git") if (self.root / ".git").exists() else None
        self._index: dict[str, list[tuple[str, int]]] | None = None
        self._head: str | None = self._run("rev-parse", "HEAD").strip() if self._git else None
        if self._head is not None and not _SHA.match(self._head):
            self._head = None

    @property
    def head(self) -> str | None:
        return self._head

    def fingerprint(self) -> str:
        """What names the repository without its local path (``imports.source_ref``): the SHA-256 of its first
        commit when it has git history, else of its folder name."""
        first = self._run("rev-list", "--max-parents=0", "HEAD").split() if self._git else []
        basis = first[-1] if first else self.root.name
        return "devkit:" + hashlib.sha256(basis.encode()).hexdigest()[:32]

    def rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def read(self, rel: str) -> str:
        return (self.root / rel).read_text(encoding="utf-8")

    def files(self, folder: str, pattern: str) -> list[str]:
        base = self.root / folder
        if not base.is_dir():
            return []
        return sorted(
            self.rel(p)
            for p in base.rglob(pattern)
            if p.is_file() and not any(part.startswith(".") for part in p.relative_to(self.root).parts)
        )

    def _commits(self) -> dict[str, list[tuple[str, int]]]:
        """Every file of the versioned folders -> the commits that changed it, newest first: one ``git log`` for
        the whole repository instead of one per file."""
        if self._index is None:
            index: dict[str, list[tuple[str, int]]] = {}
            if self._git:
                out = self._run("log", "--format=%x00%H %ct", "--name-only", "--no-renames", "--", *HISTORY_FOLDERS)
                for chunk in out.split("\x00"):
                    lines = [line for line in chunk.splitlines() if line.strip()]
                    if not lines:
                        continue
                    commit, _, when = lines[0].partition(" ")
                    if not (_SHA.match(commit) and when.isdigit()):
                        continue
                    for name in lines[1:]:
                        index.setdefault(name, []).append((commit, int(when)))
            self._index = index
        return self._index

    def changed_at(self, rel: str) -> int:
        """The time of the last commit that changed the file, or its modification time when it has none."""
        commits = self._commits().get(rel)
        return commits[0][1] if commits else int((self.root / rel).stat().st_mtime)

    def history(self, rel: str) -> list[Revision]:
        """Every committed version of the file, oldest first."""
        commits = list(reversed(self._commits().get(rel, [])))
        texts = self._blobs([f"{commit}:{rel}" for commit, _ in commits])
        return [Revision(commit, when, text) for (commit, when), text in zip(commits, texts, strict=True) if text]

    def _blobs(self, specs: list[str]) -> list[str]:
        """The text of each ``<commit>:<path>`` through one ``git cat-file --batch``; "" for one that is missing."""
        if not specs or not self._git:
            return [""] * len(specs)
        done = subprocess.run(  # noqa: S603 - a fixed git command on the repository the member chose
            [self._git, "-C", str(self.root), "cat-file", "--batch"],
            input=("\n".join(specs) + "\n").encode(),
            capture_output=True,
            timeout=GIT_TIMEOUT,
            check=False,
        )
        out, pos, texts = done.stdout, 0, []
        for _ in specs:
            end = out.index(b"\n", pos)
            header = out[pos:end].split()
            pos = end + 1
            if len(header) == 3 and header[2].isdigit():
                size = int(header[2])
                texts.append(out[pos : pos + size].decode("utf-8", "surrogateescape"))
                pos += size + 1
            else:
                texts.append("")
        return texts

    def _run(self, *args: str, check: bool = True) -> str:
        if self._git is None:
            raise RuntimeError("git is not available for the handoff repository")
        done = subprocess.run(  # noqa: S603 - a fixed git command on the repository the member chose
            [self._git, "-C", str(self.root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="surrogateescape",
            timeout=GIT_TIMEOUT,
            check=False,
        )
        if done.returncode != 0:
            if check:
                raise RuntimeError(f"git {args[0]} failed in the handoff repository: {done.stderr.strip()[:200]}")
            return ""
        return done.stdout
