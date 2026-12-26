"""Wire paths: POSIX, repository relative, NFC (docs/architecture/claims.md, ADR 0022).

The client turns every host path into the wire form with ``to_wire_path``; the server checks it with
``validate_wire_path``, which never repairs.
"""

from __future__ import annotations

import re
import unicodedata

from baton_protocol.paths.errors import InvalidPathError
from baton_protocol.paths.text import (
    DRIVE,
    MAX_LENGTH,
    MAX_SEGMENT_LENGTH,
    MAX_SEGMENTS,
    fold,
    has_control,
    nfc,
)

_LONG_PATH_PREFIX = re.compile(r"^//[?.]/(UNC/)?", re.IGNORECASE)


def validate_wire_path(path: str) -> str:
    """Return ``path`` when it is a valid wire path; raise ``InvalidPathError`` otherwise."""
    if path == "":
        raise InvalidPathError("empty", "the path is empty")
    if len(path) > MAX_LENGTH:
        raise InvalidPathError("length", f"the path is longer than {MAX_LENGTH} characters")
    if path.startswith("/"):
        raise InvalidPathError("absolute", "the path is absolute; send it relative to the repository root")
    if "\\" in path or has_control(path):
        raise InvalidPathError("character", "the path holds a backslash or a control character")
    if DRIVE.match(path):
        raise InvalidPathError("drive", "the path starts with a drive letter")
    if not unicodedata.is_normalized("NFC", path):
        raise InvalidPathError("not-nfc", "the path is not in Unicode NFC")
    segments = path.split("/")
    if len(segments) > MAX_SEGMENTS:
        raise InvalidPathError("segments", f"the path has more than {MAX_SEGMENTS} segments")
    for segment in segments:
        if segment == "":
            raise InvalidPathError("empty-segment", "the path has an empty segment")
        if segment == ".":
            raise InvalidPathError("dot-segment", "the path has a '.' segment")
        if segment == "..":
            raise InvalidPathError("dot-dot", "the path has a '..' segment")
        if len(segment) > MAX_SEGMENT_LENGTH:
            raise InvalidPathError("segment-length", f"a segment is longer than {MAX_SEGMENT_LENGTH} characters")
    return path


def path_key(path: str, *, case_sensitive: bool = False) -> tuple[str, ...]:
    """The comparison key of a valid wire path as segments, casefolded unless the project is case sensitive."""
    segments = path.split("/")
    if case_sensitive:
        return tuple(segments)
    return tuple(fold(segment) for segment in segments)


def ancestor_keys(key: tuple[str, ...]) -> tuple[str, ...]:
    """Every prefix of a path key joined by ``/``, from the root (``''``) to the path itself.

    The candidate query of a check looks up claim patterns whose prefix key is one of these.
    """
    return tuple("/".join(key[:size]) for size in range(len(key) + 1))


def _split_host_path(path: str) -> tuple[str, list[str]]:
    """Split a host path into its anchor (drive, UNC share or ``/``; empty when relative) and its segments."""
    text = path.replace("\\", "/")
    text = _LONG_PATH_PREFIX.sub(lambda match: "//" if match.group(1) else "", text, count=1)
    if DRIVE.match(text):
        anchor, rest = text[0].upper() + ":", text[2:]
    elif text.startswith("//"):
        parts = text[2:].split("/", 2)
        anchor = "//" + "/".join(parts[:2])
        rest = parts[2] if len(parts) > 2 else ""
    elif text.startswith("/"):
        anchor, rest = "/", text
    else:
        anchor, rest = "", text
    return anchor, [segment for segment in rest.split("/") if segment not in ("", ".")]


def _resolve(segments: list[str]) -> list[str] | None:
    """Resolve ``..`` lexically; None when a ``..`` climbs above the first segment."""
    resolved: list[str] = []
    for segment in segments:
        if segment == "..":
            if not resolved:
                return None
            resolved.pop()
        else:
            resolved.append(segment)
    return resolved


def to_wire_path(root: str, path: str, *, case_insensitive: bool = False) -> str | None:
    """Turn a host path into the wire path relative to the repository ``root``; None when it is outside.

    ``root`` is the repository root as ``git rev-parse --show-toplevel`` gives it; ``path`` is what the tool named,
    absolute or relative to the root. ``case_insensitive`` compares the root prefix without case, as on Windows
    and on case-insensitive volumes. Symbolic links are never followed: the caller retries once with the real path
    of both sides when this returns None (ADR 0022).
    """
    root_anchor, root_segments = _split_host_path(root)
    path_anchor, path_segments = _split_host_path(path)
    resolved_root = _resolve(root_segments)
    if resolved_root is None:
        return None
    if path_anchor == "":
        relative = _resolve(path_segments)
    else:
        if case_insensitive:
            same_anchor = path_anchor.casefold() == root_anchor.casefold()
        else:
            same_anchor = path_anchor == root_anchor
        absolute = _resolve(path_segments)
        if not same_anchor or absolute is None or len(absolute) <= len(resolved_root):
            return None
        compare = fold if case_insensitive else nfc
        head = absolute[: len(resolved_root)]
        if [compare(a) for a in head] != [compare(b) for b in resolved_root]:
            return None
        relative = absolute[len(resolved_root) :]
    if not relative:
        return None
    return nfc("/".join(relative))
