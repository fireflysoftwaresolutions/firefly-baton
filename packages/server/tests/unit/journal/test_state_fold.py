"""The comparison of state verification (R50.8, ADR 0035 decision 8): one subject's folded ``after`` against its
state projected onto the verified fields, in canonical values, the first differing field in RFC 8785 key order, a
subject missing on one side, and the ended claims the journaled 30-day cleanup removed."""

import datetime as dt
import uuid

from baton_server.journal.domain.state import (
    VERIFIED_FIELDS,
    Family,
    Folded,
    Stated,
    difference,
)

CLAIM = "0193e2a4-5b1c-7d2e-8f00-00000000c1a1"
SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000005e551")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
ENDED = dt.datetime(2026, 11, 2, 9, 30, tzinfo=dt.UTC)


def claim_after(**changes: object) -> dict[str, object]:
    after: dict[str, object] = {
        "state": "granted",
        "mode": "exclusive",
        "lease_class": "session",
        "holder_session": str(SESSION),
        "holder_member": str(ANA),
        "fencing_token": 7,
        "resource_key": "named:quarterly-report",
        "carried_by": None,
        "parked_from_handoff": None,
        "ended_reason": None,
        "successor": None,
        "version": 3,
    }
    after.update(changes)
    return after


def folded(after: object, *, position: int = 41, recorded_at: dt.datetime = ENDED) -> Folded:
    return Folded(subject=CLAIM, after=after, position=position, recorded_at=recorded_at)


def test_a_state_row_equal_to_the_fold_agrees_across_python_and_json_forms() -> None:
    state = claim_after(holder_session=SESSION, holder_member=ANA)  # the reader's UUIDs, the journal's strings

    assert difference(Family.CLAIMS, "claim", folded(claim_after()), Stated(CLAIM, state)) is None


def test_the_first_differing_field_in_key_order_is_answered_with_both_values_and_the_position() -> None:
    state = claim_after(version=4, state="released")

    found = difference(Family.CLAIMS, "claim", folded(claim_after()), Stated(CLAIM, state))

    assert found is not None
    assert (found.field, found.journal_value, found.state_value) == ("state", "granted", "released")
    assert (found.family, found.subject, found.journal_position, found.missing_in) == ("claims", CLAIM, 41, None)


def test_a_time_field_compares_in_the_journals_fixed_form() -> None:
    until = dt.datetime(2026, 12, 1, 8, 0, tzinfo=dt.UTC)
    after = dict.fromkeys(VERIFIED_FIELDS["handoff"]) | {"claims_parked_until": "2026-12-01T08:00:00.000000Z"}
    state = dict(after) | {"claims_parked_until": until}
    later = dict(after) | {"claims_parked_until": until + dt.timedelta(seconds=1)}

    assert difference(Family.HANDOFFS, "handoff", folded(after), Stated(CLAIM, state)) is None
    found = difference(Family.HANDOFFS, "handoff", folded(after), Stated(CLAIM, later))
    assert found is not None
    assert found.field == "claims_parked_until"


def test_a_field_the_entry_left_out_differs_from_a_stored_value() -> None:
    after = claim_after()
    del after["successor"]
    state = claim_after(successor=str(uuid.UUID(int=5)))

    found = difference(Family.CLAIMS, "claim", folded(after), Stated(CLAIM, state))

    assert found is not None
    assert (found.field, found.journal_value) == ("successor", None)


def test_a_subject_without_a_state_row_is_missing_in_state() -> None:
    found = difference(Family.CLAIMS, "claim", folded(claim_after()), None)

    assert found is not None
    assert (found.field, found.missing_in, found.journal_position) == (None, "state", 41)
    assert found.journal_value == claim_after()
    assert found.state_value is None


def test_a_state_row_the_journal_never_folded_is_missing_in_the_journal_at_position_zero() -> None:
    found = difference(Family.CLAIMS, "claim", None, Stated(CLAIM, claim_after()))

    assert found is not None
    assert (found.field, found.missing_in, found.journal_position, found.journal_value) == (None, "journal", 0, None)


def test_an_after_that_is_no_object_is_missing_in_the_journal_with_the_journals_value() -> None:
    """An entry written before D498 (a rerank named the item the card follows there) holds no state."""
    neighbor = "0193e2a4-5b1c-7d2e-8f00-00000000c1a2"

    beside_a_row = difference(Family.CLAIMS, "claim", folded(neighbor), Stated(CLAIM, claim_after()))
    without_a_row = difference(Family.CLAIMS, "claim", folded(neighbor), None)

    assert beside_a_row is not None
    assert (beside_a_row.field, beside_a_row.missing_in, beside_a_row.journal_position) == (None, "journal", 41)
    assert (beside_a_row.journal_value, beside_a_row.state_value) == (neighbor, claim_after())
    assert without_a_row is not None
    assert (without_a_row.missing_in, without_a_row.journal_value, without_a_row.state_value) == (
        "journal",
        neighbor,
        None,
    )


def test_an_ended_claim_the_cleanup_removed_is_not_a_difference() -> None:
    ended = folded(claim_after(state="released", ended_reason="session_end"), recorded_at=ENDED)

    assert difference(Family.CLAIMS, "claim", ended, None, removed_before=ENDED + dt.timedelta(days=1)) is None


def test_a_claim_ended_after_the_cleanups_cutoff_is_still_missing_in_state() -> None:
    ended = folded(claim_after(state="released"), recorded_at=ENDED)

    found = difference(Family.CLAIMS, "claim", ended, None, removed_before=ENDED)

    assert found is not None
    assert found.missing_in == "state"


def test_a_live_claim_missing_in_state_is_reported_even_after_a_cleanup() -> None:
    live = folded(claim_after(state="granted"), recorded_at=ENDED)

    found = difference(Family.CLAIMS, "claim", live, None, removed_before=ENDED + dt.timedelta(days=30))

    assert found is not None
    assert found.missing_in == "state"


def test_the_cleanup_removes_claims_only() -> None:
    after = dict.fromkeys(VERIFIED_FIELDS["handoff"]) | {"state": "declined"}

    found = difference(Family.HANDOFFS, "handoff", folded(after), None, removed_before=ENDED + dt.timedelta(days=30))

    assert found is not None
    assert found.missing_in == "state"


def test_each_family_verifies_the_fields_events_md_lists() -> None:
    assert VERIFIED_FIELDS["item"] == (
        "state",
        "type",
        "template",
        "bucket",
        "priority",
        "assignee_member",
        "assignee_team",
        "assignee_agent",
        "parent",
        "lock_claim",
        "version",
    )
    assert set(VERIFIED_FIELDS["step"]) == {
        "run",
        "number",
        "state",
        "outcome",
        "assignee_member",
        "assignee_agent",
        "definition_key",
        "instance",
        "version",
    }


def test_values_compare_as_rfc_8785_json_so_true_is_not_one() -> None:
    found = difference(
        Family.CLAIMS, "claim", folded(claim_after(fencing_token=1)), Stated(CLAIM, claim_after(fencing_token=True))
    )

    assert found is not None
    assert (found.field, found.journal_value, found.state_value) == ("fencing_token", 1, True)
