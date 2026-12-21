"""Where carried claims go on accept (claims.md P10 step 3, D63, D66, D93) and what a session adopts (P16, D71)."""

import datetime as dt
import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.coordination.domain.claims import ClaimEnforcement, ResourceKind
from baton_server.coordination.domain.targets import SessionTarget, Targets, adoptable, resolve_targets
from baton_server.shared.kernel.errors import Conflict, ValidationFailed
from packages.server.tests.unit.coordination.builders import SOURCE, START, path_claim, session

BEN = session("ben")


def target(name: str, host_kind: str, *, state: str = "active", minutes_ago: int = 0) -> SessionTarget:
    at = START - dt.timedelta(minutes=minutes_ago)
    return SessionTarget(uuid.uuid5(uuid.NAMESPACE_URL, name), host_kind, state, at, at)


CODE_NEW = target("code-new", "claude_code", minutes_ago=1)
CODE_OLD = target("code-old", "codex", minutes_ago=30)
CHAT = target("chat", "mcp:claude.ai")
CLI = target("cli", "direct")
STALE_CODE = target("stale", "claude_code", state="stale")


def test_a_named_eligible_session_receives_every_carried_claim() -> None:
    assert resolve_targets([CODE_OLD, CHAT], calling=None, named=CHAT.id) == Targets(CHAT.id, CHAT.id)


def test_a_named_session_that_is_not_eligible_answers_one_way_for_every_reason() -> None:
    with pytest.raises(Conflict) as refused:
        resolve_targets([CODE_OLD], calling=None, named=uuid.uuid4())
    assert refused.value.slug is ProblemType.SESSION_NOT_ELIGIBLE


def test_a_calling_coding_session_receives_both_kinds_of_claims() -> None:
    assert resolve_targets([CODE_NEW, CODE_OLD, CHAT], calling=CODE_OLD.id, named=None) == Targets(
        CODE_OLD.id, CODE_OLD.id
    )


def test_from_a_chat_git_paths_go_to_the_latest_coding_session_and_the_rest_to_the_chat() -> None:
    assert resolve_targets([CODE_NEW, CODE_OLD, CHAT], calling=CHAT.id, named=None) == Targets(CODE_NEW.id, CHAT.id)


def test_without_a_coding_session_git_paths_park_and_other_claims_go_to_the_latest_chat() -> None:
    assert resolve_targets([CHAT, CLI, STALE_CODE], calling=None, named=None) == Targets(None, CHAT.id)


def test_the_cli_outside_an_agent_and_a_stale_session_never_receive_by_default() -> None:
    assert resolve_targets([CLI, STALE_CODE], calling=CLI.id, named=None) == Targets(None, None)


def test_a_coding_session_adopts_git_paths_of_its_own_source_and_every_non_file_claim() -> None:
    own = path_claim(BEN, "src/**")
    other_source = path_claim(BEN, "lib/**")
    other_source.source_id = uuid.uuid4()
    named = path_claim(BEN, "x")
    named.kind, named.patterns, named.named_key = ResourceKind.NAMED, (), "environment:staging"
    folder = path_claim(BEN, "reports/**")
    folder.enforcement = ClaimEnforcement.ADVISORY
    claims = [own, other_source, named, folder]
    assert adoptable(claims, host_kind="claude_code", source_id=SOURCE) == [own, named, folder]
    assert adoptable(claims, host_kind="mcp:cowork", source_id=None) == [named, folder]
    assert adoptable(claims, host_kind="direct", source_id=SOURCE) == []


def test_a_receiver_who_parks_on_purpose_keeps_every_claim_for_a_later_session() -> None:
    """ADR 0046: park reserves the claims whatever live sessions the receiver has, a calling chat included."""
    assert resolve_targets([CODE_NEW, CHAT], calling=CHAT.id, named=None, park=True) == Targets(None, None)


def test_parking_and_naming_a_session_exclude_each_other() -> None:
    with pytest.raises(ValidationFailed):
        resolve_targets([CODE_NEW], calling=None, named=CODE_NEW.id, park=True)
