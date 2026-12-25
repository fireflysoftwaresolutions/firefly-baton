"""A result as people name it, beside its id (``ResultRef``): a title from its details by kind, never from a finding's
statement, which is its author's text (D434).

A title is a name, not text to show as it is: it reaches agents only through ``sanitize_inline()`` in a fixed slot.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Final
from urllib.parse import unquote, urlsplit

from pyfly.domain import ValueObject

from baton_server.ledger.domain.results import ResultDetails, ResultKind

TITLE_LIMIT: Final = 200
SHA_PREFIX: Final = 12
_TOPIC_PREFIXES: Final = ("topic:", "question:")


@dataclass(frozen=True, slots=True)
class ResultLabel(ValueObject):
    """``ResultRef``: a result's id, kind and title (null when its details name nothing)."""

    id: uuid.UUID
    kind: ResultKind
    title: str | None


def _file_name(uri: str | None) -> str | None:
    """The last segment of a URI's path, percent-decoded; None when its path names no file."""
    if not uri:
        return None
    segments = [segment for segment in urlsplit(uri).path.split("/") if segment]
    return unquote(segments[-1]) if segments else None


def _joined(*parts: str | None) -> str | None:
    found = [part for part in parts if part]
    return " ".join(found) if found else None


def _topic(topic: str | None) -> str | None:
    if topic is None:
        return None
    for prefix in _TOPIC_PREFIXES:
        if topic.startswith(prefix):
            return topic.removeprefix(prefix) or None
    return topic or None


def _named(kind: ResultKind, details: ResultDetails, topic: str | None) -> str | None:
    match kind:
        case ResultKind.FINDING:
            return _topic(topic)
        case ResultKind.DECISION:
            return details.question
        case ResultKind.ANALYSIS:
            return _file_name(details.method_uri)
        case ResultKind.DATASET_VERSION:
            return details.dataset.name if details.dataset is not None else None
        case ResultKind.DOCUMENT_VERSION | ResultKind.REPORT | ResultKind.DECK:
            return _file_name(details.uri)
        case ResultKind.FILE:
            return details.path
        case ResultKind.COMMIT:
            return details.sha[:SHA_PREFIX] if details.sha else None
        case ResultKind.PULL_REQUEST:
            return f"#{details.number}" if details.number is not None else None
        case ResultKind.RELEASE_TAG:
            return details.tag
        case ResultKind.DEPLOYMENT:
            return _joined(details.environment, details.deploy_version)
        case ResultKind.CI_RUN:
            return _joined(details.system, details.run_id)
        case ResultKind.TEST_REPORT:
            return details.format


def result_title(kind: ResultKind, details: ResultDetails, topic: str | None) -> str | None:
    """The result's name from its details: a finding's ``topic`` without its ``topic:`` or ``question:`` prefix (None
    without one); a decision's question; an analysis's method file name; a dataset version's dataset name; a document
    version's, report's or deck's file name from its URI; a file's path; a commit's first 12 characters of its sha; a
    pull request's ``#number``; a release tag's tag; a deployment's environment and version; a CI run's system and run
    id; a test report's format. Cut to 200 characters."""
    named = _named(kind, details, topic)
    return named[:TITLE_LIMIT] if named else None


_KIND_WORDS: Final = {ResultKind.CI_RUN: "CI run"}


# The kinds whose title baton derives from a value it validates (a commit's hex sha, a pull request's number, a test
# report's format), never from words a person or an agent chose.
_DERIVED_TITLES: Final = frozenset({ResultKind.COMMIT, ResultKind.PULL_REQUEST, ResultKind.TEST_REPORT})


def result_parts(label: ResultLabel) -> tuple[str, str | None]:
    """``result_words`` in two parts, for a slot that quotes what a person or an agent chose: baton's words, then the
    title they chose (``("report ", "EU pricing.docx")``); None for the title when baton's words name the result
    whole (``("commit 3cff637466e3", None)``, ``("a finding", None)``)."""
    kind = _KIND_WORDS.get(label.kind, label.kind.value.replace("_", " "))
    if not label.title:
        return f"{'an' if kind[0] in 'aeiou' else 'a'} {kind}", None
    if label.kind in _DERIVED_TITLES:
        return f"{kind} {label.title}", None
    return f"{kind} ", label.title


def result_words(label: ResultLabel) -> str:
    """A result as baton's own texts name it: its kind in words, then its title (``commit 3cff637466e3``, ``report EU
    pricing.docx``); its kind alone with its article when it has no title (``a finding``, ``an analysis``)."""
    words, title = result_parts(label)
    return f"{words}{title or ''}"


def check_parts(kind: str, outcome: str, result: ResultLabel) -> tuple[str, str | None]:
    """``check_words`` in two parts, as ``result_parts`` splits the result it checks: (``"tests passed on report "``,
    ``"EU pricing.docx"``), (``"tests passed on commit 3cff637466e3"``, None)."""
    words, title = result_parts(result)
    return f"{kind.replace('_', ' ')} {outcome} on {words}", title


def check_words(kind: str, outcome: str, result: ResultLabel) -> str:
    """A check as baton's own texts name it: its kind and outcome on the result it checks (``tests passed on commit
    3cff637466e3``); never its command."""
    words, title = check_parts(kind, outcome, result)
    return f"{words}{title or ''}"
