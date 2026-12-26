"""Errors of the path, pattern and resource rules, each naming the problem type the server answers with."""

from __future__ import annotations


class PathRuleError(ValueError):
    """A value that breaks one of the wire rules; ``reason`` is a short stable word for tests and messages."""

    slug = "validation"

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


class InvalidPathError(PathRuleError):
    """A wire path the server refuses (422 ``invalid-path``)."""

    slug = "invalid-path"


class InvalidPatternError(PathRuleError):
    """A claim or branch pattern the server refuses (422 ``invalid-pattern``)."""

    slug = "invalid-pattern"


class InvalidResourceError(PathRuleError):
    """A resource key, document URI or named resource the server refuses (422 ``validation``)."""

    slug = "validation"
