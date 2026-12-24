"""A declined or late confirmation changes nothing (AC-341, R60.3, R60.4, R60.7): ``baton work assign`` from the
device waits for its person's confirmation, and a decline, a confirmation that runs out, and Ctrl-C each end it with
nothing sent again."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from baton_cli_testing.cli import Baton, signed_in

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

CONFIRMATION = "pcf_01jfb0q4z6x8n2m4k6h8g0f2d4"
DOC3 = "DOC-ihu5cyodam75"
CARA = "mbr_01jfb0q4z6x8n2m4k6h8g0f2ca"
ASSIGN = ("work", "assign", DOC3, "--to", CARA, "--reason", "Cara has the DE figures")


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    return signed_in(sandbox, api.origin, tmp_path)


def confirmation_required(api: ApiServer, expires_at: str) -> None:
    api.problem(
        "assignItem",
        403,
        "person-confirmation-required",
        detail="Confirm this change in the console.",
        confirmation={
            "id": CONFIRMATION,
            "console_path": f"/confirm/{CONFIRMATION}",
            "expires_at": expires_at,
            "poll_interval_seconds": 2,
        },
    )


def test_a_declined_a_late_and_an_interrupted_assignment_each_end_with_nothing_sent_again(
    baton: Baton, api: ApiServer
) -> None:
    """AC-341 (R60.3, R60.4, R60.7): Ben runs `baton work assign DOC-3 --to cara --reason "Cara has the DE figures"`
    three times: declined in the console, it prints "Declined in the console; nothing changed." and exits 2; run out,
    it prints "Not confirmed in time; nothing changed." and exits 2; interrupted with Ctrl-C, it declines the
    confirmation and exits 130. No run sends the assignment again with a confirmation, so DOC-3 keeps its
    responsible; the server journals the decline (test_person_confirmation_service.py) and the console page of the
    late one reads "This request ran out" (confirm.spec.ts)."""
    api.answer("getItem", {"id": DOC3, "version": 3})
    for expires_at in ("2030-01-01T12:00:00Z", "2020-01-01T12:00:00Z", "2030-01-01T12:00:00Z"):
        confirmation_required(api, expires_at)  # one answer a run, in order: the second has run out
    for state in ("declined", "pending"):  # the first run's poll, then the third's
        api.answer("getPersonConfirmation", {"id": CONFIRMATION, "state": state, "summary": "Give DOC-3 to Cara"})
    api.answer("declinePersonConfirmation", {"id": CONFIRMATION, "state": "declined"})

    declined = baton(*ASSIGN)
    late = baton(*ASSIGN)

    def interrupted(seconds: float) -> None:
        raise KeyboardInterrupt

    baton.sleep = interrupted
    stopped = baton(*ASSIGN)

    sent = api.calls("assignItem")
    assert [(code, out) for code, out, _ in (declined, late, stopped)] == [(2, ""), (2, ""), (130, "")]
    assert "Declined in the console; nothing changed." in declined[2]
    assert "Not confirmed in time; nothing changed." in late[2]
    assert "nothing changed" in stopped[2]
    assert [call.path for call in api.calls("declinePersonConfirmation")] == [
        f"/v1/auth/confirmations/{CONFIRMATION}:decline"
    ]
    assert len(sent) == 3
    assert all("x-baton-confirmation" not in call.headers for call in sent)
    assert sent[0].body == {"responsible": {"member": CARA}, "reason": "Cara has the DE figures"}
