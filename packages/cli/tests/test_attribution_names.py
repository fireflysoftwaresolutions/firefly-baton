"""How the CLI names who did a record (R46.5, R46.6, docs/design/console.md, "Who did it: the attribution line"): the
person before the agent, the agent by its label or else by its product name, where it ran, an integrating system for
the person it acts for, a lane after its session's line, and an erased member by the pseudonym the console shows. The
references are shaped as the server sends them."""

from __future__ import annotations

from typing import Any

from baton_cli import render

ANA = {"id": "mbr_ana", "display_name": "Ana Ruiz", "former": False}
BEN = {"id": "mbr_ben", "display_name": "Ben Okafor", "former": False}
RAJ = {"id": "mbr_raj", "display_name": "Raj Mehta", "former": False}
ERASED = {"id": "mbr_raj", "display_name": "former member 7", "former": True}
CLAUDE_CODE = {"id": "agt_ben", "host_kind": "claude-code", "label": ""}


def made(member: dict[str, Any], agent: dict[str, Any] | None, device: dict[str, Any] | None = None, **more: Any):
    """An ``Attribution`` as the server sends it for a record made in a session."""
    return {"member": member, "agent": agent, "device": device, "service_account": None, "lane": None, **more}


def test_an_integrating_system_a_lane_and_an_erased_member_are_named_as_the_console_names_them() -> None:
    """AC-318 (in part: the CLI's lines; the console's and the server's attribution are proved apart): "forge, for
    Ana Ruiz", "Ben Okafor · Claude Code on ben-xps (lane review)" and "Former member 7 · Claude Code on former device
    1"."""
    forge = {"service_account": {"id": "sva_forge", "name": "forge"}, "member": ANA, "agent": None}
    on_bens_laptop = {"id": "dev_ben", "name": "ben-xps", "kind": "local", "platform": "linux"}
    lane = made(BEN, CLAUDE_CODE, on_bens_laptop, lane={"id": "lan_review", "label": "review"})
    renamed = {"id": "dev_raj", "name": "former device 1", "kind": "local", "platform": "linux"}  # by the erasure
    erased = made(ERASED, {"id": "agt_raj", "host_kind": "claude-code", "label": ""}, renamed)

    assert render.holder(forge) == "forge, for Ana Ruiz"
    assert render.holder(lane) == "Ben Okafor · Claude Code on ben-xps (lane review)"
    assert render.holder(erased) == "Former member 7 · Claude Code on former device 1"


def test_an_erased_member_with_no_agent_reads_as_the_pseudonym_alone() -> None:
    assert render.holder(made(ERASED, None)) == "Former member 7"


def test_work_given_to_a_lane_names_the_lane_after_its_agent() -> None:
    lane = {"kind": "lane", "member": BEN, "agent": CLAUDE_CODE, "lane": {"id": "lan_review", "label": "review"}}

    assert render.holder(lane) == "Ben Okafor · Claude Code (lane review)"


def test_an_agent_is_named_by_its_product_or_label_and_where_it_ran() -> None:
    """AC-317 (in part: the CLI's lines; the console's and the API's are proved apart): "Raj Mehta · Claude Code on
    raj-xps", a chat agent by its label or else its app, "Ana Ruiz · Claude Cowork", "Ana Ruiz · Claude in claude.ai",
    and an agent with a label by that label."""
    rajs = made(RAJ, {"id": "agt_raj", "host_kind": "claude-code", "label": ""}, {"name": "raj-xps", "kind": "local"})
    cowork = made(
        ANA,
        {"id": "agt_ana", "host_kind": "mcp:claude-ai", "label": "Claude Cowork"},
        {"name": "", "kind": "connector"},
    )
    chat = made(
        ANA, {"id": "agt_ana", "host_kind": "mcp:claude-ai", "label": "Claude"}, {"name": "", "kind": "connector"}
    )
    cloud = made(
        BEN, {"id": "agt_ben", "host_kind": "codex", "label": "Fees researcher"}, {"name": "", "kind": "cloud"}
    )

    assert render.holder(rajs) == "Raj Mehta · Claude Code on raj-xps"
    assert render.holder(cowork) == "Ana Ruiz · Claude Cowork"
    assert render.holder(chat) == "Ana Ruiz · Claude in claude.ai"
    assert render.holder(cloud) == "Ben Okafor · Fees researcher on the web"


def test_an_agent_with_no_label_and_no_device_reads_as_its_product() -> None:
    assert render.holder({"kind": "agent", "member": BEN, "agent": CLAUDE_CODE}) == "Ben Okafor · Claude Code"


def test_the_person_herself_in_a_terminal_reads_as_her_name_alone() -> None:
    """The person's own record (host kind direct) names no agent in the CLI, as her console change does (D943)."""
    direct = made(
        RAJ, {"id": "agt_raj_direct", "host_kind": "direct", "label": ""}, {"name": "raj-xps", "kind": "local"}
    )

    assert render.holder(direct) == "Raj Mehta"
