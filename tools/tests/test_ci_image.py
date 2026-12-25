from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from tools.ci_image import (
    DOCKERIGNORE,
    IMAGE_BOARD,
    LUCIDE_LICENSE,
    NONCE_PLACEHOLDER,
    RELEASE_PROBE,
    ROOT,
    SERVER_DISTRIBUTION,
    Health,
    allowed_contract_patterns,
    board_problems,
    claim_problems,
    console_problems,
    contract_problems,
    current_problems,
    dbm_problems,
    expected_contracts,
    license_list_problems,
    migration_problems,
    notice_problems,
    page_problems,
    repository_revisions,
    sampler_problems,
    server_license_problems,
    session_problems,
    text_problems,
)

DOCKERIGNORE_TEXT = """\
*
!pyproject.toml
!contracts/openapi.yaml
!contracts/schemas/
**/__pycache__
"""


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _contracts(tmp_path: Path) -> Path:
    contracts = tmp_path / "contracts"
    (contracts / "schemas" / "item").mkdir(parents=True)
    (contracts / "openapi.yaml").write_text("openapi: 3.1.0\n", encoding="utf-8")
    (contracts / "schemas" / "item" / "1.json").write_text("{}", encoding="utf-8")
    (contracts / "hooks.md").write_text("# Hooks\n", encoding="utf-8")
    return contracts


def test_the_allowed_contract_paths_come_from_the_negated_lines() -> None:
    assert allowed_contract_patterns(DOCKERIGNORE_TEXT) == ["openapi.yaml", "schemas/"]


def test_the_image_build_lets_in_the_documents_the_server_reads() -> None:
    patterns = allowed_contract_patterns(DOCKERIGNORE.read_text(encoding="utf-8"))

    assert {"openapi.yaml", "mcp-tools.json", "schemas/", "playbooks/"} <= set(patterns)


def test_expected_contracts_are_the_allowed_files_with_their_digests(tmp_path: Path) -> None:
    expected = expected_contracts(_contracts(tmp_path), ["openapi.yaml", "schemas/"])

    assert expected == {"openapi.yaml": _sha("openapi: 3.1.0\n"), "schemas/item/1.json": _sha("{}")}


def test_an_image_with_the_same_readable_read_only_documents_passes() -> None:
    expected = {"openapi.yaml": "a1"}

    assert contract_problems(expected, {"openapi.yaml": {"sha256": "a1", "writable": False}}) == []


def test_a_missing_unreadable_changed_writable_or_extra_document_is_named() -> None:
    expected = {"a.json": "1", "b.json": "2", "c.json": "3", "d.json": "4"}
    found = {
        "b.json": {"error": "PermissionError: Permission denied"},
        "c.json": {"sha256": "9", "writable": False},
        "d.json": {"sha256": "4", "writable": True},
        "e.json": {"sha256": "5", "writable": False},
    }

    assert contract_problems(expected, found) == [
        "/app/contracts/a.json is missing",
        "/app/contracts/b.json cannot be read by user 10001:10001: PermissionError: Permission denied",
        "/app/contracts/c.json differs from contracts/c.json",
        "/app/contracts/d.json can be changed by user 10001:10001",
        "/app/contracts/e.json is in the image but not in contracts/",
    ]


def test_a_container_is_settled_once_healthy_unhealthy_or_stopped() -> None:
    starting = Health.from_state({"Running": True, "Health": {"Status": "starting"}})
    healthy = Health.from_state({"Running": True, "Health": {"Status": "healthy"}})
    exited = Health.from_state({"Running": False, "ExitCode": 3, "Health": {"Status": "starting"}})

    assert (starting.settled(), healthy.settled(), exited.settled()) == (False, True, True)
    assert exited.exit_code == 3


def test_a_container_without_a_health_check_reports_none() -> None:
    assert Health.from_state({"Running": True}).status == "none"


INDEX = b"<!doctype html><bt-root></bt-root>"
POLICY = {"Content-Security-Policy": "default-src 'self'; script-src 'self' 'sha256-x'; frame-ancestors 'none'"}


def test_a_console_with_its_index_readable_and_read_only_passes() -> None:
    found = {"index.html": {"sha256": "a1", "writable": False}, "main-ISZMU5GI.js": {"sha256": "b2", "writable": False}}

    assert console_problems(found) == []


def test_a_console_without_its_index_or_with_an_unreadable_or_writable_file_is_named() -> None:
    found = {
        "chunk-B7n-n9W8.js": {"error": "PermissionError: Permission denied"},
        "favicon.svg": {"sha256": "c3", "writable": True},
    }

    assert console_problems(found) == [
        "/app/console/index.html is missing: the image serves no console",
        "/app/console/chunk-B7n-n9W8.js cannot be read by user 10001:10001: PermissionError: Permission denied",
        "/app/console/favicon.svg can be changed by user 10001:10001",
    ]


