"""AC-148: every request is traced without personal data.

``baton-server`` runs as its own process, started the way an operator starts it, on a database of its own in the
integration suite's PostgreSQL 17, with the logging the prod profile runs (JSON lines at ``INFO`` with the access log
on) and OpenTelemetry's console exporter, so each span the server ends is written to the process's output as the
SDK exports it. Ben's agent sends a claim request with a W3C ``traceparent``; the server is then stopped, which
flushes the spans it still held, and its output and one scrape of its management port taken before the stop are the
evidence:

- the server span of the claim request carries the caller's trace id, the caller's span as its parent, and the
  correlation id the answer gave;
- ``baton_claim_check_duration_seconds`` counts the request;
- the request's access log line carries the same trace id and correlation id and Ben's member id, and neither his
  name, his email, his tokens nor the claim's reason, and neither does the span.

A correlation id that is not a plain token (here an email) reaches neither the log line nor the span.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import signal
import sys
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from prometheus_client.parser import text_string_to_metric_families

from baton_protocol.ids import encode
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.integration.conftest import BatonDatabase, Organization, create_organization
from packages.server.tests.integration.test_shutdown import device_token, started
from packages.server.tests.mcp.conftest import Member, add_member

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the test stops the server's process group")

TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
CALLER_SPAN = "00f067aa0ba902b7"
OTHER_TRACE_ID = "0af7651916cd43dd8448eb211c80319c"
EMAIL_AS_CORRELATION = "ben.okafor@example.com"
REASON = "Ben checks the refund totals of the fourth quarter"
STOP_SECONDS = 30.0

PROD_LOGGING = {
    # The prod profile's logging (pyfly.yaml), which the test profile turns down.
    "PYFLY_LOGGING_FORMAT": "json",
    "PYFLY_LOGGING_LEVEL_ROOT": "INFO",
    "PYFLY_WEB_REQUEST_LOGGING_ENABLED": "true",
    # Every span the server ends, written to its output by the SDK's console exporter, 50 ms after it ends.
    "PYFLY_OBSERVABILITY_TRACING_EXPORTER": "console",
    "OTEL_BSP_SCHEDULE_DELAY": "50",
}


@dataclass(frozen=True)
class Telemetry:
    """What the served claim requests left: their answers, the count of claim requests the check latency metric
    took, and every JSON document the process wrote (log lines and exported spans)."""

    ben: Member
    tokens: tuple[str, ...]
    email: str
    claimed: httpx.Response
    disguised: httpx.Response
    counted: float
    documents: list[dict[str, Any]]

    def spans(self, trace_id: str) -> list[dict[str, Any]]:
        return [
            document
            for document in self.documents
            if isinstance(document.get("context"), dict) and document["context"].get("trace_id") == f"0x{trace_id}"
        ]

    def span_of(self, line: dict[str, Any]) -> dict[str, Any]:
        """The span the log line was written in, by the trace and span ids the line carries."""
        (span,) = [
            span for span in self.spans(line["trace_id"]) if span["context"]["span_id"] == f"0x{line['span_id']}"
        ]
        return span

    def access_lines(self, trace_id: str) -> list[dict[str, Any]]:
        return [
            document
            for document in self.documents
            if document.get("event") == "http_request" and document.get("trace_id") == trace_id
        ]


def documents_of(output: str) -> list[dict[str, Any]]:
    """Every JSON object in ``output``: one a line for log lines, several lines each for exported spans."""
    decoder = json.JSONDecoder()
    found: list[dict[str, Any]] = []
    index = 0
    while (start := output.find("{", index)) != -1:
        try:
            value, end = decoder.raw_decode(output, start)
        except ValueError:
            index = start + 1
            continue
        if isinstance(value, dict):
            found.append(dict[str, Any](value))
        index = end
    return found


def claims_counted(management_url: str) -> float:
    """Claim requests of one path that ``baton_claim_check_duration_seconds`` has counted, from one scrape."""
    answer = httpx.get(f"{management_url}/actuator/prometheus", timeout=5)
    assert answer.status_code == 200, answer.text[:300]
    return sum(
        sample.value
        for family in text_string_to_metric_families(answer.text)
        for sample in family.samples
        if sample.name == "baton_claim_check_duration_seconds_count"
        and sample.labels == {"operation": "claim", "paths": "1"}
    )


@dataclass(frozen=True)
class Ben:
    """Ben, a contributor of the organization's project through its team, with his laptop's device token."""

    org: Organization
    member: Member
    email: str
    device_token: str


async def ben_of(database: BatonDatabase) -> Ben:
    """Ben in a new organization whose source is bound to its project as a whole."""
    org = await create_organization(database)
    member = await add_member(database, org, "Ben")
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO source_bindings (org_id, id, project_id, source_id, path_prefix, prefix_range) "
            "VALUES ($1, $2, $3, $4, '', '(,)')",
            org.id,
            uuid.uuid4(),
            org.project_id,
            org.source_id,
        )
        email = await connection.fetchval("SELECT email FROM members WHERE id = $1", member.member_id)
    his = dataclasses.replace(org, member_id=member.member_id, device_id=member.device_id)
    token = await device_token(database, his, frozenset({Scope.READ, Scope.CLAIMS}))
    return Ben(org, member, str(email), token)


def claim(url: str, ben: Ben, session_token: str, pattern: str, headers: dict[str, str]) -> httpx.Response:
    """Ben's agent claims ``pattern`` of the project's source, with ``headers`` on the request."""
    resource = {"kind": "path", "source": encode("src", ben.org.source_id), "patterns": [pattern]}
    return httpx.post(
        f"{url}/v1/claims",
        json={"resource": resource, "mode": "exclusive", "reason": REASON},
        headers={"Authorization": f"Bearer {session_token}", "Idempotency-Key": uuid.uuid4().hex, **headers},
        timeout=10,
    )


@pytest.fixture(scope="module")
def telemetry(database_factory: Any, tmp_path_factory: pytest.TempPathFactory) -> Telemetry:
    database = database_factory("baton_telemetry")
    ben = asyncio.run(ben_of(database))
    with started(database, tmp_path_factory.mktemp("telemetry"), extra=PROD_LOGGING) as served:
        start = {
            "host_kind": "claude-code",
            "host_session_id": uuid.uuid4().hex,
            "project": encode("prj", ben.org.project_id),
        }
        session = httpx.post(
            f"{served.url}/v1/sessions",
            json=start,
            headers={"Authorization": f"Bearer {ben.device_token}", "Idempotency-Key": uuid.uuid4().hex},
            timeout=10,
        )
        assert session.status_code == 201, session.text
        session_token = session.json()["session_token"]["token"]
        before = claims_counted(served.management_url)
        traced = {"traceparent": f"00-{TRACE_ID}-{CALLER_SPAN}-01"}
        claimed = claim(served.url, ben, session_token, "reports/q4-refunds.md", traced)
        disguised = claim(
            served.url,
            ben,
            session_token,
            "reports/q4-returns.md",
            {"traceparent": f"00-{OTHER_TRACE_ID}-{CALLER_SPAN}-01", "X-Correlation-Id": EMAIL_AS_CORRELATION},
        )
        counted = claims_counted(served.management_url) - before
        served.process.send_signal(signal.SIGTERM)
        served.process.wait(timeout=STOP_SECONDS)
        output = served.log.read_text(encoding="utf-8", errors="replace")
    return Telemetry(
        ben.member, (ben.device_token, session_token), ben.email, claimed, disguised, counted, documents_of(output)
    )


def test_a_claim_request_with_a_traceparent_is_traced_counted_and_logged_with_bens_member_id_only(
    telemetry: Telemetry,
) -> None:
    """AC-148: the trace carries the caller's trace id and the correlation id, the check latency metric counts the
    request, and the log line holds Ben's member id but not his name, email or token."""
    assert telemetry.claimed.status_code == 200, telemetry.claimed.text
    correlation_id = telemetry.claimed.headers["X-Correlation-Id"]
    assert telemetry.counted == 2

    (line,) = telemetry.access_lines(TRACE_ID)
    assert (line["method"], line["path"], line["status_code"]) == ("POST", "/v1/claims", 200)
    assert line.get("correlation_id") == correlation_id
    assert line.get("member_id") == encode("mbr", telemetry.ben.member_id)

    server = telemetry.span_of(line)
    assert (server["name"], server["kind"]) == ("POST /v1/claims", "SpanKind.SERVER")
    assert server["parent_id"] == f"0x{CALLER_SPAN}"
    assert server["attributes"]["baton.correlation_id"] == correlation_id

    for written in (json.dumps(line), json.dumps(server)):
        for personal in ("Ben", telemetry.email, REASON, *telemetry.tokens):
            assert personal not in written


