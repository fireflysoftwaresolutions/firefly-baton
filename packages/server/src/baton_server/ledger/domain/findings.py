"""Findings and their citations, and fact checks of them (R44.1, R44.2, R44.4, ADR 0032, D87, D89).

A finding is a result of kind ``finding``: a statement of up to 2,000 characters, a confidence, its topic or question,
and one or more citations. A citation names one target (a URI, a DOI, or a result: a document version, a dataset
version or an analysis), the retrieval time the client reports, optional HTTP validators, the quoted passage as a W3C
``TextQuoteSelector`` and an optional archive snapshot. baton never fetches a source (D87): every time and validator is
the client's report and decides nothing.

The statement and the quote (``exact`` of at most 500 characters, ``prefix`` and ``suffix`` of at most 64) are
erasable texts (D89); baton computes the quote's hash itself over ``quote-normalization-v1`` (NFC, every run of
Unicode white space replaced by one space, trimmed, no case folding), and only that hash enters the journal.

A fact check reports, per citation, what its client observed: ``unchanged`` (HTTP 304, or the passage found again),
``changed`` (the source answered and the passage is not there), ``gone`` (404 or 410) or ``unreachable``. When the
client sends the passage it found, or its hash, baton compares it with the citation's hash and stores neither the
passage nor the page; a report that contradicts its own passage is refused. All unchanged passes, any changed, gone or
unreachable fails, and a check of some citations only is partial.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import unicodedata
import uuid
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from pyfly.domain import AggregateRoot, Entity, ValueObject

from baton_protocol.canonical import format_time
from baton_protocol.problems import ProblemType
from baton_server.ledger.domain.refs import NodeRef, NodeType, Relation, source_key
from baton_server.ledger.domain.results import CheckOutcome
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.events import EntryDraft, TextField

STATEMENT_LIMIT: Final = 2_000
QUOTE_LIMIT: Final = 500
AFFIX_LIMIT: Final = 64
CITATION_LIMIT: Final = 50
URI_LIMIT: Final = 2_048
_WHITE_SPACE: Final = re.compile(r"\s+")
_DIGEST: Final = re.compile(r"^[0-9a-f]{64}$")
_DOI: Final = re.compile(r"^10\.[0-9]{4,9}/\S{1,300}$")
_TOPIC: Final = re.compile(r"^(question|topic):.{1,159}$")


def _bad(pointer: str, message: str) -> ValidationFailed:
    return ValidationFailed(message, errors=[(pointer, message)])


def normalize_quote(passage: str) -> str:
    """``quote-normalization-v1``: NFC, every run of Unicode white space as one space, trimmed; the case is kept."""
    return _WHITE_SPACE.sub(" ", unicodedata.normalize("NFC", passage)).strip()


def quote_sha256(passage: str) -> str:
    """The quote hash baton computes (ADR 0032): SHA-256 of the normalized passage, 64 lowercase hex digits."""
    return hashlib.sha256(normalize_quote(passage).encode("utf-8")).hexdigest()


class Confidence(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class CitationOutcome(StrEnum):
    UNCHANGED = "unchanged"
    CHANGED = "changed"
    GONE = "gone"
    UNREACHABLE = "unreachable"

    @property
    def answered(self) -> bool:
        """The source answered, so a passage can have been found again or not."""
        return self in (CitationOutcome.UNCHANGED, CitationOutcome.CHANGED)


@dataclass(frozen=True, slots=True)
class CitationTarget(ValueObject):
    """Exactly one of a URI, a DOI and a result (a document version, a dataset version or an analysis)."""

    uri: str | None = None
    doi: str | None = None
    result_id: uuid.UUID | None = None

    @classmethod
    def of(cls, *, uri: str | None = None, doi: str | None = None, result: uuid.UUID | None = None) -> CitationTarget:
        if sum(value is not None for value in (uri, doi, result)) != 1:
            raise _bad("/uri", "a citation names exactly one of uri, doi and result")
        if uri is not None and not 3 <= len(uri) <= URI_LIMIT:
            raise _bad("/uri", "a URI of 3 to 2,048 characters")
        if doi is not None and _DOI.match(doi) is None:
            raise _bad("/doi", "a DOI such as 10.1016/j.energy.2025.01.002")
        target = cls(uri, doi, result)
        target.key  # noqa: B018 - a URI that is not absolute is refused here, where its pointer is known
        return target

    @property
    def key(self) -> str:
        """``citations.target_key``: the normalized URI, ``doi:`` and the DOI, or ``result:`` and the result's id."""
        if self.result_id is not None:
            return f"result:{self.result_id}"
        try:
            return source_key(uri=self.uri, doi=self.doi)
        except ValueError as error:
            raise _bad("/uri", "an absolute URI with a host and no credentials") from error

    def node(self, results: Mapping[uuid.UUID, NodeRef]) -> NodeRef:
        """The trace node it was quoted from: the result's own node, else the source's ``uri`` node."""
        if self.result_id is not None:
            return results[self.result_id]
        return NodeRef.source(self.key)