def test_a_page_answering_the_images_index_under_the_console_policy_passes() -> None:
    assert page_problems("/board", 200, POLICY, INDEX, _sha(INDEX.decode())) == []


def test_a_page_answering_the_images_index_with_its_own_style_nonce_passes() -> None:
    built = '<!doctype html><bt-root ngCspNonce="BATON_CSP_NONCE"></bt-root>'
    served = built.replace("BATON_CSP_NONCE", "q8ZfPj3mT0bK2wXy9LsA1g").encode()
    trial = {"Content-Security-Policy-Report-Only": "style-src 'self' 'nonce-q8ZfPj3mT0bK2wXy9LsA1g'"}

    assert page_problems("/", 200, {**POLICY, **trial}, served, _sha(built)) == []


def test_a_page_whose_style_nonce_is_not_the_trials_is_named() -> None:
    built = '<!doctype html><bt-root ngCspNonce="BATON_CSP_NONCE"></bt-root>'
    trial = {"Content-Security-Policy-Report-Only": "style-src 'self' 'nonce-q8ZfPj3mT0bK2wXy9LsA1g'"}

    assert page_problems("/", 200, {**POLICY, **trial}, built.encode(), _sha(built)) == [
        "GET / does not carry the style nonce of its Content-Security-Policy-Report-Only header"
    ]


def test_the_nonce_placeholder_is_the_one_the_server_replaces() -> None:
    from baton_server.integration.console.site import NONCE_PLACEHOLDER as SERVER_PLACEHOLDER

    assert NONCE_PLACEHOLDER == SERVER_PLACEHOLDER


def test_a_page_refused_answering_another_body_or_without_the_policy_is_named() -> None:
    problem = b'{"slug":"unauthorized"}'

    assert page_problems("/", 401, {}, problem, _sha(INDEX.decode())) == [
        "GET / answered 401, not the console's index.html"
    ]
    assert page_problems("/board", 200, {}, problem, _sha(INDEX.decode())) == [
        "GET /board did not answer /app/console/index.html",
        "GET /board has no console Content-Security-Policy: ''",
    ]


def test_the_board_is_checked_where_the_server_reads_it() -> None:
    from baton_server.integration.mcp.settings import IMAGE_BOARD as SERVER_BOARD

    assert SERVER_BOARD.as_posix() == IMAGE_BOARD


def test_a_board_folder_with_its_index_readable_and_read_only_passes() -> None:
    assert board_problems({"index.html": {"sha256": "a1", "writable": False}}) == []


def test_a_board_folder_without_its_index_or_with_a_writable_file_is_named() -> None:
    assert board_problems({"main.js": {"sha256": "b2", "writable": True}}) == [
        "/app/mcp-app/index.html is missing: the MCP App ui://baton/board answers that it is not installed",
        "/app/mcp-app/main.js can be changed by user 10001:10001",
    ]


def test_a_shipped_file_must_be_there_readable_read_only_and_the_repositorys() -> None:
    assert text_problems("/app/LICENSE", {"text": "Apache\n", "writable": False}, "Apache\n") == []
    assert text_problems("/app/NOTICE", None, "baton\n") == ["/app/NOTICE is missing"]
    assert text_problems("/app/NOTICE", {"error": "PermissionError: Permission denied"}, "baton\n") == [
        "/app/NOTICE cannot be read by user 10001:10001: PermissionError: Permission denied"
    ]
    assert text_problems("/app/LICENSE", {"text": "MIT\n", "writable": True}, "Apache\n") == [
        "/app/LICENSE differs from the repository's LICENSE",
        "/app/LICENSE can be changed by user 10001:10001",
    ]


def test_a_license_list_must_hold_lucides_license_and_the_board_its_block() -> None:
    lucide = LUCIDE_LICENSE.read_text(encoding="utf-8")
    angular = 'Package: @angular/core\nLicense: "MIT"\n'
    rewrapped = " ".join(lucide.split())  # line breaks do not matter, the words do

    assert license_list_problems("/app/console/3rdpartylicenses.txt", angular + rewrapped, lucide) == []
    assert license_list_problems("/app/console/3rdpartylicenses.txt", angular, lucide) == [
        "/app/console/3rdpartylicenses.txt does not hold Lucide's license (brand/icons/LICENSE)"
    ]
    assert license_list_problems("/app/mcp-app/index.html", f"<body>{lucide}</body>", lucide, block='id="x"') == [
        '/app/mcp-app/index.html has no license block (id="x")'
    ]


