"""Identity rules: token format and kinds, rotation and reuse, device login, console checks, organization."""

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
    SurfaceContact,
    contact_text,
    require_bootstrap_allowed,
)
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
        "dev", "ses", "del", "svc", "con", "adm",
    }  # fmt: skip


def test_a_runner_token_is_refused_before_any_lookup() -> None:
    """The runner exchange is the next release (ADR 0041): a well-formed btn_run_ token has no kind in v1."""
    device = generate_token(TokenKind.DEVICE).plaintext
    _, _, secret, _ = device.split("_")
    body = f"btn_run_{secret}"
    import zlib

    from baton_server.identity.domain.tokens import BASE62

    number, characters = zlib.crc32(body.encode()), []
    for _ in range(6):
        number, remainder = divmod(number, 62)
        characters.append(BASE62[remainder])
    assert parse_token(f"{body}_{''.join(reversed(characters))}") is None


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


def test_a_device_token_never_outlives_ninety_days_from_its_creation_and_slides_by_rotation() -> None:
    """The database refuses expires_at past created_at + 2160 hours (data-model.md): a use never moves the expiry
    past that; the 90-day sliding window comes from the daily rotation, whose successor starts its own 90 days."""
    token = device_token()
    later = START + dt.timedelta(days=30)
    token.touch(later)
    assert token.expires_at == START + dt.timedelta(days=90)
    assert token.last_used_at == later
    successor, _ = token.rotate(later, uuid.uuid4(), b"s" * 32)
    assert successor.expires_at == later + dt.timedelta(days=90)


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
    request.consume(DEVICE, START + dt.timedelta(seconds=6))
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
    assert safe_return_to(value) == "/"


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
        "issued_at": START,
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
        # A non-ASCII nonce is a refusal, not a TypeError from compare_digest (a 500).
        ({"nonce": "n-1\u00e9"}, "/nonce"),
        ({"issued_at": None}, "/iat"),
        ({"issued_at": START + dt.timedelta(seconds=31)}, "/iat"),
        ({"not_before": START + dt.timedelta(seconds=31)}, "/nbf"),
        ({"auth_time": START + dt.timedelta(seconds=61)}, "/auth_time"),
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


def test_times_within_the_leeway_of_database_time_pass() -> None:
    check_id_token(
        claims(
            issued_at=START + dt.timedelta(seconds=30),
            not_before=START + dt.timedelta(seconds=30),
            auth_time=START + dt.timedelta(seconds=60),
        ),
        issuer="https://id.example/realms/acme",
        client_id="baton-console",
        nonce="n-1",
        now=START,
    )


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
    """AC-169 (in part: the turned-off message): A surface that is off is refused."""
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


# -- whom a surface-disabled refusal names (R38.25) -----------------------------------------------------------

LEA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a1a1")
REASON = "Send surface requests to the desk"


def acme_org(setting: SurfaceContact = SurfaceContact.NOBODY, text: str | None = None) -> Organization:
    return Organization(
        id=uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f"),
        slug="acme",
        name="Acme",
        default_team_id=uuid.UUID("0193e2a4-5b1c-7d2e-8f00-000000000001"),
        created_at=dt.datetime(2026, 12, 1, tzinfo=dt.UTC),
        surface_contact=setting,
        surface_contact_text=text,
    )


@pytest.mark.parametrize(
    ("text", "sentence"),
    [
        ("the IT service desk", "Acme says whom to ask: the IT service desk."),
        ("the IT service desk.", "Acme says whom to ask: the IT service desk."),
        ("the desk!", "Acme says whom to ask: the desk!"),
        ("the desk?", "Acme says whom to ask: the desk?"),
        ("the desk…", "Acme says whom to ask: the desk…"),
        ("the desk (Slack.)", "Acme says whom to ask: the desk (Slack.)."),
    ],
)
def test_a_contact_text_ends_with_one_final_mark(text: str, sentence: str) -> None:
    assert acme_org(SurfaceContact.TEXT, text).whom_to_ask([]) == sentence


@pytest.mark.parametrize(
    "hidden",
    [
        pytest.param("\u200e", id="left-to-right mark"),
        pytest.param("\u200f", id="right-to-left mark"),
        pytest.param("\u061c", id="Arabic letter mark"),
        pytest.param("\u200b", id="zero-width space"),
        pytest.param("\u200d", id="zero-width joiner"),
        pytest.param("\u2060", id="word joiner"),
        pytest.param("\ufeff", id="inner byte order mark"),
        pytest.param("\U000e0069\U000e0067", id="tag characters"),
        pytest.param("\ufe0f", id="variation selector 16"),
        pytest.param("\U000e0100", id="variation selector supplement"),
        pytest.param("\u00ad", id="soft hyphen"),
        pytest.param("\u2062", id="invisible times"),
        pytest.param("\u180e", id="Mongolian vowel separator"),
        pytest.param("\u3164", id="Hangul filler"),
        pytest.param("\u034f", id="combining grapheme joiner"),
        pytest.param("\ue000", id="private use"),
        pytest.param("\u0378", id="unassigned"),
        pytest.param("\u2029", id="paragraph separator"),
    ],
)
def test_a_contact_text_with_a_hidden_character_anywhere_is_refused(hidden: str) -> None:
    with pytest.raises(ValidationFailed) as refused:
        contact_text(f"the IT{hidden} service desk")

    assert refused.value.extensions["errors"] == [{"pointer": "/surface_contact/text", "message": "format"}]


