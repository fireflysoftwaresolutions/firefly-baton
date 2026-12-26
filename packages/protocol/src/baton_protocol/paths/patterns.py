"""Claim and branch patterns: validation and the stored normal form (docs/architecture/claims.md)."""

from __future__ import annotations

from dataclasses import dataclass

from baton_protocol.paths.errors import InvalidPatternError
from baton_protocol.paths.overlap import SEGMENT_WILDCARD, covers
from baton_protocol.paths.text import (
    DRIVE,
    GLOB_FORBIDDEN,
    MAX_LENGTH,
    MAX_SEGMENT_LENGTH,
    MAX_SEGMENTS,
    fold,
    is_control,
    nfc,
)


@dataclass(frozen=True, slots=True)
class Pattern:
    """A validated pattern and the keys the server stores for it.

    ``pattern`` is the pattern as written after validation; ``key`` is the comparison key as segments, with the
    coverage closure (a trailing ``**``) for path patterns and without it for branch patterns.
    """

    pattern: str
    key: tuple[str, ...]
    is_literal: bool

    @property
    def pattern_key(self) -> str:
        return "/".join(self.key)

    @property
    def prefix_key(self) -> str:
        """The leading segments of the key that contain no ``*``; empty when the first one has a ``*``."""
        prefix: list[str] = []
        for segment in self.key:
            if "*" in segment:
                break
            prefix.append(segment)
        return "/".join(prefix)

    @property
    def root_like(self) -> bool:
        return self.prefix_key == ""

    def covers_path(self, key: tuple[str, ...]) -> bool:
        """True when this path pattern covers the path whose key (``path_key``, same case rule) is given."""
        return covers(self.key, key)


def _refuse(reason: str, detail: str) -> InvalidPatternError:
    return InvalidPatternError(
        reason,
        f"{detail}. Allowed: segments separated by '/', each '**' or literal characters and '*'; "
        "no '?', '[', ']', '{', '}', '\\', '..', absolute paths or control characters.",
    )


def _segments(written: str) -> list[str]:
    text = nfc(written)
    if len(text) > MAX_LENGTH:
        raise _refuse("length", f"the pattern is longer than {MAX_LENGTH} characters")
    if text.startswith("/"):
        raise _refuse("absolute", "the pattern is absolute")
    if DRIVE.match(text):
        raise _refuse("drive", "the pattern starts with a drive letter")
    segments: list[str] = []
    for segment in text.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            raise _refuse("dot-dot", "the pattern has a '..' segment")
        if segment == SEGMENT_WILDCARD and segments and segments[-1] == SEGMENT_WILDCARD:
            continue
        if len(segment) > MAX_SEGMENT_LENGTH:
            raise _refuse("segment-length", f"a segment is longer than {MAX_SEGMENT_LENGTH} characters")
        for character in segment:
            if (character in GLOB_FORBIDDEN and character != "*") or is_control(character):
                raise _refuse("character", f"the pattern holds the character U+{ord(character):04X}")
        segments.append(segment)
    if not segments:
        raise _refuse("empty", "the pattern is empty")
    if len(segments) > MAX_SEGMENTS:
        raise _refuse("segments", f"the pattern has more than {MAX_SEGMENTS} segments")
    return segments


def parse_pattern(written: str, *, case_sensitive: bool = False, branch: bool = False) -> Pattern:
    """Validate a pattern and compute its keys.

    Raises ``InvalidPatternError``. ``case_sensitive`` follows the project's ``path_case`` policy (default
    insensitive). Branch patterns use the same rules without the coverage closure: ``feat/x`` does not cover
    ``feat/x/y``.
    """
    segments = _segments(written)
    pattern = "/".join(segments)
    is_literal = not any("*" in segment for segment in segments)
    key_segments = segments if case_sensitive else [fold(segment) for segment in segments]
    if not branch and key_segments[-1] != SEGMENT_WILDCARD:
        key_segments = [*key_segments, SEGMENT_WILDCARD]
    return Pattern(pattern=pattern, key=tuple(key_segments), is_literal=is_literal)