def _metadata_notice(distribution: str) -> str:
    from importlib.metadata import distribution as installed

    text = installed(distribution).read_text("licenses/NOTICE")
    assert text, f"{distribution} ships no licenses/NOTICE"
    return text


def test_the_repository_notice_carries_the_notices_of_the_servers_apache_dependencies() -> None:
    notices = {
        "prometheus_client": {
            "prometheus_client-0.27.0.dist-info/licenses/NOTICE": _metadata_notice("prometheus_client")
        },
        "structlog": {"structlog-26.1.0.dist-info/licenses/NOTICE": _metadata_notice("structlog")},
        "pyfly": {
            "pyfly/admin/static/assets/brand-NOTICE.md": None,
            "pyfly/admin/static/assets/vendor/firefly/NOTICE.md": None,
        },
    }

    assert notice_problems((ROOT / "NOTICE").read_text(encoding="utf-8"), notices) == []


def test_a_notice_without_its_header_or_a_dependencys_notice_is_named() -> None:
    notice = (
        "firefly baton\n\nCopyright 2026 Firefly Software Foundation\n\nacme\nCopyright 2020\n    The Acme Authors\n"
    )
    notices = {
        "acme": {"acme-1.0.dist-info/licenses/NOTICE": "acme\nCopyright 2020 The Acme Authors\n"},
        "zeta": {"zeta-2.0.dist-info/NOTICE.txt": "zeta\nCopyright 2021 Zeta Ltd\n"},
        "pyfly": {"pyfly/static/NOTICE.md": None},
    }

    assert notice_problems(notice, {"acme": notices["acme"]}) == []
    assert notice_problems("baton\nCopyright 2026 Firefly Software Foundation\n", {}) == [
        "NOTICE does not open with 'firefly baton / Copyright 2026 Firefly Software Foundation'"
    ]
    assert notice_problems(notice, notices) == [
        "NOTICE does not name pyfly's notice file pyfly/static/NOTICE.md",
        "NOTICE does not quote zeta's zeta-2.0.dist-info/NOTICE.txt",
    ]


def test_the_server_distribution_must_declare_and_hold_the_repositorys_license() -> None:
    assert server_license_problems({"license_files": ["LICENSE"], "license": "Apache\n"}, "Apache\n") == []
    assert server_license_problems({"license_files": [], "license": None}, "Apache\n") == [
        "firefly-baton-server declares no License-File: LICENSE (its pyproject.toml license-files)",
        "firefly-baton-server does not hold the repository's LICENSE in its .dist-info/licenses",
    ]


def test_the_dbm_modules_and_gnu_dbm_must_be_gone_from_the_image() -> None:
    assert dbm_problems([], [], []) == []
    files = ["_dbm.cpython-313-aarch64-linux-gnu.so", "_gdbm.cpython-313-x86_64-linux-gnu.so"]
    libraries = ["/usr/lib/x86_64-linux-gnu/libgdbm.so.6.0.0"]
    assert dbm_problems(files, ["_dbm", "_gdbm"], libraries) == [
        "lib-dynload/_dbm.cpython-313-aarch64-linux-gnu.so is in the image: it links Berkeley DB (libdb5.3)",
        "lib-dynload/_gdbm.cpython-313-x86_64-linux-gnu.so is in the image: it links GNU dbm (libgdbm6t64, "
        "GPL-3.0-or-later)",
        "_dbm can be imported in the image",
        "_gdbm can be imported in the image",
        "/usr/lib/x86_64-linux-gnu/libgdbm.so.6.0.0 is in the image: GNU dbm (GPL-3.0-or-later), which only _gdbm "
        "used; purge libgdbm6t64",
    ]


def test_the_release_probe_lists_both_dbm_modules_of_lib_dynload_and_nothing_else(tmp_path: Path) -> None:
    dynload = tmp_path / "lib-dynload"
    dynload.mkdir()
    names = ("_dbm.cpython-313-x86_64-linux-gnu.so", "_gdbm.cpython-313-x86_64-linux-gnu.so", "_dbmext.so", "_ssl.so")
    for name in names:
        (dynload / name).write_bytes(b"")
    completed = subprocess.run(
        [sys.executable, "-c", RELEASE_PROBE, SERVER_DISTRIBUTION],
        env={**os.environ, "PYTHONPATH": str(dynload)},
        capture_output=True,
        text=True,
        check=True,
    )
    found = set(json.loads(completed.stdout)["dbm_files"])
    assert {"_dbm.cpython-313-x86_64-linux-gnu.so", "_gdbm.cpython-313-x86_64-linux-gnu.so"} <= found
    assert not {"_dbmext.so", "_ssl.so"} & found