def test_a_correlation_id_that_is_not_a_plain_token_reaches_neither_the_log_line_nor_the_trace(
    telemetry: Telemetry,
) -> None:
    assert telemetry.disguised.status_code == 200, telemetry.disguised.text
    (line,) = telemetry.access_lines(OTHER_TRACE_ID)
    assert line.get("member_id") == encode("mbr", telemetry.ben.member_id)
    assert "correlation_id" not in line
    assert "baton.correlation_id" not in telemetry.span_of(line)["attributes"]
    assert EMAIL_AS_CORRELATION not in json.dumps(telemetry.spans(OTHER_TRACE_ID))


def test_each_request_is_one_server_span_the_one_its_log_lines_name(telemetry: Telemetry) -> None:
    """pyfly's tracing filter opens the request's server span, which baton's filters annotate and the log lines name;
    no second server span of the same request sits beside it in the caller's trace."""
    (line,) = telemetry.access_lines(TRACE_ID)
    servers = [span for span in telemetry.spans(TRACE_ID) if span["kind"] == "SpanKind.SERVER"]
    assert [span["context"]["span_id"] for span in servers] == [f"0x{line['span_id']}"]


UNSAMPLED_TRACE_ID = "5b8efff798038103d269b633813fc60c"


@pytest.mark.parametrize("sampler", [None, "parentbased_traceidratio"], ids=["unset", "parentbased_traceidratio"])
def test_a_request_whose_caller_sends_its_sampled_flag_off_is_traced_all_the_same(
    sampler: str | None, baton: BatonDatabase, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A caller cannot keep its requests out of the server's traces: with ``OTEL_TRACES_SAMPLER`` unset, or set to a
    sampler that follows the caller's ``traceparent``, a request whose ``traceparent`` ends in ``-00`` still ends
    with its server span exported, and a sampler the server does not apply is named once in a start warning."""
    if sampler is None:
        monkeypatch.delenv("OTEL_TRACES_SAMPLER", raising=False)
    else:
        monkeypatch.setenv("OTEL_TRACES_SAMPLER", sampler)
    with started(baton, tmp_path, extra=PROD_LOGGING) as served:
        answered = httpx.get(
            f"{served.url}/v1/me",
            headers={"traceparent": f"00-{UNSAMPLED_TRACE_ID}-{CALLER_SPAN}-00"},
            timeout=10,
        )
        served.process.send_signal(signal.SIGTERM)
        served.process.wait(timeout=STOP_SECONDS)
        documents = documents_of(served.log.read_text(encoding="utf-8", errors="replace"))

    assert answered.status_code == 401, answered.text
    spans = [
        document
        for document in documents
        if isinstance(document.get("context"), dict)
        and document["context"].get("trace_id") == f"0x{UNSAMPLED_TRACE_ID}"
    ]
    assert [(span["name"], span["kind"], span["parent_id"]) for span in spans if span["kind"] == "SpanKind.SERVER"] == [
        ("GET /v1/me", "SpanKind.SERVER", f"0x{CALLER_SPAN}")
    ]
    warnings = [document for document in documents if document.get("setting") == "OTEL_TRACES_SAMPLER"]
    if sampler is None:
        assert warnings == []
    else:
        assert [(warning["level"], warning["setting"], warning["value"]) for warning in warnings] == [
            ("warning", "OTEL_TRACES_SAMPLER", sampler)
        ]
