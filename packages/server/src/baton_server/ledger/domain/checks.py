"""Checks on results (R33.3, R44.3): the kind and its registry version, the outcome, the evidence, who ran it.

Check kinds are registry data: peer review, fact check, data validation, tests, CI, or an organization's kind. A
tests or CI check records the command it ran as safe words; every other kind records its key in that place. A check
is independent when its runner is neither the member the result was produced for nor the producing session (D10):
only independent checks of the kinds that ask for it count toward a requirement or an approval.

The journal holds no command lines (R9.7), so only the program and its subcommands are kept: the program's base
name, then up to three following words of lowercase letters, digits and hyphens that start with a letter; every
other word becomes its length in angle brackets. ``uv run pytest tests/unit -q`` is kept as
``uv run pytest <10> <2>``, and ``git commit -m "fix the parser"`` as ``git commit <2> <14>``.
"""

from __future__ import annotations

import datetime as dt
import re
import shlex
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from pyfly.domain import AggregateRoot

from baton_server.ledger.domain.results import CheckOutcome
from baton_server.ledger.domain.values import parse_enum
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import Forbidden, ValidationFailed
from baton_server.shared.kernel.events import EntryDraft, TextField

COMMAND_LIMIT: Final = 300
SUMMARY_LIMIT: Final = 2_000
SUBCOMMANDS: Final = 3
COMMAND_KINDS: Final = frozenset({"tests", "ci"})
"""Kinds whose check runs a command; the others record their kind key where the command goes."""
_PROGRAM: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
_SUBCOMMAND: Final = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_DIGEST: Final = re.compile(r"^[0-9a-f]{64}$")


def _words(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:  # an unbalanced quote: fall back to the blanks
        return command.split()


def safe_command(command: str) -> str:
    """The safe words of a command line (module docstring); at most 300 characters, cut at a word."""
    words = _words(command)
    if not words:
        raise ValidationFailed("A check names the command it ran.", errors=[("/command", "required")])
    program = words[0].replace("\\", "/").rsplit("/", 1)[-1]
    kept = [program if _PROGRAM.match(program) else f"<{len(words[0])}>"]
    rest = words[1:]
    while rest and len(kept) <= SUBCOMMANDS and _PROGRAM.match(program) and _SUBCOMMAND.match(rest[0]):
        kept.append(rest.pop(0))
    kept.extend(f"<{len(word)}>" for word in rest)
    text = ""
    for word in kept:
        candidate = f"{text} {word}" if text else word
        if len(candidate) > COMMAND_LIMIT:
            break
        text = candidate
    return text


def independent_of(
    ran_by: Attribution, producer_member_id: uuid.UUID | None, producer_session_id: uuid.UUID | None
) -> bool:
    """Whether a check's runner is neither the member the result was produced for nor its producing session (D10)."""
    runner = ran_by.member_id or ran_by.on_behalf_of
    same_member = runner is not None and runner == producer_member_id
    same_session = ran_by.session_id is not None and ran_by.session_id == producer_session_id
    return not (same_member or same_session)


@dataclass(frozen=True, slots=True)
class CheckKind:
    """The registry version of a check kind a check follows, and what its document decides for the check."""

    name: str
    ref: str
    independent: bool = False
    """Only a runner other than the producer counts toward a requirement or an approval (D10)."""
    applies_to: tuple[str, ...] = ()
    """The result kinds it checks; ``*`` for any."""

    def require_applies(self, result_kind: str) -> None:
        if "*" not in self.applies_to and result_kind not in self.applies_to:
            raise ValidationFailed(
                f"A {self.name} check does not check a {result_kind} result.", errors=[("/kind", "not for this result")]
            )


@dataclass(slots=True, eq=False)
class Check(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    result_id: uuid.UUID
    command: str
    outcome: CheckOutcome
    ran_at: dt.datetime
    output_sha256: str | None = None
    summary: TextField | None = None
    ran_by: Attribution | None = None
    """Who ran it, whole (data-model.md, "Attribution columns")."""
    kind: str = "tests"
    kind_ref: str | None = None
    """The registry version its evidence follows; None only for checks recorded before kinds were registry data."""
    evidence: Mapping[str, Any] = field(default_factory=dict[str, Any])
    """The kind's evidence as stored: ids, hashes, counts and outcomes, never contents."""
    independent: bool = False

    @property
    def ran_by_session_id(self) -> uuid.UUID | None:
        return self.ran_by.session_id if self.ran_by is not None else None

    @property
    def ran_by_member_id(self) -> uuid.UUID | None:
        return (self.ran_by.member_id or self.ran_by.on_behalf_of) if self.ran_by is not None else None

    @property
    def ran_by_service_account_id(self) -> uuid.UUID | None:
        return self.ran_by.service_account_id if self.ran_by is not None else None

    @classmethod
    def record(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        result_id: uuid.UUID,
        command: str,
        outcome: CheckOutcome | str,
        output_sha256: str | None,
        summary: TextField | None,
        ran_by: Attribution,
        now: dt.datetime,
        kind: CheckKind,
        evidence: Mapping[str, Any],
        independent: bool,
        citations: Sequence[Mapping[str, Any]] = (),
    ) -> tuple[Check, list[EntryDraft]]:
        """A check of ``kind`` whose evidence the registry validated; ``citations`` are a fact check's per-citation
        outcomes as the journal names them (no passage, only its hash)."""
        if kind.name in COMMAND_KINDS and not command:
            raise ValidationFailed("A tests or ci check names its command.", errors=[("/command", "required")])
        command = command if kind.name in COMMAND_KINDS else kind.name
        if len(command) > COMMAND_LIMIT:
            raise ValidationFailed("A command is at most 300 characters.", errors=[("/command", "too long")])
        if output_sha256 is not None and _DIGEST.match(output_sha256) is None:
            raise ValidationFailed(
                "output_sha256 is a SHA-256 in 64 lowercase hexadecimal digits.",
                errors=[("/output_sha256", "not a SHA-256")],
            )
        if summary is not None and len(summary.text) > SUMMARY_LIMIT:
            raise ValidationFailed("A summary is at most 2,000 characters.", errors=[("/summary", "too long")])
        if ran_by.member_id is None and ran_by.service_account_id is None:
            raise Forbidden("A check is run by a member, their agent or a service account.")
        chosen = parse_enum(CheckOutcome, outcome, "/outcome")
        check = cls(
            id=id,
            org_id=org_id,
            result_id=result_id,
            command=safe_command(command),
            outcome=chosen,
            ran_at=now,
            output_sha256=output_sha256,
            summary=summary if summary is not None and summary.text else None,
            ran_by=ran_by,
            kind=kind.name,
            kind_ref=kind.ref,
            evidence=dict(evidence),
            independent=independent,
        )
        payload: dict[str, Any] = {
            "result": str(result_id),
            "kind": kind.name,
            "kind_ref": kind.ref,
            "command": check.command,
            "outcome": chosen.value,
            "output_sha256": output_sha256,
            "independent": independent,
        }
        if citations:
            payload["citations"] = [dict(citation) for citation in citations]
        texts = (check.summary,) if check.summary is not None else ()
        return check, [EntryDraft("check.recorded", "check", id, payload, texts)]
