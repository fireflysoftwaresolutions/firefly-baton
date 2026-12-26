"""The shared kernel: UUIDv7 ids, cursors, versions, errors, attribution."""

import time
import uuid

import pytest

from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.errors import PreconditionRequired, StaleVersion, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.ids import uuid7, uuid7_time_ms
from baton_server.shared.kernel.pagination import MAX_LIMIT, Cursor, PageRequest, page_of
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.kernel.versions import etag, parse_if_match, require_version

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")


def test_uuid7_has_version_seven_and_the_rfc_variant() -> None:
    value = uuid7()
    assert value.version == 7
    assert value.variant == uuid.RFC_4122


def test_uuid7_carries_the_current_millisecond() -> None:
    before = time.time_ns() // 1_000_000
    value = uuid7()
    after = time.time_ns() // 1_000_000
    assert before <= uuid7_time_ms(value) <= after + 1


def test_uuid7_is_strictly_increasing_within_the_process() -> None:
    values = [uuid7() for _ in range(20_000)]
    assert values == sorted(values)
    assert len(set(values)) == len(values)


def test_a_cursor_round_trips_and_is_opaque() -> None:
    row = uuid7()
    for key in ("2026-12-21T10:00:00Z", 42, None):
        text = Cursor(key, row).encode()
        assert "=" not in text
        assert Cursor.decode(text) == Cursor(key, row)


def test_a_cursor_keeps_every_key_of_a_multi_key_sort_in_order() -> None:
    row = uuid7()
    cursor = Cursor(("project", "2026-12-21T10:00:00Z", 7), row)
    decoded = Cursor.decode(cursor.encode())
    assert decoded.keys == ("project", "2026-12-21T10:00:00Z", 7)
    assert decoded.id == row
    assert decoded.sort_key == "project"


def test_a_cursor_of_a_list_keyed_without_an_id_round_trips() -> None:
    decoded = Cursor.decode(Cursor((12,), None).encode())
    assert decoded.keys == (12,)
    assert decoded.id is None


def test_a_one_key_cursor_built_from_its_key_equals_its_tuple_form() -> None:
    row = uuid7()
    assert Cursor("2026-12-21T10:00:00Z", row) == Cursor(("2026-12-21T10:00:00Z",), row)
    assert Cursor.decode(Cursor(None, row).encode()).keys == (None,)


@pytest.mark.parametrize(
    "text",
    [
        "not base64!",
        "W10",
        "WyJhIl0",
        "WzEsIm5vdC1hLXV1aWQiXQ",
        "W3RydWUsIjAxOTNlMmE0LTViMWMtN2QyZS04ZjAwLTFhMmIzYzRkNWU2ZiJd",
    ],
)
def test_a_cursor_this_api_did_not_return_is_refused(text: str) -> None:
    with pytest.raises(ValidationFailed):
        Cursor.decode(text)


def test_page_limits() -> None:
    assert PageRequest.of(None, None).limit == 50
    assert PageRequest.of(MAX_LIMIT, None).limit == 500
    for bad in (0, MAX_LIMIT + 1):
        with pytest.raises(ValidationFailed):
            PageRequest.of(bad, None)


def test_a_page_has_a_next_cursor_only_when_more_rows_exist() -> None:
    ids = [uuid7() for _ in range(3)]
    request = PageRequest(limit=2)
    page = page_of(ids, request, lambda row: Cursor(None, row))
    assert list(page.items) == ids[:2]
    assert page.next_cursor is not None
    assert Cursor.decode(page.next_cursor).id == ids[1]
    assert page_of(ids[:2], request, lambda row: Cursor(None, row)).next_cursor is None


def test_a_versioned_write_needs_the_current_version() -> None:
    assert require_version(3, 3) == 4
    with pytest.raises(PreconditionRequired):
        require_version(3, None)
    with pytest.raises(StaleVersion) as stale:
        require_version(3, 2, representation={"version": 3})
    assert stale.value.extensions == {"current": {"version": 3}}
    assert stale.value.status == 412


def test_if_match_forms() -> None:
    assert etag(7) == '"7"'
    assert parse_if_match('"7"') == 7
    assert parse_if_match('W/"7"') == 7
    assert parse_if_match("7") == 7
    assert parse_if_match('"abc"') is None
    assert parse_if_match(None) is None


def test_a_refused_transition_lists_the_allowed_ones() -> None:
    error = TransitionNotAllowed("claim", "released", "renew", ["noop", "inspect"])
    assert error.status == 409
    assert error.extensions == {"allowed_transitions": ["inspect", "noop"]}
    assert error.slug == "transition-not-allowed"


def test_attribution_in_an_entry_holds_ids_only() -> None:
    member = uuid7()
    attribution = Attribution(
        org_id=ORG, trust=TrustLevel.CONSOLE, member_id=member, device_label=DeviceLabel.WEB_CONSOLE
    )
    canonical = attribution.canonical()
    assert canonical["member"] == str(member)
    assert canonical["device_label"] == "web_console"
    assert set(canonical) == {
        "member", "agent", "device", "device_label", "session", "lane", "service_account", "on_behalf_of",
        "activity", "item",
    }  # fmt: skip
    assert all(value is None for key, value in canonical.items() if key not in ("member", "device_label"))


def test_trust_levels_split_into_observed_and_reported() -> None:
    assert TrustLevel.DEVICE_HOOK.observed
    assert TrustLevel.CLOUD_RUNNER.observed
    assert not TrustLevel.MCP_CONNECTOR.observed
    assert not TrustLevel.REPLAYED.observed


def test_a_watched_file_change_is_shown_as_observed() -> None:
    assert TrustLevel("device_watch").observed


def test_request_ids_are_bounded_to_safe_characters() -> None:
    TransactionSettings(ORG, None, "req-1.a_b")
    with pytest.raises(ValueError, match="request id"):
        TransactionSettings(ORG, None, "x'; DROP TABLE")
