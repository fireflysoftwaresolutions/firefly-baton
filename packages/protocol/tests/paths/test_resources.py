"""Resource keys, documents and named resources (claims.md: key grammar; branch scopes, documents, named)."""

import uuid

import pytest

from baton_protocol.ids import encode
from baton_protocol.paths import (
    InvalidResourceError,
    documents_overlap,
    format_resource_key,
    normalize_document_uri,
    parse_resource_key,
    validate_named_resource,
)

SOURCE = encode("src", uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f"))


def test_a_path_key_round_trips_through_the_grammar() -> None:
    text = f"path:{SOURCE}@**:src/api/**"
    parsed = parse_resource_key(text)
    assert parsed.kind == "path"
    assert parsed.source == SOURCE
    assert parsed.branch_scope == "**"
    assert parsed.value == "src/api/**"
    assert format_resource_key(parsed) == text


def test_the_branch_scope_ends_at_the_first_colon_after_the_at_sign() -> None:
    parsed = parse_resource_key(f"path:{SOURCE}@feat/*:docs/a:b.md")
    assert parsed.branch_scope == "feat/*"
    assert parsed.value == "docs/a:b.md"


@pytest.mark.parametrize(
    "text",
    [
        "item:T-ihu5cyodam75",
        "item:DOC-ihu5cyodam7",
        "named:environment:staging",
        "doc:https://acme.sharepoint.com/sites/pay/specs/",
    ],
)
def test_other_kinds_round_trip(text: str) -> None:
    assert format_resource_key(parse_resource_key(text)) == text


def test_an_activity_key_needs_an_activity_typeid() -> None:
    activity = encode("act", uuid.UUID("0193e2b0-0c11-7a00-9b1e-0f0e0d0c0b0a"))
    assert parse_resource_key(f"activity:{activity}").value == activity
    with pytest.raises(InvalidResourceError):
        parse_resource_key(f"activity:{SOURCE}")


@pytest.mark.parametrize(
    "text",
    [
        "item:P-ihu5cyodam75",
        "item:ABCD-ihu5cyodam75",
        "item:T-SHORT",
        "path:src_nope@**:a",
        f"path:{SOURCE}:a",
        f"path:{SOURCE}@**:../a",
        "named:Env:staging",
        "named:environment:",
        "unknown:x",
        "doc:not a uri",
    ],
)
def test_malformed_keys_are_refused(text: str) -> None:
    with pytest.raises(InvalidResourceError):
        parse_resource_key(text)


def test_document_uris_are_normalized() -> None:
    """AC-471: Document URIs are compared after normalization."""
    assert (
        normalize_document_uri("HTTPS://Acme.SharePoint.com:443/sites/Pay/%7euser/%2fx?q=1#frag")
        == "https://acme.sharepoint.com/sites/Pay/~user/%2Fx?q=1"
    )


def test_a_non_default_port_is_kept() -> None:
    assert normalize_document_uri("http://wiki.local:8080/a") == "http://wiki.local:8080/a"


def test_a_document_folder_covers_the_documents_under_it() -> None:
    folder = normalize_document_uri("https://acme.sharepoint.com/sites/pay/specs/")
    inside = normalize_document_uri("https://acme.sharepoint.com/sites/pay/specs/refunds.docx")
    sibling = normalize_document_uri("https://acme.sharepoint.com/sites/pay/specsheet.docx")
    assert documents_overlap(folder, inside)
    assert documents_overlap(inside, folder)
    assert not documents_overlap(folder, sibling)
    assert documents_overlap(inside, inside)
    assert not documents_overlap(inside, sibling)


def test_two_folders_overlap_when_one_contains_the_other() -> None:
    assert documents_overlap("https://h/a/", "https://h/a/b/")
    assert not documents_overlap("https://h/a/", "https://h/b/")


def test_the_case_of_a_document_path_is_kept() -> None:
    assert not documents_overlap(normalize_document_uri("https://h/A"), normalize_document_uri("https://h/a"))


def test_named_resources_are_validated() -> None:
    assert validate_named_resource("migration-slot", "prod-db") == "migration-slot:prod-db"
    with pytest.raises(InvalidResourceError):
        validate_named_resource("environment", "has space")
    with pytest.raises(InvalidResourceError):
        validate_named_resource("environment", "x" * 200)