@dataclass(frozen=True, slots=True)
class Quote(ValueObject):
    """A ``TextQuoteSelector`` checked against its limits, with the hash baton computed over ``exact``."""

    exact: str
    prefix: str | None
    suffix: str | None
    sha256: str

    @classmethod
    def of(
        cls, exact: str, *, prefix: str | None = None, suffix: str | None = None, client_sha256: str | None = None
    ) -> Quote:
        if not 1 <= len(exact) <= QUOTE_LIMIT:
            raise _bad("/selector/exact", "a quote of 1 to 500 characters")
        for name, value in (("prefix", prefix), ("suffix", suffix)):
            if value is not None and len(value) > AFFIX_LIMIT:
                raise _bad(f"/selector/{name}", f"a {name} of at most 64 characters")
        digest = quote_sha256(exact)
        if client_sha256 is not None and client_sha256 != digest:
            raise _bad("/quote_sha256", "not the SHA-256 of quote-normalization-v1 of the quote")
        return cls(exact, prefix or None, suffix or None, digest)


@dataclass(frozen=True, slots=True)
class NewCitation(ValueObject):
    """A citation as ``recordFinding`` receives it, after its ids were decoded."""

    target: CitationTarget
    retrieved_at: dt.datetime
    quote: Quote
    etag: str | None = None
    last_modified: str | None = None
    part: Mapping[str, Any] | None = None
    archive_url: str | None = None
    archive_at: dt.datetime | None = None


@dataclass(frozen=True, slots=True)
class CitationCheck(ValueObject):
    """One citation's outcome in a fact check, as stored: the hash of the passage found now, never the passage."""

    citation_id: uuid.UUID
    outcome: CitationOutcome
    observed_sha256: str | None = None
    http_status: int | None = None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"citation": str(self.citation_id), "outcome": self.outcome.value}
        if self.observed_sha256 is not None:
            out["observed_sha256"] = self.observed_sha256
        if self.http_status is not None:
            out["http_status"] = self.http_status
        return out


