"""A connector device is named by the app people connected, in its product spelling (D780, AC-161, AC-167,
AC-258): Claude for claude.ai and Claude Desktop, ChatGPT for ChatGPT, "Chat connector" for any other host; a name
the person typed still wins."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from baton_server.identity.domain.devices import Device

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
NOW = dt.datetime(2026, 12, 24, 10, 0, tzinfo=dt.UTC)


def connector(host: str, name: str | None = None) -> Device:
    device, _ = Device.register_connector(
        org_id=ORG, device_id=uuid.uuid4(), member_id=ANA, host=host, now=NOW, client_id="client-1", name=name
    )
    return device


@pytest.mark.parametrize(
    ("host", "named"),
    [("claude-ai", "Claude"), ("claude-desktop", "Claude"), ("chatgpt", "ChatGPT"), ("vscode", "Chat connector"),
     ("something-new", "Chat connector")],
)  # fmt: skip
def test_a_connector_is_named_by_the_app_people_connected(host: str, named: str) -> None:
    assert connector(host).name == named


def test_a_name_the_person_typed_wins() -> None:
    assert connector("claude-ai", name="claude.ai personal").name == "claude.ai personal"
