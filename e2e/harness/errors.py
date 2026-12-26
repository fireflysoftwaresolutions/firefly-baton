"""The one signal for "the product slice this needs is not built yet"."""

from __future__ import annotations


class FeatureMissingError(Exception):
    """A scenario reached a part of baton that does not exist yet.

    Raised by the harness when an entry point is not installed, a route answers the framework's own 404 (no problem
    type, so no baton handler served it), a file of another owner has not landed, or a command is unknown. Scenarios
    that wait for a slice are marked ``waits_for``; the suite's conftest turns exactly this exception into a strict
    expected failure, so any other failure stays red and a pass forces the marker's removal.
    """

    def __init__(self, what: str) -> None:
        super().__init__(what)
        self.what = what
