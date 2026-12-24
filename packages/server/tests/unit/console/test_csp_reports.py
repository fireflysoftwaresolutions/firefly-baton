"""The console's Content-Security-Policy violation reports (``reportCspViolation``): a browser posts them without a
token or the console's CSRF header. baton reads at most 8 KiB, takes at most 30 at once from one address, stores and
journals nothing, and logs only the report's reduced fields, never its sample, its policy or a query string."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from pyfly.web.adapters.starlette.filter_chain import WebFilterChainMiddleware
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from baton_server.configuration import BatonProperties
from baton_server.integration.console import reports
from baton_server.integration.console.reports import CspReportFilter

SECRET_PAGE = "https://baton.example/p/acme/payroll?token=s3cr3t"  # noqa: S105 - a page address a log must never show
REPORT = {
    "csp-report": {
        "document-uri": SECRET_PAGE,
        "violated-directive": "style-src-attr",
        "effective-directive": "style-src-attr",
        "disposition": "report",
        "blocked-uri": "inline",
        "source-file": "https://baton.example/main-ISZMU5GI.js?v=1",
        "line-number": 12,
        "original-policy": "default-src 'self'",
        "script-sample": "color: red; /* Ana Ruiz salary */",
    }
}


class Logged:
    """Stands for the filter's logger: every line it was asked to write, with its fields."""

    def __init__(self) -> None:
        self.lines: list[tuple[str, dict[str, Any]]] = []

    def info(self, event: str, **fields: Any) -> None:
        self.lines.append((event, fields))


@pytest.fixture
def logged(monkeypatch: pytest.MonkeyPatch) -> Logged:
    recorder = Logged()
    monkeypatch.setattr(reports, "_log", recorder)
    return recorder


def client(metrics: object = None) -> httpx.AsyncClient:
    async def downstream(request: Request) -> PlainTextResponse:
        return PlainTextResponse("router", status_code=404)

    properties = BatonProperties.model_validate({"profile": "test", "public_url": "https://baton.example"})
    app = Starlette(routes=[Route("/v1/{rest:path}", downstream, methods=["GET", "POST"])])
    reports_filter = CspReportFilter(properties, metrics)  # pyright: ignore[reportArgumentType] - a recorder
    app.add_middleware(WebFilterChainMiddleware, filters=[reports_filter])
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://baton.example")


def sent(body: object, media: str = "application/csp-report") -> dict[str, Any]:
    return {"content": json.dumps(body).encode(), "headers": {"Content-Type": media}}


class Counted:
    """Stands for the metrics: each report counted by directive and disposition, and the dropped ones."""

    def __init__(self) -> None:
        self.taken: list[tuple[str, str]] = []
        self.dropped = 0

    def csp_report(self, directive: str, disposition: str) -> None:
        self.taken.append((directive, disposition))

    def csp_report_dropped(self) -> None:
        self.dropped += 1


async def test_a_report_is_taken_and_only_its_reduced_fields_are_logged(logged: Logged) -> None:
    counted = Counted()
    async with client(counted) as browser:
        answer = await browser.post("/v1/csp-reports", **sent(REPORT))

    assert answer.status_code == 204
    assert logged.lines == [
        (
            "csp_violation",
            {
                "effective_directive": "style-src-attr",
                "disposition": "report",
                "blocked_uri": "inline",
                "document_uri": "/p/acme/payroll",
                "source_file": "/main-ISZMU5GI.js",
                "line_number": 12,
                "column_number": None,
            },
        )
    ]
    written = json.dumps(logged.lines)
    assert "s3cr3t" not in written
    assert "salary" not in written
    assert "original" not in written
    assert counted.taken == [("style-src-attr", "report")]


async def test_another_origin_reads_as_its_scheme_and_host_and_a_forged_directive_as_other(logged: Logged) -> None:
    forged = {
        "csp-report": {
            "effective-directive": "style-src; secret=Ana Ruiz",
            "disposition": "enforce\nforged",
            "blocked-uri": "https://cdn.example.org/a.css?key=s3cr3t",
            "document-uri": "https://elsewhere.example/page?token=s3cr3t#x",
        }
    }
    async with client() as browser:
        answer = await browser.post("/v1/csp-reports", **sent(forged, "application/json"))

    assert answer.status_code == 204
    ((_, fields),) = logged.lines
    assert (fields["effective_directive"], fields["disposition"]) == ("other", "other")
    assert (fields["blocked_uri"], fields["document_uri"]) == ("https://cdn.example.org", "https://elsewhere.example")
    assert "s3cr3t" not in json.dumps(logged.lines)


async def test_a_report_over_8_kib_answers_413_and_is_not_logged(logged: Logged) -> None:
    big = {"csp-report": {"effective-directive": "style-src", "script-sample": "x" * 9000}}
    async with client() as browser:
        declared = await browser.post("/v1/csp-reports", **sent(big))

        async def chunks() -> AsyncIterator[bytes]:
            yield b'{"csp-report": {"script-sample": "'
            for _ in range(10):
                yield b"x" * 1024
            yield b'"}}'

        streamed = await browser.post(
            "/v1/csp-reports", content=chunks(), headers={"Content-Type": "application/csp-report"}
        )

    assert (declared.status_code, streamed.status_code) == (413, 413)
    assert declared.json()["slug"] == "bad-request"
    assert logged.lines == []


@pytest.mark.parametrize(
    ("body", "media"),
    [(REPORT, "text/plain"), ([REPORT], "application/csp-report"), ({"csp-report": "x"}, "application/csp-report")],
    ids=["another-media-type", "not-one-object", "csp-report-not-an-object"],
)
async def test_anything_but_one_report_object_answers_400(body: object, media: str, logged: Logged) -> None:
    async with client() as browser:
        answer = await browser.post("/v1/csp-reports", **sent(body, media))

    assert (answer.status_code, answer.json()["slug"]) == (400, "bad-request")
    assert logged.lines == []


async def test_past_thirty_reports_at_once_from_one_address_answers_429_and_counts_the_drop(logged: Logged) -> None:
    counted = Counted()
    async with client(counted) as browser:
        answers = [(await browser.post("/v1/csp-reports", **sent(REPORT))).status_code for _ in range(32)]

    assert answers == [204] * 30 + [429, 429]
    assert (len(logged.lines), counted.dropped) == (30, 2)


async def test_other_paths_and_reads_go_on_down_the_chain() -> None:
    async with client() as browser:
        read = await browser.get("/v1/csp-reports")
        other = await browser.post("/v1/claims", **sent(REPORT))

    assert (read.text, other.text) == ("router", "router")
