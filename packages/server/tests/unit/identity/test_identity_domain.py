"""Identity rules: token format and kinds, rotation and reuse, device login, console checks, organization, runners."""

import datetime as dt
import hashlib
import uuid

import pytest

from baton_server.identity.domain.console import (
    ConsoleSession,
    IdTokenClaims,
    check_id_token,
    pkce_challenge,
    safe_return_to,
)
from baton_server.identity.domain.device_login import (
    ApprovalNeedsFreshSignIn,
    DeviceAuthorization,
    DeviceLoginStatus,
    PollAnswer,
    new_user_code,
    normalize_user_code,
    proposed_device_name,
)
from baton_server.identity.domain.organization import (
    Member,
    MemberKind,
    MemberStatus,
    Organization,
    require_bootstrap_allowed,
)
from baton_server.identity.domain.runners import RunnerEnvironment, check_workload_claims
from baton_server.identity.domain.tokens import (
    MAX_LIFETIME,
    Token,
    TokenKind,
    TokenReuseDetected,
    TokenState,
    generate_token,
    hash_token,
    new_token,
    parse_token,
    validate_scopes,
)
from baton_server.shared.kernel.errors import Forbidden, ValidationFailed
from baton_server.shared.kernel.principal import OrgRole, Scope, Surface
from packages.server.tests.unit.shared.clock import START

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
DEVICE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000dede0")


def test_a_token_has_the_scannable_format_and_only_its_hash_is_kept() -> None:
    issued = generate_token(TokenKind.DEVICE)
    prefix, kind, secret, check = issued.plaintext.split("_")
    assert (prefix, kind, len(secret), len(check)) == ("btn", "dev", 43, 6)
    assert issued.token_hash == hashlib.sha256(issued.plaintext.encode()).digest()
    assert issued.plaintext not in repr(issued)
    assert parse_token(issued.plaintext) is TokenKind.DEVICE


def test_every_kind_has_its_own_code() -> None:
    assert {generate_token(kind).plaintext.split("_")[1] for kind in TokenKind} == {
        "dev", "ses", "run", "del", "svc", "con", "adm",
    }  # fmt: skip


@pytest.mark.parametrize("change", ["check", "secret", "kind", "prefix", "length", "unicode"])
def test_a_malformed_token_is_refused_by_its_shape_alone(change: str) -> None:
    token = generate_token(TokenKind.SESSION).plaintext
    prefix, kind, secret, check = token.split("_")
    altered = {
        "check": f"{prefix}_{kind}_{secret}_{'A' if check[0] != 'A' else 'B'}{check[1:]}",
        "secret": f"{prefix}_{kind}_{'0' if secret[0] != '0' else '1'}{secret[1:]}_{check}",
        "kind": f"{prefix}_xyz_{secret}_{check}",
        "prefix": f"bto_{kind}_{secret}_{check}",
        "length": f"{prefix}_{kind}_{secret[:-1]}_{check}",
        "unicode": f"{prefix}_{kind}_{secret[:-1]}é_{check}",
    }[change]
    assert parse_token(altered) is None


def test_agent_held_tokens_never_carry_admin() -> None:
    for kind in (
        TokenKind.DEVICE,
        TokenKind.SESSION,
        TokenKind.RUNNER,
        TokenKind.CONNECTOR,
        TokenKind.SERVICE,
        TokenKind.DELEGATED,
    ):
        with pytest.raises(ValidationFailed, match="admin"):
            validate_scopes(kind, frozenset({Scope.READ, Scope.ADMIN}))
    assert validate_scopes(TokenKind.ADMIN, frozenset({Scope.ADMIN})) == {Scope.ADMIN}


def test_connector_tokens_never_import_or_export_the_journal() -> None:
    for scope in (Scope.IMPORT, Scope.JOURNAL_EXPORT):
        with pytest.raises(ValidationFailed):
            validate_scopes(TokenKind.CONNECTOR, frozenset({Scope.READ, scope}))
    assert validate_scopes(TokenKind.CONNECTOR, frozenset({Scope.READ, Scope.CLAIMS})) == {Scope.READ, Scope.CLAIMS}


def test_lifetimes_are_capped_per_kind() -> None:
    assert MAX_LIFETIME[TokenKind.RUNNER] == dt.timedelta(hours=12)
    assert MAX_LIFETIME[TokenKind.CONNECTOR] == dt.timedelta(days=30)
    assert MAX_LIFETIME[TokenKind.ADMIN] == dt.timedelta(hours=1)
    token = new_token(
        org_id=ORG,
        token_id=uuid.uuid4(),
        secret=generate_token(TokenKind.SERVICE),
        scopes=frozenset({Scope.READ}),
        now=START,
        lifetime=dt.timedelta(days=900),
        subject_service_account_id=uuid.uuid4(),
    )
    assert token.expires_at == START + dt.timedelta(days=365)


