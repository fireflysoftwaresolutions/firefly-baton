"""How the CLI names who did a record (R46.6, docs/design/console.md, "Who did it: the attribution line"): the
person before the agent, an integrating system for the person it acts for, a lane after its agent, and an erased
member by the pseudonym the console shows. The references are shaped as the server sends them."""

from __future__ import annotations

from baton_cli import render

ANA = {"id": "mbr_ana", "display_name": "Ana Ruiz", "former": False}
BEN = {"id": "mbr_ben", "display_name": "Ben Ortiz", "former": False}


def test_an_integrating_system_and_a_lane_are_named_as_the_console_names_them() -> None:
    """AC-318 (in part: the CLI's lines; the erased member's is the next test): "forge, for Ana Ruiz" and
    "Ben Ortiz · Claude (lane review)"."""
    forge = {"service_account": {"id": "sva_forge", "name": "forge"}, "member": ANA, "agent": None}
    lane = {
        "kind": "lane",
        "member": BEN,
        "agent": {"id": "agt_ben", "host_kind": "claude-code", "label": "Claude", "member": BEN},
        "lane": {"id": "lan_review", "label": "review"},
    }

    assert render.holder(forge) == "forge, for Ana Ruiz"
    assert render.holder(lane) == "Ben Ortiz · Claude (lane review)"


def test_an_erased_member_reads_as_former_member_and_its_number_as_the_console_shows_it() -> None:
    """AC-318 (in part: the CLI's line for an erased member): the server stores "former member 7"; the CLI shows
    "Former member 7", as the console does (docs/design/console.md)."""
    erased = {"member": {"id": "mbr_raj", "display_name": "former member 7", "former": True}, "agent": None}

    assert render.holder(erased) == "Former member 7"
