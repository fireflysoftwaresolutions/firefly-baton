"""A person's own change made in the console, as the CLI names it (R46.5, docs/design/console.md, "Who did it: the
attribution line"): the person alone, with no agent, device or surface after the name. The attribution is shaped as
the server sends one for a console write: no agent, the console's device label, and the surface ``console``."""

from __future__ import annotations

from baton_cli import render

LEA = {"id": "mbr_lea", "display_name": "Lea Park", "former": False}


def test_leas_own_change_in_the_console_reads_lea_park_alone() -> None:
    """AC-317 (in part: the CLI's line for Lea's own change in the console): Lea's change names no agent."""
    change = {
        "trust": "console",
        "member": LEA,
        "agent": None,
        "service_account": None,
        "device": {"name": "console", "kind": "web_console"},
        "surface": "console",
    }

    assert render.holder(change) == "Lea Park"
    assert render.holder(change, in_text=True) == "Lea Park"