def test_a_session_token_names_one_session_and_one_device() -> None:
    with pytest.raises(ValueError, match="one session and one device"):
        new_token(
            org_id=ORG,
            token_id=uuid.uuid4(),
            secret=generate_token(TokenKind.SESSION),
            scopes=frozenset({Scope.READ}),
            now=START,
            subject_member_id=ANA,
            device_id=DEVICE,
        )


def device_token(now: dt.datetime = START) -> Token:
    secret = generate_token(TokenKind.DEVICE)
    return new_token(
        org_id=ORG,
        token_id=uuid.uuid4(),
        secret=secret,
        scopes=frozenset({Scope.READ}),
        now=now,
        subject_member_id=ANA,
        device_id=DEVICE,
    )


def test_a_rotated_token_works_for_ten_minutes_then_counts_as_reuse() -> None:
    token = device_token()
    successor, events = token.rotate(START, uuid.uuid4(), hash_token("x"))
    assert [event.type for event in events] == ["token.rotated", "token.issued"]
    assert successor.family == token.id
    assert token.usable_at(START + dt.timedelta(minutes=9)) is TokenState.IN_GRACE
    assert token.usable_at(START + dt.timedelta(minutes=10)) is TokenState.REUSED_AFTER_ROTATION
    assert successor.usable_at(START + dt.timedelta(minutes=10)) is TokenState.ACTIVE


def test_a_second_rotation_from_the_same_token_is_reuse() -> None:
    token = device_token()
    token.rotate(START, uuid.uuid4(), hash_token("x"))
    with pytest.raises(TokenReuseDetected) as raised:
        token.rotate(START, uuid.uuid4(), hash_token("y"))
    assert raised.value.family_id == token.id


def test_a_successor_keeps_the_family_of_the_first_token() -> None:
    first = device_token()
    second, _ = first.rotate(START, uuid.uuid4(), hash_token("x"))
    third, _ = second.rotate(START + dt.timedelta(days=1), uuid.uuid4(), hash_token("y"))
    assert third.family == first.id


def test_a_device_token_slides_its_expiry_on_use() -> None:
    token = device_token()
    later = START + dt.timedelta(days=30)
    token.touch(later)
    assert token.expires_at == later + dt.timedelta(days=90)
    assert token.usable_at(START + dt.timedelta(days=119)) is TokenState.ACTIVE
    assert token.usable_at(START + dt.timedelta(days=121)) is TokenState.EXPIRED


def test_user_codes_use_the_twenty_consonants() -> None:
    for _ in range(200):
        code = new_user_code()
        assert len(code) == 9
        assert code[4] == "-"
        assert set(code.replace("-", "")) <= set("BCDFGHJKLMNPQRSTVWXZ")
    assert normalize_user_code("bcdf ghjk") == "BCDF-GHJK"
    assert normalize_user_code("ABCD-EFGH") is None
    assert normalize_user_code("BCD") is None


def authorization(now: dt.datetime = START) -> DeviceAuthorization:
    return DeviceAuthorization.request(
        authorization_id=uuid.uuid4(),
        device_code_hash=b"\x01" * 32,
        user_code="BCDF-GHJK",
        requested_name="build-box",
        platform="linux",
        install_id_hash=b"\x02" * 32,
        now=now,
    )


def test_polling_too_fast_slows_the_client_down() -> None:
    request = authorization()
    assert request.poll(START) is PollAnswer.AUTHORIZATION_PENDING
    assert request.poll(START + dt.timedelta(seconds=2)) is PollAnswer.SLOW_DOWN
    assert request.poll_interval_s == 10
    assert request.poll(START + dt.timedelta(seconds=13)) is PollAnswer.AUTHORIZATION_PENDING


def test_an_approved_code_issues_once() -> None:
    request = authorization()
    request.approve(now=START, org_id=ORG, member_id=ANA, device_name="Build box", signed_in_at=START)
    assert request.poll(START + dt.timedelta(seconds=6)) is PollAnswer.ISSUE
    request.consume(DEVICE)
    assert request.poll(START + dt.timedelta(seconds=12)) is PollAnswer.INVALID_GRANT


def test_codes_expire_after_ten_minutes() -> None:
    request = authorization()
    assert request.poll(START + dt.timedelta(minutes=10)) is PollAnswer.EXPIRED_TOKEN
    assert request.status is DeviceLoginStatus.EXPIRED