@dataclass(slots=True, eq=False)
class Citation(Entity[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored citation has its id
    finding_result_id: uuid.UUID
    ordinal: int
    target: CitationTarget
    retrieved_at: dt.datetime
    quote_sha256: str
    exact: TextField | None = None
    """None once erased, or when the organization keeps hashes only (``findings.store_quotes: false``)."""
    prefix: TextField | None = None
    suffix: TextField | None = None
    etag: str | None = None
    last_modified: str | None = None
    part: Mapping[str, Any] | None = None
    archive_url: str | None = None
    archive_at: dt.datetime | None = None
    latest_outcome: CitationOutcome | None = None
    latest_check_id: uuid.UUID | None = None
    latest_checked_at: dt.datetime | None = None

    @property
    def target_key(self) -> str:
        return self.target.key

    @property
    def node(self) -> NodeRef:
        return NodeRef.of(NodeType.CITATION, self.id)

    def checked(self, observed: CitationCheck, *, check_id: uuid.UUID, at: dt.datetime) -> None:
        """An independent fact check's outcome becomes the citation's latest; the marks are read from it."""
        self.latest_outcome = observed.outcome
        self.latest_check_id = check_id
        self.latest_checked_at = at


def observe(
    citation: Citation,
    outcome: CitationOutcome | str,
    *,
    observed_quote: str | None = None,
    observed_sha256: str | None = None,
    http_status: int | None = None,
    pointer: str,
) -> CitationCheck:
    """What a client observed for one citation, checked against its passage: the hash of a passage it sends, or the
    hash it sends, must agree with ``unchanged`` or ``changed``; a source that did not answer sends neither."""
    try:
        chosen = CitationOutcome(outcome)
    except ValueError as error:
        raise _bad(f"{pointer}/outcome", "unchanged, changed, gone or unreachable") from error
    if observed_quote is not None and len(observed_quote) > QUOTE_LIMIT:
        raise _bad(f"{pointer}/observed_quote", "a passage of at most 500 characters")
    if observed_sha256 is not None and _DIGEST.match(observed_sha256) is None:
        raise _bad(f"{pointer}/observed_quote_sha256", "a SHA-256 in 64 lowercase hexadecimal digits")
    digest = quote_sha256(observed_quote) if observed_quote is not None else observed_sha256
    if observed_quote is not None and observed_sha256 is not None and digest != observed_sha256:
        raise _bad(f"{pointer}/observed_quote_sha256", "not the hash of the observed passage")
    if digest is not None:
        if not chosen.answered:
            raise _bad(f"{pointer}/outcome", "a source that is gone or unreachable gives no passage")
        found_again = digest == citation.quote_sha256
        if found_again != (chosen is CitationOutcome.UNCHANGED):
            expected = "unchanged" if found_again else "changed"
            raise _bad(f"{pointer}/outcome", f"the observed passage makes this citation {expected}")
    return CitationCheck(citation.id, chosen, digest, http_status)


def fact_check(outcomes: Sequence[CitationOutcome], *, covered_all: bool) -> CheckOutcome:
    """R44.4: any changed, gone or unreachable fails; all unchanged passes, or is partial if some were not checked."""
    if any(outcome is not CitationOutcome.UNCHANGED for outcome in outcomes):
        return CheckOutcome.FAILED
    return CheckOutcome.PASSED if covered_all else CheckOutcome.PARTIAL


def fact_check_outcome(sent: str | None, outcomes: Sequence[CitationOutcome], *, covered_all: bool) -> CheckOutcome:
    """A fact check's outcome is the one its citations give (``fact_check``): a caller that sends none gets it, and
    one that sends another is refused at ``/outcome``."""
    follows = fact_check(outcomes, covered_all=covered_all)
    if sent is not None and sent != follows.value:
        raise _bad("/outcome", f"these citation outcomes make the fact check {follows.value}")
    return follows


def require_cited(citations: Sequence[object]) -> None:
    """R44.2: a finding without a citation is refused with 422 ``citation-required``."""
    if not citations:
        raise ValidationFailed(
            "A finding cites at least one source.",
            errors=[("/citations", "at least one citation")],
            slug=ProblemType.CITATION_REQUIRED,
        )


@dataclass(slots=True, eq=False)
class Finding(AggregateRoot[uuid.UUID]):
    """The finding of a result of kind ``finding`` (the result holds its attribution and verification state)."""

    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - the result's id
    org_id: uuid.UUID
    statement: TextField | None
    """None once erased."""
    project_id: uuid.UUID | None = None
    confidence: Confidence | None = None
    topic: str | None = None
    citations: list[Citation] = field(default_factory=list[Citation])

    @property
    def result_id(self) -> uuid.UUID:
        return self.id

    @property
    def node(self) -> NodeRef:
        return NodeRef.of(NodeType.FINDING, self.id)

    @classmethod
    def record(
        cls,
        *,
        result_id: uuid.UUID,
        org_id: uuid.UUID,
        project_id: uuid.UUID | None,
        statement: TextField,
        confidence: Confidence | str | None,
        topic: str | None,
        citations: Sequence[NewCitation],
        ids: Iterator[uuid.UUID],
        quotes: Sequence[StoredQuote],
    ) -> tuple[Finding, list[EntryDraft]]:
        """A finding with its citations in the order given. ``quotes`` are each citation's quote as stored erasable
        texts, all None when the organization keeps hashes only; ``ids`` gives each citation its id."""
        require_cited(citations)
        if len(citations) > CITATION_LIMIT:
            raise _bad("/citations", "at most 50 citations")
        if len(quotes) != len(citations):
            raise ValueError("one stored quote per citation")
        if not 1 <= len(statement.text) <= STATEMENT_LIMIT:
            raise _bad("/statement", "a statement of 1 to 2,000 characters")
        if topic is not None and _TOPIC.match(topic) is None:
            raise _bad("/topic", "question: or topic: and up to 159 characters")
        try:
            chosen = Confidence(confidence) if confidence is not None else None
        except ValueError as error:
            raise _bad("/confidence", "low, medium or high") from error
        found = cls(
            id=result_id, org_id=org_id, statement=statement, project_id=project_id, confidence=chosen, topic=topic
        )
        kept: list[TextField] = [statement]
        for ordinal, (new, stored) in enumerate(zip(citations, quotes, strict=True), start=1):
            quote = new.quote
            parts = (stored.exact, stored.prefix, stored.suffix)
            kept.extend(part for part in parts if part is not None)
            found.citations.append(
                Citation(
                    id=next(ids),
                    finding_result_id=result_id,
                    ordinal=ordinal,
                    target=new.target,
                    retrieved_at=new.retrieved_at,
                    quote_sha256=quote.sha256,
                    exact=parts[0],
                    prefix=parts[1],
                    suffix=parts[2],
                    etag=new.etag,
                    last_modified=new.last_modified,
                    part=new.part,
                    archive_url=new.archive_url,
                    archive_at=new.archive_at,
                )
            )
        payload: dict[str, Any] = {
            "confidence": chosen.value if chosen is not None else None,
            "topic": topic,
            "citations": [
                {
                    "citation": str(c.id),
                    "ordinal": c.ordinal,
                    "target_key": c.target_key,
                    "quote_sha256": c.quote_sha256,
                    "retrieved_at": format_time(c.retrieved_at),
                    "archive_url": c.archive_url,
                }
                for c in found.citations
            ],
        }
        return found, [EntryDraft("finding.recorded", "result", result_id, payload, tuple(kept))]

    def edges(self, results: Mapping[uuid.UUID, NodeRef]) -> list[tuple[NodeRef, Relation, NodeRef]]:
        """ADR 0032's trace of a finding: it cites each citation, each citation was quoted from its target, and the
        first citation's target is its primary source. ``results`` holds the node of every result it cites."""
        edges: list[tuple[NodeRef, Relation, NodeRef]] = []
        for c in self.citations:
            edges.append((self.node, Relation.CITES, c.node))
            edges.append((c.node, Relation.WAS_QUOTED_FROM, c.target.node(results)))
        if self.citations:
            edges.append((self.node, Relation.HAD_PRIMARY_SOURCE, self.citations[0].target.node(results)))
        return edges

    def citation(self, citation_id: uuid.UUID) -> Citation | None:
        return next((c for c in self.citations if c.id == citation_id), None)


@dataclass(frozen=True, slots=True)
class StoredQuote(ValueObject):
    """A citation's quote as erasable texts (D89); all None when the organization keeps hashes only."""

    exact: TextField | None = None
    prefix: TextField | None = None
    suffix: TextField | None = None
