"""Person confirmations from the device CLI (D169, ADR 0047, hooks.md "Person confirmations"): a person-only write
made with the device token waits until its person approves it in the console, then goes again with the same key."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from baton_cli_testing.cli import MEMBER, Baton, signed_in

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

CONFIRMATION = "pcf_01jfb0q4z6x8n2m4k6h8g0f2d4"


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    api.answer("getMe", {"member": {"id": MEMBER, "display_name": "Ana Ruiz"}})
    api.answer("getMember", {"id": MEMBER, "version": 3})
    return signed_in(sandbox, api.origin, tmp_path)


def _confirmation_required(api: ApiServer, expires_at: str = "2030-01-01T12:00:00Z") -> None:
    api.problem(
        "setMemberWork",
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


def _states(api: ApiServer, *states: str) -> None:
    for state in states:
        api.answer("getPersonConfirmation", {"id": CONFIRMATION, "state": state, "summary": "Set your capacity to 8"})


def test_an_approved_confirmation_sends_the_same_request_again_with_its_key(baton: Baton, api: ApiServer) -> None:
    _confirmation_required(api)
    api.answer("setMemberWork", {"id": MEMBER, "capacity": 8, "capabilities": ["research"]})
    _states(api, "pending", "approved")

    code, out, err = baton("me", "capacity", "8")

    first, again = api.calls("setMemberWork")
    assert code == 0
    assert f"Confirm in the console: {baton.origin}/confirm/{CONFIRMATION} (expires " in err
    assert "x-baton-confirmation" not in first.headers
    assert again.headers["x-baton-confirmation"] == CONFIRMATION
    assert again.headers["idempotency-key"] == first.headers["idempotency-key"]
    assert again.body == first.body == {"capacity": 8}
    assert baton.slept == [2, 2]
    assert out == "Capacity 8; capabilities research.\n"


def test_a_declined_confirmation_changes_nothing_and_exits_2(baton: Baton, api: ApiServer) -> None:
    """AC-341 (in part: timeout and Ctrl-C): A declined confirmation changes nothing."""
    _confirmation_required(api)
    _states(api, "declined")

    code, out, err = baton("me", "capacity", "8")

    assert (code, out) == (2, "")
    assert "Declined in the console; nothing changed." in err
    assert len(api.calls("setMemberWork")) == 1


def test_a_confirmation_that_expires_changes_nothing_and_exits_2(baton: Baton, api: ApiServer) -> None:
    _confirmation_required(api, expires_at="2020-01-01T12:00:00Z")

    code, _, err = baton("me", "capacity", "8")

    assert code == 2
    assert "Not confirmed in time; nothing changed." in err
    assert api.calls("getPersonConfirmation") == []


def test_ctrl_c_while_waiting_declines_the_confirmation_and_exits_130(baton: Baton, api: ApiServer) -> None:
    _confirmation_required(api)
    api.answer("declinePersonConfirmation", {"id": CONFIRMATION, "state": "declined"})

    def interrupted(seconds: float) -> None:
        raise KeyboardInterrupt

    baton.sleep = interrupted

    code, _, err = baton("me", "capacity", "8")

    assert code == 130
    assert api.calls("declinePersonConfirmation")[0].path == f"/v1/auth/confirmations/{CONFIRMATION}:decline"
    assert "nothing changed" in err


@pytest.mark.parametrize(
    ("terminal", "flags", "opened"), [(True, (), True), (True, ("--no-browser",), False), (False, (), False)]
)
def test_the_console_page_opens_in_the_browser_only_on_a_terminal_without_no_browser(
    baton: Baton, api: ApiServer, terminal: bool, flags: tuple[str, ...], opened: bool
) -> None:
    _confirmation_required(api)
    api.answer("setMemberWork", {"id": MEMBER, "capacity": 8})
    _states(api, "approved")
    baton.terminal = terminal

    code, _, _ = baton("me", "capacity", "8", *flags)

    assert code == 0
    expected: list[Any] = [f"{baton.origin}/confirm/{CONFIRMATION}"] if opened else []
    assert baton.opened == expected
