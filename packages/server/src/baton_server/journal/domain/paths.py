"""The path a read of the journal filters by (R9.6, AC-48): a path, or a folder followed by ``/**``.

A read finds the entries naming a path that overlaps the filter: the path itself, one of its folders, or a path
under it. A folder followed by ``/**`` therefore reads as the folder: ``src/api/**`` finds ``src/api/users.py``.
Any other ``*`` is refused: the filter takes a path, not the claim pattern language, and a ``*`` would otherwise
match only a name that holds it.

The keys follow the project's path case (``path_case``), as the keys stored with each entry do: the path as written
for a case-sensitive project, casefolded for any other. A read that names no project spans projects of both kinds,
so it matches both forms.
"""

from __future__ import annotations

from dataclasses import dataclass

from baton_protocol.paths import InvalidPathError, path_key, validate_wire_path

FOLDER_GLOB = "**"


@dataclass(frozen=True, slots=True)
class PathKeys:
    """The keys a read by path matches: ``key``, and ``exact`` too when it differs (a read naming no project)."""

    key: str
    exact: str | None = None


def filter_path(path: str) -> str:
    """The wire path a read by ``path`` matches by overlap: ``path`` without trailing ``/**`` segments. Raises
    ``InvalidPathError``: ``glob`` for any other ``*``, or the wire rule the path breaks."""
    segments = path.split("/")
    while len(segments) > 1 and segments[-1] == FOLDER_GLOB:
        segments.pop()
    if any("*" in segment for segment in segments):
        raise InvalidPathError(
            "glob", "the path filter takes a path, or a folder followed by '/**'; other uses of '*' are not supported"
        )
    return validate_wire_path("/".join(segments))


def path_keys(path: str, *, case_sensitive: bool | None) -> PathKeys:
    """The keys of a valid wire path under the project's path case; ``None`` (no project named) matches both."""
    exact = "/".join(path_key(path, case_sensitive=True))
    folded = "/".join(path_key(path, case_sensitive=False))
    if case_sensitive is True:
        return PathKeys(exact)
    if case_sensitive is False or exact == folded:
        return PathKeys(folded)
    return PathKeys(folded, exact)
