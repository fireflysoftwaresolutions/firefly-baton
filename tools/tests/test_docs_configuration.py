from __future__ import annotations

from pathlib import Path

import pytest

from tools import docs_configuration
from tools.docs_configuration import DESCRIPTIONS, collect, main, render


def _row(page: str, key: str) -> list[str]:
    line = next(line for line in page.splitlines() if line.startswith(f"| `{key}` |"))
    return [cell.strip() for cell in line.strip("|").split(" | ")]


def test_the_committed_page_matches_the_code() -> None:
    assert render(collect()) == docs_configuration.REFERENCE.read_text(encoding="utf-8"), (
        "docs/reference/configuration.md is stale: run uv run python tools/docs_configuration.py"
    )


def test_a_key_the_code_reads_without_a_sentence_stops_the_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        docs_configuration, "DESCRIPTIONS", {k: v for k, v in DESCRIPTIONS.items() if k != "baton.public-url"}
    )

    with pytest.raises(ValueError, match=r"keys without a sentence.*baton\.public-url"):
        collect()


def test_a_sentence_for_a_key_the_code_no_longer_reads_stops_the_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(docs_configuration, "DESCRIPTIONS", {**DESCRIPTIONS, "baton.retired-switch": "Gone."})

    with pytest.raises(ValueError, match=r"no longer reads: baton\.retired-switch"):
        collect()


def test_a_key_read_one_by_one_shows_its_variable_default_and_profiles() -> None:
    page = render(collect())

    key, kind, default, profiles, variable, _ = _row(page, "baton.shutdown.drain-delay")
    assert (key, kind, default, profiles, variable) == (
        "`baton.shutdown.drain-delay`",
        "integer",
        "`5`",
        "dev: `0`; test: `0`",
        "`PYFLY_BATON_SHUTDOWN_DRAIN_DELAY`",
    )


def test_a_typed_key_shows_its_range_and_a_pyfly_key_drops_its_prefix_in_the_variable() -> None:
    page = render(collect())

    assert _row(page, "baton.keycloak.max-clients")[1:3] == ["integer, 1 to 1,000,000", "`1000`"]
    assert _row(page, "pyfly.server.port")[2:5] == ["`8080`", "—", "`PYFLY_SERVER_PORT`"]


def test_check_fails_on_a_stale_page_and_passes_once_it_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = tmp_path / "docs" / "reference" / "configuration.md"
    page.parent.mkdir(parents=True)
    page.write_text("# Configuration reference\n\nan older page\n", encoding="utf-8")
    monkeypatch.setattr(docs_configuration, "REFERENCE", page)
    monkeypatch.setattr(docs_configuration, "ROOT", tmp_path)

    assert main(["--check"]) == 1
    assert page.read_text(encoding="utf-8").endswith("an older page\n")

    assert main([]) == 0
    assert main(["--check"]) == 0
    assert "| `baton.public-url` |" in page.read_text(encoding="utf-8")
