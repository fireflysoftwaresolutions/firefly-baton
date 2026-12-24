"""The built console served under ``/`` (ADR 0018) through the platform's filter chain: its files with their cache
policy, the fallback to ``index.html`` for console routes, the server's own prefixes left to their routes, and the
console's security headers.

The slice holds the platform filters, the console filter and a probe controller with a route under each prefix the
console must never shadow; the build is a small folder written by the test, shaped like ``ng build console``'s.
"""

import base64
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fastapi import FastAPI
from pyfly.container import rest_controller
from pyfly.core import Config
from pyfly.testing import PyFlyTestClient
from pyfly.testing import client as pyfly_client
from pyfly.testing.slice_context import slice_context
from pyfly.web import get_mapping, request_mapping
from starlette.testclient import TestClient

from baton_server.app import web_application
from baton_server.configuration import BatonProperties
from baton_server.integration.console import ConsoleFilter
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Unauthorized
from baton_server.shared.kernel.principal import CallerAuthenticator, OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.web.principal import BatonPermissionEvaluator
from baton_server.shared.web.problems import ProblemAdvice
from baton_server.shared.web.security import (
    BatonAuthenticationFilter,
    ConsoleCsrfFilter,
    RateLimitFilter,
    ResponsePolicyFilter,
)

TOKEN = "btn_dev_" + "A" * 43 + "_AAAAAA"
IMPORT_MAP = '{"imports":{},"integrity":{"./chunk-B7n-n9W8.js":"sha384-x"}}'
# SHA-256 of IMPORT_MAP, base64, worked out with openssl: the hash a browser computes for the inline import map.
IMPORT_MAP_HASH = "'sha256-jUZoc9PRlb2KEGLU37dl8vdMayUmN3PrwkhP+/YF8XE='"
INDEX = (
    '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8"/>\n<title>baton</title>\n'
    f'<script type="importmap">{IMPORT_MAP}</script><base href="/"/>\n'
    '<link rel="stylesheet" href="styles-V2NV2SWX.css">\n</head>\n<body>\n<bt-root></bt-root>\n'
    '<script src="main-ISZMU5GI.js" type="module"></script>\n</body>\n</html>\n'
)
MAIN = "console.log('baton');\n"
BROWSER = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
YEAR = "public, max-age=31536000, immutable"

# A route under each prefix that belongs to the server, not to the console.
SERVER_PATHS = (
    "/v1/stream",
    "/auth/login",
    "/mcp",
    "/mcp/all",
    "/.well-known/oauth-protected-resource",
    "/actuator/health",
)


def caller() -> Principal:
    return Principal(
        org_id=uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f"),
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ}),
        trust=TrustLevel.DEVICE_CLI,
        surface=Surface.LOCAL,
        member_id=uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000000a"),
        token_id=uuid.uuid4(),
        org_role=OrgRole.MEMBER,
    )


class TokenAuthenticator(CallerAuthenticator):
    async def authenticate_bearer(self, presented: str, request_id: str) -> Principal:
        if presented != TOKEN:
            raise Unauthorized("The bearer token is not a baton token.")
        return caller()

    async def authenticate_console_cookie(
        self, cookie: str, *, csrf: str | None, mutating: bool, request_id: str
    ) -> Principal:
        raise Unauthorized("No console session.")


@rest_controller
@request_mapping("")
class ServerRoutes:
    @get_mapping("/v1/stream")
    async def stream(self) -> dict[str, str]:
        return {"route": "/v1/stream"}

    @get_mapping("/auth/login")
    async def login(self) -> dict[str, str]:
        return {"route": "/auth/login"}

    @get_mapping("/mcp")
    async def mcp(self) -> dict[str, str]:
        return {"route": "/mcp"}

    @get_mapping("/mcp/all")
    async def mcp_all(self) -> dict[str, str]:
        return {"route": "/mcp/all"}

    @get_mapping("/.well-known/oauth-protected-resource")
    async def metadata(self) -> dict[str, str]:
        return {"route": "/.well-known/oauth-protected-resource"}

    @get_mapping("/actuator/health")
    async def health(self) -> dict[str, str]:
        return {"route": "/actuator/health"}


