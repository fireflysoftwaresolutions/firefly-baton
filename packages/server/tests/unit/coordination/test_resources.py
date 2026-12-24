"""Parts of documents and datasets: canonical values and overlap decided from addresses only (claims.md "Documents,
parts and datasets", ADR 0031)."""

import hashlib

import pytest

from baton_protocol.paths import InvalidResourceError
from baton_server.coordination.domain.resources import (
    DatasetRef,
    Overlap,
    datasets_overlap,
    parse_dataset,
    parse_part,
    parts_overlap,
)


def test_canonical_values_follow_the_scheme_table() -> None:
    assert parse_part("heading", path=["Market  sizing", "Europe/Asia"]).value == "path=Market sizing/Europe%2FAsia"
    assert parse_part("heading", id="h.7x2k").value == "id=h.7x2k"
    assert parse_part("range", sheet="Summary", range="$b$2:d40").value == "Summary!B2:D40"
    assert parse_part("page", pages="7").value == "pages=7-7"
    assert parse_part("sheet", sheet="Q4").value == "sheet=Q4"
    assert parse_part("slide", id="sld256").value == "id=sld256"


def test_a_text_quote_is_keyed_by_the_hash_of_its_normalized_prefix_exact_and_suffix() -> None:
    selector = parse_part(
        "text_quote", quote={"type": "TextQuoteSelector", "exact": " net  revenue\n", "prefix": "the"}
    )
    expected = hashlib.sha256(b"the\x1fnet revenue\x1f").hexdigest()
    assert selector.value == f"quote={expected}"


@pytest.mark.parametrize(
    ("scheme", "fields", "reason"),
    [
        ("range", {"range": "B2:D4"}, "part-sheet"),
        ("range", {"sheet": "S", "range": "B2:"}, "part-range"),
        ("page", {"pages": "9-3"}, "part-pages"),
        ("slide", {}, "part-id"),
        ("heading", {}, "part-heading"),
        ("heading", {"path": ["x"] * 13}, "part-heading"),
        ("nope", {"id": "x"}, "part-scheme"),
    ],
)
def test_a_part_without_the_fields_of_its_scheme_is_refused(
    scheme: str, fields: dict[str, object], reason: str
) -> None:
    with pytest.raises(InvalidResourceError) as refused:
        parse_part(scheme, **fields)  # type: ignore[arg-type]
    assert refused.value.reason == reason


def test_ranges_of_one_sheet_overlap_when_they_share_a_cell() -> None:
    """AC-207 (in part: the whole-sheet claim): Cell ranges overlap only when they share a cell."""
    first = parse_part("range", sheet="Summary", range="B2:D40")
    assert parts_overlap(first, parse_part("range", sheet="Summary", range="D40:E50")) is Overlap.CERTAIN
    assert parts_overlap(first, parse_part("range", sheet="Summary", range="E1:F2")) is Overlap.NONE
    assert parts_overlap(first, parse_part("range", sheet="Detail", range="B2:D40")) is Overlap.NONE
    assert parts_overlap(first, parse_part("range", sheet="Summary", range="AA1")) is Overlap.NONE


def test_a_sheet_overlaps_every_range_of_that_sheet_only() -> None:
    sheet = parse_part("sheet", sheet="Summary")
    assert parts_overlap(sheet, parse_part("range", sheet="Summary", range="Z9")) is Overlap.CERTAIN
    assert parts_overlap(parse_part("range", sheet="Other", range="Z9"), sheet) is Overlap.NONE


def test_heading_paths_overlap_by_whole_segment_prefix() -> None:
    europe = parse_part("heading", path=["Market sizing", "Europe"])
    assert parts_overlap(europe, parse_part("heading", path=["Market sizing"])) is Overlap.CERTAIN
    assert parts_overlap(europe, parse_part("heading", path=["Market sizing", "Europe", "DACH"])) is Overlap.CERTAIN
    assert parts_overlap(europe, parse_part("heading", path=["Market sizing", "Euro"])) is Overlap.NONE


def test_parts_named_by_different_schemes_are_a_possible_overlap_never_a_conflict() -> None:
    by_id = parse_part("heading", id="h.1")
    assert parts_overlap(by_id, parse_part("heading", path=["Intro"])) is Overlap.POSSIBLE
    assert parts_overlap(parse_part("bookmark", id="b1"), parse_part("page", pages="1-3")) is Overlap.POSSIBLE


def test_the_whole_document_overlaps_every_part_and_page_ranges_intersect() -> None:
    pages = parse_part("page", pages="3-5")
    assert parts_overlap(None, pages) is Overlap.CERTAIN
    assert parts_overlap(pages, parse_part("page", pages="5-9")) is Overlap.CERTAIN
    assert parts_overlap(pages, parse_part("page", pages="6")) is Overlap.NONE


def test_partitions_overlap_when_they_agree_on_every_shared_key() -> None:
    """AC-208 (in part: the claims' conflict and grant): Partitions cover partitions that add keys."""
    eu = parse_dataset("postgres://db:5432", "sales.public.orders", [{"key": "region", "value": "eu"}])
    eu_day = parse_dataset(
        "postgres://db:5432",
        "sales.public.orders",
        [{"key": "date", "value": "2026-12-01"}, {"key": "region", "value": "eu"}],
    )
    day = parse_dataset("postgres://db:5432", "sales.public.orders", [{"key": "date", "value": "2026-12-01"}])
    us = parse_dataset("postgres://db:5432", "sales.public.orders", [{"key": "region", "value": "us"}])
    whole = parse_dataset("postgres://db:5432", "sales.public.orders", [])
    assert datasets_overlap(eu, eu_day)
    assert datasets_overlap(eu, day)
    assert datasets_overlap(whole, us)
    assert not datasets_overlap(eu, us)
    assert eu_day.partition == (("date", "2026-12-01"), ("region", "eu"))
    assert eu_day.key() == "dataset:postgres://db:5432/sales.public.orders;date=2026-12-01;region=eu"


def test_an_object_storage_prefix_overlaps_the_names_under_it_in_its_namespace() -> None:
    prefix = DatasetRef("s3://acme-data", "sales/2026/")
    assert datasets_overlap(prefix, DatasetRef("s3://acme-data", "sales/2026/12/orders.parquet"))
    assert datasets_overlap(prefix, DatasetRef("s3://acme-data", "sales/"))
    assert not datasets_overlap(prefix, DatasetRef("s3://acme-data", "sales/2025/x"))
    assert not datasets_overlap(prefix, DatasetRef("s3://other", "sales/2026/x"))


def test_a_dataset_address_with_credentials_or_a_repeated_key_is_refused() -> None:
    """AC-205 (in part: no log or journal check): A source address with credentials is refused."""
    with pytest.raises(InvalidResourceError) as credentials:
        parse_dataset("postgres://ana:secret@db:5432", "orders", [])
    assert credentials.value.reason == "credentials-in-address"
    with pytest.raises(InvalidResourceError):
        parse_dataset("s3://a", "x", [{"key": "k", "value": "1"}, {"key": "k", "value": "2"}])