def test_a_denied_code_answers_access_denied() -> None:
    request = authorization()
    request.deny(START)
    assert request.poll(START + dt.timedelta(seconds=6)) is PollAnswer.ACCESS_DENIED


def test_approval_needs_a_sign_in_under_five_minutes_old_and_five_failures_lock() -> None:
    request = authorization()
    stale = START - dt.timedelta(minutes=6)
    for _ in range(4):
        with pytest.raises(ApprovalNeedsFreshSignIn):
            request.approve(now=START, org_id=ORG, member_id=ANA, device_name="x", signed_in_at=stale)
    assert request.status is DeviceLoginStatus.PENDING
    with pytest.raises(ApprovalNeedsFreshSignIn):
        request.approve(now=START, org_id=ORG, member_id=ANA, device_name="x", signed_in_at=stale)
    assert request.status is DeviceLoginStatus.DENIED


@pytest.mark.parametrize("host", ["Ana's MacBook Pro", "Ana’s MacBook Air", "anas-mbp", "ana-macbook-air"])  # noqa: RUF001
def test_a_host_name_that_names_a_person_is_replaced(host: str) -> None:
    assert proposed_device_name(host, "macos", 3) == "macos device 3"


def test_an_ordinary_host_name_is_proposed_as_is() -> None:
    assert proposed_device_name("build-box  07", "linux", 1) == "build-box 07"


@pytest.mark.parametrize(
    "value", ["https://evil.test/", "//evil.test/x", "/\\evil.test", "javascript:alert(1)", "board"]
)
def test_return_to_accepts_only_console_paths(value: str) -> None:
    with pytest.raises(ValidationFailed):
        safe_return_to(value)


def test_return_to_keeps_a_console_path() -> None:
    assert safe_return_to("/items?state=open") == "/items?state=open"
    assert safe_return_to(None) == "/"


