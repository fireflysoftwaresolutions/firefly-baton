"""The runner of the console's Playwright flows against a real server: what it hands Playwright, and what it refuses."""

from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest

from e2e.harness import console_flows
from e2e.harness.console import Console
from e2e.harness.keycloak import Person
from e2e.harness.seed import DemoWorld, SeedReport


def test_the_people_file_names_each_fixture_person_with_their_keycloak_account_and_only_the_user_reads_it(
    tmp_path: Path,
) -> None:
    lea = Person("lea", "Lea Park", "lea@acme.example", "lea-secret")
    omar = Person("omar", "Omar Haddad", "omar@acme.example", "omar-secret")
    world = DemoWorld(
        "http://127.0.0.1:1",
        SeedReport(),
        consoles={"omar": Console("http://127.0.0.1:1", omar), "lea": Console("http://127.0.0.1:1", lea)},
    )

    path = console_flows.write_people(world, tmp_path)

    assert json.loads(path.read_text(encoding="utf-8")) == {
        "lea": {"username": "lea", "password": "lea-secret"},
        "omar": {"username": "omar", "password": "omar-secret"},
    }
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_playwright_runs_against_the_real_server_with_the_people_file() -> None:
    environment = console_flows.playwright_environment(
        {"PATH": "/usr/bin"}, "http://127.0.0.1:8123", Path("/runs/people.json")
    )

    assert environment == {
        "PATH": "/usr/bin",
        "BATON_E2E_BASE_URL": "http://127.0.0.1:8123",
        "BATON_E2E_PEOPLE": "/runs/people.json",
    }


def test_without_a_built_console_the_runner_starts_nothing_and_says_to_build_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(console_flows, "BUILT_CONSOLE", tmp_path / "dist" / "console" / "browser")

    def started(*_arguments: object, **_keywords: object) -> int:
        raise AssertionError("the runner started the servers without a built console")

    monkeypatch.setattr(console_flows, "run_flows", started)

    assert console_flows.main(["inbox.spec.ts"]) == 2
    assert "npm run build" in capsys.readouterr().err


def test_the_tokens_file_holds_the_session_tokens_the_flows_act_with_and_only_the_user_reads_it(
    tmp_path: Path,
) -> None:
    world = DemoWorld(
        "http://127.0.0.1:1",
        SeedReport(),
        sessions={"ses-ana-refunds": "ses_1", "ses-ana-drafts": "ses_2", "ses-lea-study": "ses_3"},
        session_tokens={
            "ses-ana-refunds": "btn_ses_refunds",
            "ses-ana-drafts": "btn_ses_drafts",
            "ses-lea-study": "btn_con_study",
        },
    )

    path = console_flows.write_tokens(world, tmp_path)

    assert path == tmp_path / "tokens.json"
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "ana-refunds": "btn_ses_refunds",
        "lea-study": "btn_con_study",
    }
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
