"""The contract documents the server reads at run time must all be in its contracts folder, or the start stops
naming the missing one: the registry builds its payload and live event schemas from events.md, so an image without
it must not start (the server image once left it out)."""

from pathlib import Path

import pytest
from pyfly.core import Config

from baton_server.configuration import CONTRACT_FILES, CONTRACT_FOLDERS, BatonProperties


def folder_without(root: Path, missing: str) -> Path:
    for name in CONTRACT_FILES:
        if name != missing:
            (root / name).write_text("", encoding="utf-8")
    for name in CONTRACT_FOLDERS:
        (root / name).mkdir()
    return root


def bind(folder: Path) -> BatonProperties:
    settings = {"profile": "test", "public-url": "http://127.0.0.1:8080", "contracts": {"dir": str(folder)}}
    return Config({"baton": settings}).bind(BatonProperties)


def test_the_event_catalog_is_a_document_the_server_needs() -> None:
    assert "events.md" in CONTRACT_FILES


def test_a_folder_without_the_event_catalog_stops_the_start_naming_it(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"has no events\.md"):
        bind(folder_without(tmp_path, "events.md"))