def build(root: Path) -> Path:
    """A console build shaped like ``ng build console``'s: hashed bundles, copied assets, and ``index.html``."""
    folder = root / "browser"
    (folder / "brand" / "logos").mkdir(parents=True)
    (folder / "index.html").write_text(INDEX, encoding="utf-8")
    (folder / "main-ISZMU5GI.js").write_text(MAIN, encoding="utf-8")
    (folder / "chunk-B7n-n9W8.js").write_text("export const a = 1;\n", encoding="utf-8")
    (folder / "styles-V2NV2SWX.css").write_text("body{margin:0}\n", encoding="utf-8")
    (folder / "favicon.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
    (folder / "brand" / "logos" / "firefly-baton-compact-reversed.svg").write_text("<svg/>", encoding="utf-8")
    (folder / "icon-maskable-512.png").write_bytes(b"\x89PNG")
    (root / "secret.txt").write_text("outside the build", encoding="utf-8")
    return folder


def directives(policy: str) -> dict[str, str]:
    """A Content-Security-Policy header as its directives: each name with its value."""
    parsed: dict[str, str] = {}
    for part in policy.split(";"):
        name, _, value = part.strip().partition(" ")
        parsed[name] = value
    return parsed


@asynccontextmanager
async def _started(_: FastAPI) -> AsyncIterator[None]:
    yield


@asynccontextmanager
async def serving(console_dir: str) -> AsyncIterator[FastAPI]:
    config = Config(
        {
            "pyfly": {
                "web": {"request-logging": {"enabled": False}},
                "data": {"enabled": False},
                "security": {"csrf": {"enabled": False}},
            },
            "baton": {"profile": "test", "public-url": "http://127.0.0.1:8080", "console": {"dir": console_dir}},
        }
    )
    async with await slice_context(
        BatonProperties,
        ProblemAdvice,
        BatonPermissionEvaluator,
        ResponsePolicyFilter,
        ConsoleCsrfFilter,
        ConsoleFilter,
        BatonAuthenticationFilter,
        RateLimitFilter,
        ServerRoutes,
        config=config,
        overrides={CallerAuthenticator: TokenAuthenticator()},
    ) as context:
        yield web_application(context, _started)


def text(response: pyfly_client.TestResponse) -> str:
    return response.body.decode()


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return build(tmp_path)


@pytest.fixture
async def app(folder: Path) -> AsyncIterator[FastAPI]:
    async with serving(str(folder)) as served:
        yield served


@pytest.fixture
def client(app: FastAPI) -> PyFlyTestClient:
    return PyFlyTestClient(app)


@pytest.fixture(autouse=True)
def _no_settings_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYFLY_BATON_PUBLIC_URL", raising=False)
    monkeypatch.delenv("PYFLY_BATON_CONSOLE_DIR", raising=False)


def test_the_root_answers_the_consoles_index_never_to_be_stored(client: PyFlyTestClient) -> None:
    response = client.get("/", headers={"Accept": BROWSER})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert text(response) == INDEX
    assert response.headers["cache-control"] == "no-store"


def test_a_console_route_falls_back_to_the_index(client: PyFlyTestClient) -> None:
    for path in ("/board", "/p/acme/market-study/claims", "/confirm/pcf_01hzx", "/device"):
        response = client.get(path)
        assert (path, response.status_code, text(response)) == (path, 200, INDEX)
        assert response.headers["cache-control"] == "no-store"


def test_a_page_whose_last_segment_looks_like_a_file_still_opens_in_the_browser(client: PyFlyTestClient) -> None:
    response = client.get("/p/vercel/next.js", headers={"Accept": BROWSER})

    assert response.status_code == 200
    assert text(response) == INDEX


def test_a_missing_asset_is_not_found_instead_of_the_index(client: PyFlyTestClient) -> None:
    response = client.get("/chunk-GONE1234.js", headers={"Accept": "*/*", "X-Request-Id": "req-console-1"})

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    assert (response.json()["slug"], response.json()["instance"]) == ("not-found", "req-console-1")
    assert response.headers["referrer-policy"] == "no-referrer"


def test_a_hashed_bundle_is_served_with_a_year_of_immutable_cache(client: PyFlyTestClient) -> None:
    main = client.get("/main-ISZMU5GI.js")
    chunk = client.get("/chunk-B7n-n9W8.js")
    styles = client.get("/styles-V2NV2SWX.css")

    assert (main.status_code, text(main)) == (200, MAIN)
    assert main.headers["content-type"].startswith("text/javascript")
    assert [answer.headers["cache-control"] for answer in (main, chunk, styles)] == [YEAR, YEAR, YEAR]


def test_a_copied_asset_without_a_hash_is_revalidated(client: PyFlyTestClient) -> None:
    for path in ("/favicon.svg", "/brand/logos/firefly-baton-compact-reversed.svg", "/icon-maskable-512.png"):
        response = client.get(path)
        assert (path, response.status_code, response.headers["cache-control"]) == (path, 200, "no-cache")
    index = client.get("/index.html")
    assert (index.status_code, index.headers["cache-control"]) == (200, "no-store"), "a nonce is never reused"


def test_the_servers_own_prefixes_reach_their_routes_even_from_a_browser(client: PyFlyTestClient) -> None:
    # pyfly answers a browser's Accept header in XML: the route's own answer either way, never the console's page.
    for path in SERVER_PATHS:
        response = client.get(path, headers={"Accept": BROWSER, "Authorization": f"Bearer {TOKEN}"})
        assert (path, response.status_code) == (path, 200)
        assert f"<route>{path}</route>" in text(response), path
        assert "content-security-policy" not in response.headers, path


def test_an_unknown_api_path_is_the_apis_problem_not_the_console(client: PyFlyTestClient) -> None:
    signed = client.get("/v1/nothing-here", headers={"Accept": BROWSER, "Authorization": f"Bearer {TOKEN}"})
    anonymous = client.get("/v1/nothing-here", headers={"Accept": BROWSER})

    assert (signed.status_code, signed.json()["slug"]) == (404, "not-found")
    assert (anonymous.status_code, anonymous.json()["slug"]) == (401, "unauthorized")


def test_a_path_that_only_starts_like_a_server_prefix_is_a_console_route(client: PyFlyTestClient) -> None:
    response = client.get("/authors", headers={"Accept": BROWSER})

    assert (response.status_code, text(response)) == (200, INDEX)


def test_a_write_to_a_console_path_is_not_served_by_the_console(client: PyFlyTestClient) -> None:
    response = client.post("/board")

    assert response.status_code == 401
    assert "content-security-policy" not in response.headers


def test_a_head_request_answers_the_headers_without_the_body(app: FastAPI) -> None:
    response = TestClient(app).head("/main-ISZMU5GI.js")

    assert response.status_code == 200
    assert response.headers["cache-control"] == YEAR
    assert response.content == b""


def test_no_file_outside_the_build_is_served(client: PyFlyTestClient) -> None:
    for path in ("/%2e%2e/secret.txt", "/..%2fsecret.txt", "/brand/%2e%2e/%2e%2e/secret.txt"):
        response = client.get(path, headers={"Accept": "*/*"})
        assert "outside the build" not in text(response), path


def test_the_consoles_answers_carry_its_strict_security_headers(client: PyFlyTestClient) -> None:
    for path in ("/", "/board", "/main-ISZMU5GI.js", "/favicon.svg"):
        headers = client.get(path).headers
        policy = directives(headers["content-security-policy"])
        assert policy["default-src"] == "'self'", path
        assert policy["script-src"] == f"'self' {IMPORT_MAP_HASH}", path
        assert policy["style-src"] == "'self' 'unsafe-inline'", path
        assert policy["connect-src"] == "'self'", path
        assert policy["object-src"] == "'none'", path
        assert policy["base-uri"] == "'self'", path
        assert policy["frame-ancestors"] == "'none'", path
        assert policy["require-trusted-types-for"] == "'script'", path
        assert headers["x-content-type-options"] == "nosniff", path
        assert headers["x-frame-options"] == "DENY", path
        assert headers["referrer-policy"] == "no-referrer", path


def test_a_rebuilt_index_gets_the_policy_of_its_new_import_map(client: PyFlyTestClient, folder: Path) -> None:
    client.get("/")
    rebuilt = INDEX.replace(IMPORT_MAP, '{"imports":{"./a.js":"./b.js"}}')
    (folder / "index.html").write_text(rebuilt + "\n", encoding="utf-8")

    response = client.get("/")

    assert text(response) == rebuilt + "\n"
    assert "'sha256-4g3VGQigHAGZDC8u6H0Bnqu3V5EatBIwcYS+GPtw7rA='" in response.headers["content-security-policy"]
    assert IMPORT_MAP_HASH not in response.headers["content-security-policy"]


NONCED = INDEX.replace("<bt-root></bt-root>", '<bt-root ngCspNonce="BATON_CSP_NONCE"></bt-root>')
"""A build whose root element carries the nonce placeholder the server replaces (ngCspNonce)."""


def nonce_of(response: pyfly_client.TestResponse) -> str:
    """The nonce the page's root element names."""
    page = text(response)
    start = page.index('ngCspNonce="') + len('ngCspNonce="')
    return page[start : page.index('"', start)]


def test_every_index_answer_carries_a_fresh_nonce_in_the_page_and_the_report_only_style_policy(
    client: PyFlyTestClient, folder: Path
) -> None:
    """The stricter style policy runs first as Content-Security-Policy-Report-Only: style-src allows the page's own
    nonce, at least 128 bits and new for every answer, and no inline style; the enforced policy is unchanged."""
    (folder / "index.html").write_text(NONCED, encoding="utf-8")

    answers = [client.get(path, headers={"Accept": BROWSER}) for path in ("/", "/board", "/index.html", "/")]

    nonces = [nonce_of(answer) for answer in answers]
    assert len(set(nonces)) == len(nonces)
    for answer, nonce in zip(answers, nonces, strict=True):
        assert "BATON_CSP_NONCE" not in text(answer)
        assert len(base64.urlsafe_b64decode(nonce + "=" * (-len(nonce) % 4))) >= 16
        trial = directives(answer.headers["content-security-policy-report-only"])
        assert trial["style-src"] == f"'self' 'nonce-{nonce}'"
        assert trial["script-src"] == f"'self' {IMPORT_MAP_HASH}"
        assert trial["report-uri"] == "/v1/csp-reports"
        assert directives(answer.headers["content-security-policy"])["style-src"] == "'self' 'unsafe-inline'"


def test_a_bundle_carries_no_report_only_policy(client: PyFlyTestClient) -> None:
    for path in ("/main-ISZMU5GI.js", "/favicon.svg"):
        assert "content-security-policy-report-only" not in client.get(path).headers, path


async def test_with_the_console_turned_off_the_root_stays_the_apis() -> None:
    async with serving("") as app:
        response = PyFlyTestClient(app).get("/", headers={"Accept": BROWSER})

    assert response.status_code == 401
    assert response.json()["slug"] == "unauthorized"