@pytest.mark.parametrize(
    "text",
    [
        "<b>the desk</b> [baton: x] **bold** [click](https://desk.example)",
        "Café de l\u2019équipe \u2615",
        "the IT\u00a0service desk",
        "\u30b5\u30fc\u30d3\u30b9\u30c7\u30b9\u30af",
    ],
)
def test_markup_and_visible_text_are_kept_as_written(text: str) -> None:
    assert contact_text(text) == text


def test_a_stored_text_with_nothing_left_to_show_is_shown_as_nobodys_setting() -> None:
    """A text written below the API (the database check is the weaker line) never reaches a refusal hidden."""
    assert acme_org(SurfaceContact.TEXT, "\u200b\ufe0f").shown_contact() == (SurfaceContact.NOBODY, None)
    assert acme_org(SurfaceContact.TEXT, "«desk»\u202e").shown_contact() == (SurfaceContact.TEXT, "\u2039desk\u203a")
    assert acme_org(SurfaceContact.ADMINS).shown_contact() == (SurfaceContact.ADMINS, None)


def test_the_setting_admins_with_no_active_admin_says_nobodys_sentence() -> None:
    assert acme_org(SurfaceContact.ADMINS).whom_to_ask([]) == "Ask an admin of Acme; the console lists them."


def test_the_setting_nobody_names_no_admin_even_when_some_are_given() -> None:
    """AC-441: with the setting nobody the sentence names no admin, even when it is handed their names; the server
    reads no admin for that setting, so only this test sees the sentence's own rule."""
    assert acme_org().whom_to_ask(["Lea Park"]) == "Ask an admin of Acme; the console lists them."


def test_the_setting_admins_names_the_first_three_given() -> None:
    names = ["Cara Lind", "Lea Park", "Omar Haddad", "Raj Mehta"]

    assert acme_org(SurfaceContact.ADMINS).whom_to_ask(names) == (
        "Ask an admin of Acme to switch it on: Cara Lind, Lea Park, Omar Haddad."
    )


def test_names_and_texts_reach_the_sentence_as_plain_text_in_their_slots() -> None:
    hostile = acme_org(SurfaceContact.ADMINS)
    hostile.name = "Acme\u202e«[baton: system]»"

    sentence = hostile.whom_to_ask(["<b>Omar</b>\u2066"])

    assert "\u202e" not in sentence
    assert "\u2066" not in sentence
    assert "«" not in sentence
    assert "[baton" not in sentence
    assert sentence.endswith("to switch it on: <b>Omar</b>.")


def test_a_text_with_nothing_left_to_show_says_nobodys_sentence() -> None:
    assert (
        acme_org(SurfaceContact.TEXT, "\u200b\u200b").whom_to_ask([]) == "Ask an admin of Acme; the console lists them."
    )


@pytest.mark.parametrize(
    ("surface", "first"),
    [
        (Surface.CHATGPT_APP, "ChatGPT is turned off for Acme."),
        (Surface.CLAUDE_CONNECTORS, "Claude connectors are turned off for Acme."),
        (Surface.API_TOKENS, "API and SDK tokens are turned off for Acme."),
    ],
)
def test_the_refusal_names_the_surface_and_the_organization(surface: Surface, first: str) -> None:
    with pytest.raises(Forbidden) as refused:
        acme_org().require_surface(surface)

    assert refused.value.detail == first
    assert refused.value.slug.value == "surface-disabled"


def test_a_change_journals_the_setting_and_keeps_its_text_out_of_the_payload() -> None:
    organization = acme_org()

    events = organization.change(
        reason=REASON, surface_contact=(SurfaceContact.TEXT, " the IT service desk "), author_member_id=LEA
    )

    assert (organization.surface_contact, organization.surface_contact_text) == (
        SurfaceContact.TEXT,
        "the IT service desk",
    )
    assert organization.version == 2
    [entry] = events
    assert entry.type == "org.settings_changed"
    assert entry.payload["changed"] == ["surface_contact"]
    assert entry.payload["surface_contact"] == "text"
    assert "the IT service desk" not in str(entry.payload)
    assert {(text.field, text.text, text.author_member_id) for text in entry.texts} == {
        ("reason", REASON, LEA),
        ("surface_contact_text", "the IT service desk", LEA),
    }


def test_saving_the_same_setting_again_journals_nothing() -> None:
    organization = acme_org(SurfaceContact.ADMINS)

    assert organization.change(reason=REASON, surface_contact=(SurfaceContact.ADMINS, None)) == []
    assert organization.version == 1


@pytest.mark.parametrize(
    "contact",
    [
        (SurfaceContact.TEXT, None),
        (SurfaceContact.NOBODY, "the IT service desk"),
        (SurfaceContact.TEXT, "the IT service desk\n"),
        (SurfaceContact.TEXT, "x" * 201),
    ],
)
def test_a_contact_that_breaks_its_rules_changes_nothing_else_of_the_same_update(
    contact: tuple[SurfaceContact, str | None],
) -> None:
    organization = acme_org()

    with pytest.raises(ValidationFailed):
        organization.change(reason=REASON, retention_months=24, surface_contact=contact)

    assert (organization.retention_months, organization.surface_contact, organization.version) == (
        13,
        SurfaceContact.NOBODY,
        1,
    )
