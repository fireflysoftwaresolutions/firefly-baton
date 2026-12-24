"""The item events from the CLI (``baton task release|block|unblock|cancel|reopen``), through its real argument parser
against the contract-checked server: each sends its event, the reason and the version it read, and prints the state."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from baton_cli_testing.cli import PROJECT, Baton, git_folder, signed_in

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

ITEM = "DOC-4d2kq8m1x0ab"
AFTER = {"release": "ready", "block": "blocked", "unblock": "in_progress", "cancel": "canceled", "reopen": "ready"}


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    api.answer("resolveProject", {"project": {"id": PROJECT, "key": "acme/market-study"}, "coordinated": True})
    return signed_in(sandbox, api.origin, git_folder(tmp_path / "market-study"))


@pytest.mark.parametrize("event", list(AFTER))
def test_each_item_event_sends_its_event_reason_and_read_version_and_prints_the_new_state(
    baton: Baton, api: ApiServer, event: str
) -> None:
    api.answer("getItem", {"id": ITEM, "version": 6, "state": "in_progress"})
    api.answer("transitionItem", {"id": ITEM, "version": 7, "state": AFTER[event]})

    code, out, err = baton("task", event, ITEM, "--reason", "the customer withdrew it")

    assert (code, err) == (0, "")
    assert [call.body for call in api.calls("transitionItem")] == [
        {"event": event, "reason": "the customer withdrew it", "base_version": 6}
    ]
    assert out == f"{ITEM} is {AFTER[event]} (version 7).\n"