HISTORY = """\
0002 -> 0003 (head), Plans and teams: one ``plans`` row per plan.
0001 -> 0002, Identity and access: organizations, teams
members and agents.
<base> -> 0001, Foundation: schema privileges.
"""


def _revision(versions: Path, revision: str, down: str | None) -> None:
    down_line = f'down_revision = "{down}"' if down else "down_revision = None"
    text = f'"""Revision {revision}."""\n\nrevision = "{revision}"\n{down_line}\n'
    (versions / f"{revision}_change.py").write_text(text, encoding="utf-8")


def test_the_repository_revisions_and_head_come_from_the_migration_files(tmp_path: Path) -> None:
    for revision, down in (("0001", None), ("0002", "0001"), ("0003", "0002")):
        _revision(tmp_path, revision, down)

    assert repository_revisions(tmp_path) == ({"0001", "0002", "0003"}, {"0003"})


def test_an_image_whose_alembic_finds_every_revision_and_the_head_passes() -> None:
    assert migration_problems({"0001", "0002", "0003"}, {"0003"}, HISTORY) == []


def test_an_image_missing_a_revision_holding_another_or_at_another_head_is_named() -> None:
    assert migration_problems({"0001", "0002", "0003", "0004"}, {"0004"}, HISTORY) == [
        "the image's migrations lack revision 0004"
    ]
    assert migration_problems({"0001", "0002"}, {"0002"}, HISTORY) == [
        "the image's migrations hold revision 0003, which the repository has not"
    ]
    assert migration_problems({"0001", "0002", "0003"}, {"0002"}, HISTORY) == [
        "the image's migration head is ['0003'], the repository's ['0002']"
    ]
    assert migration_problems({"0001"}, {"0001"}, "") == ["the image's migrations lack revision 0001"]


def test_a_database_the_image_migrated_must_stand_at_the_repositorys_head() -> None:
    log = "INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.\n0049 (head)\n"

    assert current_problems(log, {"0049"}) == []
    assert current_problems("0048\n", {"0049"}) == [
        "after the image's alembic upgrade head the database is at [], not ['0049']"
    ]
    assert current_problems("0049 (head)\n", {"0050"}) == [
        "after the image's alembic upgrade head the database is at ['0049'], not ['0050']"
    ]


def test_a_session_started_through_the_image_with_its_token_passes() -> None:
    assert session_problems(201, {"session": {"id": "ses_1"}, "session_token": {"token": "btn_ses_x_y"}}) == []


def test_a_session_start_refused_or_without_a_token_is_named_without_the_answers_other_members() -> None:
    refused = {"type": "https://baton.dev/problems/forbidden", "title": "Forbidden", "detail": "ana@acme.test"}

    assert session_problems(403, refused) == [
        "POST /v1/sessions through the image answered 403 (https://baton.dev/problems/forbidden Forbidden), "
        "not a session token"
    ]
    assert session_problems(201, {"session": {"id": "ses_1"}}) == [
        "POST /v1/sessions through the image answered 201 (no problem), not a session token"
    ]
    assert session_problems(200, {"session_token": {"token": "btn_ses_x_y"}}) == [
        "POST /v1/sessions through the image answered 200 (no problem), not a session token"
    ]


def test_a_claim_granted_through_the_image_passes() -> None:
    assert claim_problems(200, {"outcome": "granted", "claim": {"id": "clm_1"}}) == []


def test_a_claim_that_waits_or_is_refused_through_the_image_is_named() -> None:
    assert claim_problems(200, {"outcome": "waiting"}) == [
        "POST /v1/claims through the image answered 200 (waiting), not a granted claim"
    ]
    assert claim_problems(404, {"type": "https://baton.dev/problems/not-found", "title": "Not found"}) == [
        "POST /v1/claims through the image answered 404 (https://baton.dev/problems/not-found Not found), "
        "not a granted claim"
    ]


def test_an_image_that_traces_every_request_passes() -> None:
    assert sampler_problems(["PATH=/app/.venv/bin", "OTEL_TRACES_SAMPLER=always_on"]) == []


def test_an_image_whose_sampler_follows_the_caller_or_is_unset_is_named() -> None:
    named = [
        "the image does not set OTEL_TRACES_SAMPLER=always_on: a caller's traceparent could switch its tracing off"
    ]

    assert sampler_problems(["PATH=/app/.venv/bin"]) == named
    assert sampler_problems(["OTEL_TRACES_SAMPLER=parentbased_always_on"]) == named