def test_pkce_follows_rfc_7636() -> None:
    assert (
        pkce_challenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk") == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    )


def claims(**changes: object) -> IdTokenClaims:
    values: dict[str, object] = {
        "issuer": "https://id.example/realms/acme",
        "subject": "sub-ana",
        "audience": ("baton-console",),
        "authorized_party": "baton-console",
        "expires_at": START + dt.timedelta(minutes=5),
        "nonce": "n-1",
        "auth_time": START,
        "email": "ana@example.org",
        "email_verified": True,
        "name": "Ana",
    }
    values.update(changes)
    return IdTokenClaims(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("changes", "pointer"),
    [
        ({"issuer": "https://other.example"}, "/iss"),
        ({"audience": ("someone-else",)}, "/aud"),
        ({"audience": ("baton-console", "x"), "authorized_party": "x"}, "/azp"),
        ({"expires_at": START}, "/exp"),
        ({"nonce": "n-2"}, "/nonce"),
        ({"nonce": None}, "/nonce"),
    ],
)
def test_each_id_token_check_refuses(changes: dict[str, object], pointer: str) -> None:
    with pytest.raises(ValidationFailed) as raised:
        check_id_token(
            claims(**changes),
            issuer="https://id.example/realms/acme",
            client_id="baton-console",
            nonce="n-1",
            now=START,
        )
    assert pointer in [error["pointer"] for error in raised.value.extensions["errors"]]


def test_a_valid_id_token_passes() -> None:
    check_id_token(claims(), issuer="https://id.example/realms/acme", client_id="baton-console", nonce="n-1", now=START)


def test_console_sessions_end_after_eight_idle_or_twelve_hours() -> None:
    session, cookie, csrf = ConsoleSession.open(
        org_id=ORG, session_id=uuid.uuid4(), member_id=ANA, baton_session_id=uuid.uuid4(), now=START, auth_time=START
    )
    assert cookie not in repr(session)
    assert session.csrf_matches(csrf)
    assert not session.csrf_matches("forged")
    assert not session.csrf_matches(None)
    assert not session.live(START + dt.timedelta(hours=8))
    session.touch(START + dt.timedelta(hours=7))
    assert session.live(START + dt.timedelta(hours=11))
    session.touch(START + dt.timedelta(hours=11, minutes=59))
    assert not session.live(START + dt.timedelta(hours=12))
    assert session.step_up_until() == START + dt.timedelta(minutes=15)


def organization() -> Organization:
    org, events = Organization.found(org_id=ORG, slug="acme", name="Acme", default_team_id=uuid.uuid4(), now=START)
    assert [event.type for event in events] == ["org.created"]
    return org


def test_every_switchable_surface_is_off_by_default_and_refused() -> None:
    org = organization()
    assert org.surface_enabled(Surface.LOCAL)
    assert org.surface_enabled(Surface.CONSOLE)
    for surface in (Surface.CLAUDE_CONNECTORS, Surface.CHATGPT_APP, Surface.API_TOKENS):
        with pytest.raises(Forbidden) as raised:
            org.require_surface(surface)
        assert raised.value.slug == "surface-disabled"
        assert raised.value.extensions == {"surface": surface.value}


def test_switching_a_surface_is_journaled_with_the_reason() -> None:
    org = organization()
    events = org.change(
        reason="ChatGPT pilot for the support team", surfaces={Surface.CHATGPT_APP: True}, author_member_id=ANA
    )
    assert [(event.type, dict(event.payload)) for event in events] == [
        ("org.surface_changed", {"surface": "chatgpt_app", "enabled": True})
    ]
    assert events[0].texts[0].text == "ChatGPT pilot for the support team"
    assert org.version == 2
    assert org.change(reason="no change at all here", surfaces={Surface.CHATGPT_APP: True}) == []


def test_settings_need_a_reason_and_stay_in_range() -> None:
    org = organization()
    with pytest.raises(ValidationFailed) as short:
        org.change(reason="short", retention_months=24)
    assert short.value.slug == "reason-required"
    with pytest.raises(ValidationFailed):
        org.change(reason="keep two years of history", retention_months=200)
    events = org.change(reason="keep two years of history", retention_months=24)
    assert events[0].payload["changed"] == ["retention_months"]


def admin() -> Member:
    return Member(ORG, ANA, MemberKind.PERSON, MemberStatus.ACTIVE, OrgRole.ADMIN, "Ana", START)


def test_the_last_admin_cannot_be_demoted_or_removed() -> None:
    with pytest.raises(Forbidden):
        admin().change_role(OrgRole.MEMBER, active_admins=1)
    with pytest.raises(Forbidden):
        admin().deactivate(now=START, successor_id=uuid.uuid4(), handoff_id=uuid.uuid4(), active_admins=1)
    events = admin().change_role(OrgRole.MEMBER, active_admins=2)
    assert events[0].payload == {"org_role": "member"}


def test_bootstrap_runs_once() -> None:
    require_bootstrap_allowed(0, allow_additional=False)
    with pytest.raises(Forbidden):
        require_bootstrap_allowed(1, allow_additional=False)
    require_bootstrap_allowed(1, allow_additional=True)


ENVIRONMENT = RunnerEnvironment(
    org_id=ORG,
    id=uuid.uuid4(),
    platform="claude-code-self-hosted",
    name="ci",
    issuer="https://runner.example",
    audience="baton",
    jwks_uri="https://runner.example/jwks",
    environment_claim="environment",
    environment_value="prod-ci",
    member_claim="email",
)


def workload(**changes: object) -> dict[str, object]:
    issued = int(START.timestamp())
    values: dict[str, object] = {
        "iss": "https://runner.example",
        "aud": ["baton"],
        "environment": "prod-ci",
        "iat": issued,
        "exp": issued + 600,
        "jti": "j-1",
        "email": "ana@example.org",
        "email_verified": True,
    }
    values.update(changes)
    return {key: value for key, value in values.items() if value is not None}


def test_a_workload_token_of_a_mapped_environment_names_its_member() -> None:
    identity = check_workload_claims(ENVIRONMENT, {"alg": "RS256"}, workload(), now=START)
    assert (identity.jti, identity.member_value) == ("j-1", "ana@example.org")


@pytest.mark.parametrize(
    ("header", "changes"),
    [
        ({"alg": "HS256"}, {}),
        ({"alg": "none"}, {}),
        ({"alg": "ES256"}, {"iss": "https://other.example"}),
        ({"alg": "ES256"}, {"aud": "someone"}),
        ({"alg": "ES256"}, {"environment": "dev"}),
        ({"alg": "ES256"}, {"exp": int(START.timestamp()) + 7200}),
        ({"alg": "ES256"}, {"iat": int(START.timestamp()) - 3600, "exp": int(START.timestamp()) - 60}),
        ({"alg": "ES256"}, {"jti": None}),
        ({"alg": "ES256"}, {"email_verified": False}),
    ],
)
def test_workload_tokens_that_break_a_rule_are_refused(header: dict[str, object], changes: dict[str, object]) -> None:
    with pytest.raises(ValidationFailed):
        check_workload_claims(ENVIRONMENT, header, workload(**changes), now=START)
