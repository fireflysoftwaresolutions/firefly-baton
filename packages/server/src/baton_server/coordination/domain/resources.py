"""Parts of documents and datasets (claims.md "Documents, parts and datasets", ADR 0031).

Overlap is decided from addresses only, never from contents (R43.6). A part is named by a scheme and a canonical
value; two parts of one document overlap by the scheme table, and parts named by different schemes (other than a
sheet and its ranges), or a heading by id against one by text, are a *possible* overlap: listed to both holders,
never a conflict. A dataset is an OpenLineage ``{namespace, name}`` with an optional partition.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from baton_protocol.paths import InvalidResourceError

MAX_PART_VALUE = 600
MAX_HEADING_LEVELS = 12
MAX_HEADING_TEXT = 200
MAX_PART_ID = 300
MAX_PARTITION_PAIRS = 10

_A1 = re.compile(r"^\$?([A-Z]{1,3})\$?([0-9]{1,7})(?::\$?([A-Z]{1,3})\$?([0-9]{1,7}))?$")
_PAGES = re.compile(r"^([1-9][0-9]{0,5})(?:-([1-9][0-9]{0,5}))?$")
_PARTITION_KEY = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_CREDENTIALS = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://[^/@]*@")
_WHITE_SPACE = re.compile(r"\s+")


class PartScheme(StrEnum):
    HEADING = "heading"
    CONTENT_CONTROL = "content_control"
    BOOKMARK = "bookmark"
    SHEET = "sheet"
    RANGE = "range"
    NAMED_RANGE = "named_range"
    SLIDE = "slide"
    PAGE = "page"
    BLOCK = "block"
    TEXT_QUOTE = "text_quote"


_ID_SCHEMES = frozenset(
    {PartScheme.CONTENT_CONTROL, PartScheme.BOOKMARK, PartScheme.SLIDE, PartScheme.BLOCK, PartScheme.NAMED_RANGE}
)


class Overlap(StrEnum):
    NONE = "none"
    CERTAIN = "certain"
    POSSIBLE = "possible"


@dataclass(frozen=True, slots=True)
class PartSelector:
    """One part of one document: its scheme, its canonical value (the key and the comparison) and a readable label."""

    scheme: PartScheme
    value: str
    label: str | None = None


def _refuse(reason: str, detail: str) -> InvalidResourceError:
    return InvalidResourceError(reason, detail)


def _text(value: str) -> str:
    """NFC with every run of white space as one space, trimmed (quote-normalization-v1, ADR 0032)."""
    return _WHITE_SPACE.sub(" ", unicodedata.normalize("NFC", value)).strip()


def _identifier(value: object) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_PART_ID or _text(value) != value:
        raise _refuse("part-id", "a part id is 1 to 300 characters without surrounding white space")
    return value


def _column(letters: str) -> int:
    number = 0
    for letter in letters:
        number = number * 26 + (ord(letter) - ord("A") + 1)
    return number


def parse_part(
    scheme: str,
    *,
    id: str | None = None,
    path: Sequence[str] | None = None,
    sheet: str | None = None,
    range: str | None = None,
    pages: str | None = None,
    quote: Mapping[str, object] | None = None,
    label: str | None = None,
) -> PartSelector:
    """The ``PartSelector`` of the contract in canonical form; raises ``InvalidResourceError`` (422)."""
    try:
        kind = PartScheme(scheme)
    except ValueError:
        raise _refuse("part-scheme", f"unknown part scheme {scheme!r}") from None
    if label is not None and len(label) > MAX_HEADING_TEXT:
        raise _refuse("part-label", "a part label is at most 200 characters")
    if kind is PartScheme.HEADING:
        if id is not None:
            value = f"id={_identifier(id)}"
        elif path is not None and 1 <= len(path) <= MAX_HEADING_LEVELS:
            texts = [_text(text) for text in path]
            if any(not 1 <= len(text) <= MAX_HEADING_TEXT for text in texts):
                raise _refuse("part-heading", "a heading text is 1 to 200 characters")
            value = "path=" + "/".join(text.replace("/", "%2F") for text in texts)
        else:
            raise _refuse("part-heading", "a heading part names its id or 1 to 12 heading texts")
    elif kind in _ID_SCHEMES:
        if id is None:
            raise _refuse("part-id", f"a {kind.value} part names its id")
        value = f"id={_identifier(id)}"
    elif kind is PartScheme.SHEET:
        if sheet is not None:
            value = f"sheet={_sheet_name(sheet)}"
        elif id is not None:
            value = f"id={_identifier(id)}"
        else:
            raise _refuse("part-sheet", "a sheet part names its sheet or its id")
    elif kind is PartScheme.RANGE:
        if sheet is None:
            raise _refuse("part-sheet", "a range part names its sheet")
        match = _A1.match((range or "").upper())
        if match is None:
            raise _refuse("part-range", "a range part names an A1 range such as B2:D40")
        first, last = match.group(1) + match.group(2), (match.group(3) or "") + (match.group(4) or "")
        value = f"{_sheet_name(sheet)}!{first}" + (f":{last}" if last else "")
    elif kind is PartScheme.PAGE:
        match = _PAGES.match(pages or "")
        if match is None:
            raise _refuse("part-pages", "a page part names one page or a range such as 3-5")
        start = int(match.group(1))
        end = int(match.group(2) or start)
        if end < start:
            raise _refuse("part-pages", "a page range ends at or after its start")
        value = f"pages={start}-{end}"
    else:
        exact = quote.get("exact") if quote is not None else None
        if not isinstance(exact, str) or not 1 <= len(exact) <= 500:
            raise _refuse("part-quote", "a text quote part carries a TextQuoteSelector with its exact text")
        prefix, suffix = quote.get("prefix") or "", quote.get("suffix") or ""  # type: ignore[union-attr]
        if not isinstance(prefix, str) or not isinstance(suffix, str) or len(prefix) > 64 or len(suffix) > 64:
            raise _refuse("part-quote", "a quote's prefix and suffix are at most 64 characters")
        joined = "\x1f".join((_text(prefix), _text(exact), _text(suffix)))
        value = "quote=" + hashlib.sha256(joined.encode("utf-8")).hexdigest()
    if len(value) > MAX_PART_VALUE:
        raise _refuse("part-length", "a part's canonical value is at most 600 characters")
    return PartSelector(kind, value, label)


def _sheet_name(name: str) -> str:
    text = unicodedata.normalize("NFC", name)
    if not 1 <= len(text) <= 100 or "!" in text:
        raise _refuse("part-sheet", "a sheet name is 1 to 100 characters without '!'")
    return text


def _rectangle(value: str) -> tuple[str, int, int, int, int]:
    sheet, _, cells = value.rpartition("!")
    first, _, last = cells.partition(":")
    match_first = re.match(r"([A-Z]+)([0-9]+)", first)
    match_last = re.match(r"([A-Z]+)([0-9]+)", last or first)
    if match_first is None or match_last is None:
        raise ValueError("a stored range is canonical")
    columns = sorted((_column(match_first.group(1)), _column(match_last.group(1))))
    rows = sorted((int(match_first.group(2)), int(match_last.group(2))))
    return sheet, columns[0], columns[1], rows[0], rows[1]


def _pages(value: str) -> tuple[int, int]:
    start, _, end = value.removeprefix("pages=").partition("-")
    return int(start), int(end)


def _segments(value: str) -> list[str]:
    return value.removeprefix("path=").split("/")


def parts_overlap(a: PartSelector | None, b: PartSelector | None) -> Overlap:
    """Two claims on one document; ``None`` is a claim on the whole document, which overlaps every part (rule 1)."""
    if a is None or b is None:
        return Overlap.CERTAIN
    if {a.scheme, b.scheme} == {PartScheme.SHEET, PartScheme.RANGE}:
        sheet, cells = (a, b) if a.scheme is PartScheme.SHEET else (b, a)
        if not sheet.value.startswith("sheet="):
            return Overlap.POSSIBLE
        return Overlap.CERTAIN if _rectangle(cells.value)[0] == sheet.value.removeprefix("sheet=") else Overlap.NONE
    if a.scheme is not b.scheme:
        return Overlap.POSSIBLE
    if a.scheme is PartScheme.HEADING:
        a_path, b_path = a.value.startswith("path="), b.value.startswith("path=")
        if a_path != b_path:
            return Overlap.POSSIBLE
        if not a_path:
            return Overlap.CERTAIN if a.value == b.value else Overlap.NONE
        mine, theirs = _segments(a.value), _segments(b.value)
        shorter = min(len(mine), len(theirs))
        return Overlap.CERTAIN if mine[:shorter] == theirs[:shorter] else Overlap.NONE
    if a.scheme is PartScheme.SHEET and a.value.split("=", 1)[0] != b.value.split("=", 1)[0]:
        return Overlap.POSSIBLE
    if a.scheme is PartScheme.RANGE:
        sheet_a, left_a, right_a, top_a, bottom_a = _rectangle(a.value)
        sheet_b, left_b, right_b, top_b, bottom_b = _rectangle(b.value)
        shared = sheet_a == sheet_b and left_a <= right_b and left_b <= right_a and top_a <= bottom_b
        return Overlap.CERTAIN if shared and top_b <= bottom_a else Overlap.NONE
    if a.scheme is PartScheme.PAGE:
        start_a, end_a = _pages(a.value)
        start_b, end_b = _pages(b.value)
        return Overlap.CERTAIN if start_a <= end_b and start_b <= end_a else Overlap.NONE
    return Overlap.CERTAIN if a.value == b.value else Overlap.NONE


@dataclass(frozen=True, slots=True)
class DatasetRef:
    """An OpenLineage dataset name with its partition, pairs sorted by key (the canonical form)."""

    namespace: str
    name: str
    partition: tuple[tuple[str, str], ...] = ()

    def key(self) -> str:
        pairs = "".join(f";{key}={value}" for key, value in self.partition)
        return f"dataset:{self.namespace}/{self.name}{pairs}"


def parse_dataset(namespace: str, name: str, partition: Sequence[Mapping[str, str]] = ()) -> DatasetRef:
    """The contract's ``DatasetRef``; refuses credentials in the address (R42.5) and repeated partition keys."""
    namespace = unicodedata.normalize("NFC", namespace)
    name = unicodedata.normalize("NFC", name)
    if _CREDENTIALS.match(namespace) or _CREDENTIALS.match(name):
        raise _refuse("credentials-in-address", "a dataset address never carries credentials")
    if not 1 <= len(namespace) <= 300 or not 1 <= len(name) <= 1000:
        raise _refuse("dataset", "a dataset namespace is 1 to 300 characters and its name 1 to 1,000")
    if len(partition) > MAX_PARTITION_PAIRS:
        raise _refuse("dataset-partition", "a partition holds at most 10 pairs")
    pairs: dict[str, str] = {}
    for pair in partition:
        key, value = pair.get("key", ""), pair.get("value", "")
        if not _PARTITION_KEY.match(key) or not 1 <= len(value) <= 200:
            raise _refuse("dataset-partition", "a partition key is 1 to 100 of [A-Za-z0-9_.-], its value 1 to 200")
        if key in pairs:
            raise _refuse("dataset-partition", f"the partition key {key} is given twice")
        pairs[key] = value
    return DatasetRef(namespace, name, tuple(sorted(pairs.items())))


def datasets_overlap(a: DatasetRef, b: DatasetRef) -> bool:
    """Same namespace; equal names or an object storage prefix (``…/``) over the other; and partitions that agree
    on every key they share (a claim without a partition overlaps every partition of its name)."""
    if a.namespace != b.namespace:
        return False
    names = (
        a.name == b.name
        or (a.name.endswith("/") and b.name.startswith(a.name))
        or (b.name.endswith("/") and a.name.startswith(b.name))
    )
    if not names:
        return False
    theirs = dict(b.partition)
    return all(theirs.get(key, value) == value for key, value in a.partition)
